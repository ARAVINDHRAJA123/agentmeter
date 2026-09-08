"""Cross-tool instruction-file drift.

Every agent reads a different file for the same information: Claude Code reads
CLAUDE.md, Codex reads AGENTS.md, Gemini reads GEMINI.md, Cursor reads
.cursorrules, Copilot reads .github/copilot-instructions.md. Nobody maintains
five copies by hand, so they drift, and each tool ends up working from a
different, stale idea of the project.

Check reports the drift. Sync copies one designated source over the others --
never silently: it always writes a .bak first and prints exactly what changed.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from typing import List, Optional

from .model import Finding

TARGETS = (
    ("claude-code", "CLAUDE.md"),
    ("codex", "AGENTS.md"),
    ("gemini", "GEMINI.md"),
    ("cursor", ".cursorrules"),
    ("copilot", ".github/copilot-instructions.md"),
)


@dataclass
class InstructionFile:
    tool: str
    relpath: str
    path: str
    exists: bool
    size: int = 0
    digest: str = ""
    mtime: float = 0.0


def _digest(text: str) -> str:
    # Compare on normalised content so trailing-whitespace churn is not "drift".
    normalised = "\n".join(line.rstrip() for line in text.strip().splitlines())
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:12]


def survey(project: str) -> List[InstructionFile]:
    project = os.path.abspath(project)
    files = []
    for tool, relpath in TARGETS:
        path = os.path.join(project, relpath)
        if not os.path.isfile(path):
            files.append(InstructionFile(tool, relpath, path, exists=False))
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            stat = os.stat(path)
        except OSError:
            files.append(InstructionFile(tool, relpath, path, exists=False))
            continue
        files.append(
            InstructionFile(
                tool,
                relpath,
                path,
                exists=True,
                size=len(text),
                digest=_digest(text),
                mtime=stat.st_mtime,
            )
        )
    return files


# Above this similarity two files look like copies of one another that have
# diverged -- the failure mode worth reporting. Below it they are simply
# different documents that happen to be read by different tools, which is a
# legitimate way to run a repo and not something to nag about.
DRIFT_THRESHOLD = 0.60


def _similarity(a: str, b: str) -> float:
    from difflib import SequenceMatcher

    if not a or not b:
        return 0.0
    # autojunk skews badly on large, repetitive markdown.
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def check(project: str) -> List[Finding]:
    """Report instruction files that look like diverged copies of each other.

    Only near-identical pairs count. Two files that share a purpose but not
    their text are a deliberate choice, not drift.
    """
    files = survey(project)
    present = [f for f in files if f.exists]
    findings: List[Finding] = []

    if len(present) <= 1:
        return findings

    contents = {f.relpath: _read(f.path) for f in present}

    for i, left in enumerate(present):
        for right in present[i + 1 :]:
            if left.digest == right.digest:
                continue
            ratio = _similarity(contents[left.relpath], contents[right.relpath])
            if ratio < DRIFT_THRESHOLD:
                continue
            newer, older = (
                (left, right) if left.mtime >= right.mtime else (right, left)
            )
            findings.append(
                Finding(
                    check="memsync",
                    severity="medium",
                    title="{} and {} have drifted apart".format(
                        older.relpath, newer.relpath
                    ),
                    detail=(
                        "{:.0%} identical -- they look like copies that diverged. "
                        "{} is newer.".format(ratio, newer.relpath)
                    ),
                    location=project,
                    fix="agentmeter memsync --from {} --apply".format(newer.relpath),
                )
            )
    return findings


@dataclass
class SyncPlan:
    source: InstructionFile
    writes: List[InstructionFile]
    unchanged: List[InstructionFile]


def plan(project: str, source_rel: str, include_missing: bool = False) -> SyncPlan:
    files = survey(project)
    source = next((f for f in files if f.relpath == source_rel), None)
    if source is None or not source.exists:
        raise FileNotFoundError(
            "source instruction file not found: {}".format(source_rel)
        )

    writes, unchanged = [], []
    for target in files:
        if target.relpath == source.relpath:
            continue
        if not target.exists:
            if include_missing:
                writes.append(target)
            continue
        if target.digest == source.digest:
            unchanged.append(target)
        else:
            writes.append(target)
    return SyncPlan(source=source, writes=writes, unchanged=unchanged)


def apply(sync_plan: SyncPlan) -> List[str]:
    """Write the source over each target, backing up anything that exists."""
    with open(sync_plan.source.path, encoding="utf-8") as fh:
        content = fh.read()

    written = []
    for target in sync_plan.writes:
        parent = os.path.dirname(target.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if os.path.isfile(target.path):
            shutil.copy2(target.path, target.path + ".bak")
        with open(target.path, "w", encoding="utf-8") as fh:
            fh.write(content)
        written.append(target.relpath)
    return written
