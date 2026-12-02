"""Multi-IDE agent context, rules, skills, and hooks linter.

Audits repository AI configuration files across VS Code GitHub Copilot,
Claude Code, Cursor, OpenAI Codex, and Windsurf for high-signal defects that
silently break or bloat agent sessions:

- Oversized instruction files (AGENTS.md over Codex's 32 KiB `project_doc_max_bytes`
  budget, Windsurf rules > 12,000 chars, or heavy always-loaded context > 24 KB).
- Silent-skip traps: plain `.md` files in `.cursor/rules/` (Cursor requires
  `.mdc`), invalid `.claude/agents/*.md` frontmatter, unsupported `tags:` in
  `.github/agents/*.agent.md`, malformed `SKILL.md` folders, skills that only
  Copilot can see (`.github/skills/` but not `.claude/skills/` or `.agents/skills/`),
  and mirrored skill copies that have drifted apart.
- Dead local file references in root instruction files (`AGENTS.md`,
  `CLAUDE.md`, `.github/copilot-instructions.md`).
- Malformed hook JSON configs (`.github/hooks/*.json`, `.claude/settings.json`,
  `.cursor/hooks.json`).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .model import Finding

# Codex's default `project_doc_max_bytes` (codex-rs/config/defaults.toml): the byte budget
# shared by every AGENTS.md from the repo root down to the working directory.
CODEX_PROJECT_DOC_MAX_BYTES = 32768
WINDSURF_RULE_CHAR_LIMIT = 12000
ALWAYS_LOADED_WARN_BYTES = 24576

SKILL_DIRS = (
    ".github/skills",
    ".claude/skills",
    ".cursor/skills",
    ".agents/skills",
)

ROOT_INSTRUCTION_FILES = (
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".github/copilot-instructions.md",
)

# Backticked repo-relative file paths containing a directory slash and a known extension
_LOCAL_PATH_RE = re.compile(
    r"`(\.?[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.(?:md|mdc|py|json|yml|yaml|toml|sh|ts|js))`"
)

_SKIP_REF_PREFIXES = (
    "http://",
    "https://",
    "/path/",
    "path/to/",
    "output/",
    "reports/",
    "queries/",
    ".github/agent-outputs/",
    ".github/agent-memory/",
)


def _parse_frontmatter(text: str) -> Tuple[Optional[Dict[str, str]], Optional[str]]:
    """Lightweight top-level YAML frontmatter parser (stdlib only)."""
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return None, "missing opening '---' YAML frontmatter"
    lines = text.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None, "missing closing '---' YAML frontmatter"

    data: Dict[str, str] = {}
    for line in lines[1:end_idx]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith(" ") or line.startswith("\t"):
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        data[key.strip()] = val.strip().strip("'\"")
    return data, None


def _check_dead_refs(root: Path, relpath: str, text: str, findings: List[Finding]) -> None:
    seen = set()
    for match in _LOCAL_PATH_RE.finditer(text):
        ref = match.group(1)
        if ref in seen:
            continue
        seen.add(ref)
        if any(ref.startswith(pref) for pref in _SKIP_REF_PREFIXES):
            continue
        if "<" in ref or ">" in ref or "*" in ref or "{{" in ref:
            continue
        candidate = root / ref
        if not candidate.exists():
            findings.append(
                Finding(
                    check="context",
                    severity="medium",
                    title="dead file reference in {}: {}".format(relpath, ref),
                    detail="referenced path does not exist in this repository",
                    location=relpath,
                    fix="update or remove the stale reference to `{}`".format(ref),
                )
            )


# Where each agent looks for project skills, for skills that only exist in `.github/skills/`.
_SKILL_MIRRORS = ((".claude/skills", "Claude Code"), (".agents/skills", "Codex"))


def _check_skill_mirrors(root: Path, skills: Dict[str, Dict[str, bytes]], findings: List[Finding]) -> None:
    copilot = skills.get(".github/skills", {})
    for name in sorted(copilot):
        for mirror_dir, agent in _SKILL_MIRRORS:
            if name not in skills.get(mirror_dir, {}):
                findings.append(
                    Finding(
                        check="context",
                        severity="low",
                        title="{} won't load skill '{}'".format(agent, name),
                        detail="the skill is only in .github/skills/, which {} does not read".format(agent),
                        location=".github/skills/{}".format(name),
                        fix="copy .github/skills/{0} to {1}/{0}".format(name, mirror_dir),
                    )
                )
    all_names = sorted({n for by_name in skills.values() for n in by_name})
    for name in all_names:
        copies = {d: by_name[name] for d, by_name in skills.items() if name in by_name}
        if len(copies) > 1 and len(set(copies.values())) > 1:
            findings.append(
                Finding(
                    check="context",
                    severity="medium",
                    title="skill copies of '{}' differ".format(name),
                    detail="SKILL.md differs between {}, so agents get different instructions".format(
                        ", ".join(sorted(copies))
                    ),
                    location="{}/{}".format(sorted(copies)[0], name),
                    fix="make every copy of {}/SKILL.md identical".format(name),
                )
            )


def _check_skills(root: Path, findings: List[Finding]) -> None:
    skills: Dict[str, Dict[str, bytes]] = {}
    for rel_dir in SKILL_DIRS:
        sroot = root / rel_dir
        if not sroot.is_dir():
            continue
        for entry in sorted(p for p in sroot.iterdir() if p.is_dir()):
            skill_md = entry / "SKILL.md"
            rel_entry = str(entry.relative_to(root))
            if not skill_md.is_file():
                findings.append(
                    Finding(
                        check="context",
                        severity="medium",
                        title="skill folder missing SKILL.md: {}".format(rel_entry),
                        detail="agentskills.io requires a SKILL.md file inside each skill folder",
                        location=rel_entry,
                        fix="add {}/SKILL.md with name and description frontmatter".format(rel_entry),
                    )
                )
                continue
            skills.setdefault(rel_dir, {})[entry.name] = skill_md.read_bytes()
            fm, err = _parse_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
            rel_md = str(skill_md.relative_to(root))
            if err or fm is None:
                findings.append(
                    Finding(
                        check="context",
                        severity="medium",
                        title="invalid SKILL.md frontmatter: {}".format(rel_md),
                        detail=err or "unparseable frontmatter",
                        location=rel_md,
                        fix="add YAML frontmatter with `name` and `description`",
                    )
                )
                continue
            if fm.get("name") != entry.name:
                findings.append(
                    Finding(
                        check="context",
                        severity="medium",
                        title="skill name mismatch in {}".format(rel_md),
                        detail="frontmatter name '{}' does not match folder '{}'".format(
                            fm.get("name", ""), entry.name
                        ),
                        location=rel_md,
                        fix="set `name: {}` in {}".format(entry.name, rel_md),
                    )
                )
            if not fm.get("description"):
                findings.append(
                    Finding(
                        check="context",
                        severity="medium",
                        title="skill missing description: {}".format(rel_md),
                        detail="agents rely on `description` for progressive-disclosure triggering",
                        location=rel_md,
                        fix="add a concise trigger-oriented `description` field",
                    )
                )
    _check_skill_mirrors(root, skills, findings)


def run(project: str) -> List[Finding]:
    """Audit multi-IDE agent context, rules, skills, and hooks in `project`."""
    root = Path(os.path.abspath(project))
    findings: List[Finding] = []
    always_loaded_bytes = 0

    # 1. Root instruction files: size budgets + dead file refs
    for rel in ROOT_INSTRUCTION_FILES:
        fpath = root / rel
        if not fpath.is_file():
            continue
        text = fpath.read_text(encoding="utf-8", errors="replace")
        size = len(text.encode("utf-8"))
        always_loaded_bytes += size
        if rel == "AGENTS.md" and size > CODEX_PROJECT_DOC_MAX_BYTES:
            findings.append(
                Finding(
                    check="context",
                    severity="high",
                    title="AGENTS.md exceeds Codex's {}-byte budget ({} bytes)".format(
                        CODEX_PROJECT_DOC_MAX_BYTES, size
                    ),
                    detail="Codex truncates AGENTS.md text past `project_doc_max_bytes` and skips nested AGENTS.md files once the budget is spent",
                    location=rel,
                    fix="trim AGENTS.md below 32 KiB and move procedures into SKILL.md playbooks",
                )
            )
        _check_dead_refs(root, rel, text, findings)

    # 2. VS Code Copilot custom agents (.github/agents/*.agent.md)
    gh_agents = root / ".github" / "agents"
    if gh_agents.is_dir():
        for apath in sorted(gh_agents.glob("*.agent.md")):
            rel = str(apath.relative_to(root))
            fm, err = _parse_frontmatter(apath.read_text(encoding="utf-8", errors="replace"))
            if err or fm is None:
                findings.append(
                    Finding(
                        check="context",
                        severity="high",
                        title="invalid Copilot agent frontmatter: {}".format(rel),
                        detail=err or "unparseable frontmatter",
                        location=rel,
                        fix="add valid YAML frontmatter with `name` and `description`",
                    )
                )
                continue
            if "tags" in fm:
                findings.append(
                    Finding(
                        check="context",
                        severity="medium",
                        title="unsupported `tags` key in {}".format(rel),
                        detail="VS Code Copilot custom agents do not support a `tags` frontmatter property",
                        location=rel,
                        fix="remove `tags:` and use standard properties (`name`, `description`, `tools`, `user-invocable`)",
                    )
                )
            if not fm.get("name") or not fm.get("description"):
                findings.append(
                    Finding(
                        check="context",
                        severity="high",
                        title="Copilot agent missing name or description: {}".format(rel),
                        detail="custom agents require both `name` and `description`",
                        location=rel,
                        fix="define `name` and `description` in YAML frontmatter",
                    )
                )

    # 3. Claude Code subagents (.claude/agents/*.md)
    claude_agents = root / ".claude" / "agents"
    if claude_agents.is_dir():
        for apath in sorted(claude_agents.glob("*.md")):
            rel = str(apath.relative_to(root))
            fm, err = _parse_frontmatter(apath.read_text(encoding="utf-8", errors="replace"))
            if err or fm is None:
                findings.append(
                    Finding(
                        check="context",
                        severity="high",
                        title="Claude subagent skipped (invalid frontmatter): {}".format(rel),
                        detail=err or "unparseable frontmatter",
                        location=rel,
                        fix="start the file on line 1 with `---` YAML frontmatter containing `name` and `description`",
                    )
                )
                continue
            name = fm.get("name", "")
            if not name or name.startswith("-") or ":" in name:
                findings.append(
                    Finding(
                        check="context",
                        severity="high",
                        title="Claude subagent skipped (invalid name): {}".format(rel),
                        detail="Claude Code skips subagents whose `name` is missing, starts with `-`, or contains `:`",
                        location=rel,
                        fix="set a valid `name` without leading `-` or `:`",
                    )
                )
            if not fm.get("description"):
                findings.append(
                    Finding(
                        check="context",
                        severity="high",
                        title="Claude subagent skipped (missing description): {}".format(rel),
                        detail="Claude Code skips subagent files that omit `description`",
                        location=rel,
                        fix="add a concise `description` explaining when to delegate",
                    )
                )

    # 4. Cursor rules (.cursor/rules/)
    cursor_rules = root / ".cursor" / "rules"
    if cursor_rules.is_dir():
        for md_path in sorted(cursor_rules.glob("*.md")):
            rel = str(md_path.relative_to(root))
            findings.append(
                Finding(
                    check="context",
                    severity="high",
                    title="plain .md file ignored by Cursor rules: {}".format(rel),
                    detail="Cursor ignores plain `.md` files inside `.cursor/rules/` — project rules must use `.mdc`",
                    location=rel,
                    fix="rename to `.mdc` with `description`, `globs`, and `alwaysApply` frontmatter",
                )
            )
        for mdc_path in sorted(cursor_rules.glob("*.mdc")):
            rel = str(mdc_path.relative_to(root))
            text = mdc_path.read_text(encoding="utf-8", errors="replace")
            fm, err = _parse_frontmatter(text)
            if err or fm is None:
                findings.append(
                    Finding(
                        check="context",
                        severity="high",
                        title="invalid Cursor .mdc frontmatter: {}".format(rel),
                        detail=err or "unparseable frontmatter",
                        location=rel,
                        fix="add `description`, `globs`, and `alwaysApply` frontmatter",
                    )
                )
                continue
            if fm.get("alwaysApply", "").lower() == "true":
                always_loaded_bytes += len(text.encode("utf-8"))
            _check_dead_refs(root, rel, text, findings)

    # 5. Windsurf rules (.windsurf/rules/*.md) — hard 12,000-character truncation limit
    windsurf_rules = root / ".windsurf" / "rules"
    if windsurf_rules.is_dir():
        for wpath in sorted(windsurf_rules.glob("*.md")):
            rel = str(wpath.relative_to(root))
            text = wpath.read_text(encoding="utf-8", errors="replace")
            if len(text) > WINDSURF_RULE_CHAR_LIMIT:
                findings.append(
                    Finding(
                        check="context",
                        severity="high",
                        title="Windsurf rule exceeds 12,000-char limit: {}".format(rel),
                        detail="{} characters; Windsurf silently drops rule text beyond 12,000 characters".format(
                            len(text)
                        ),
                        location=rel,
                        fix="split into smaller focused rule files under 12,000 characters each",
                    )
                )

    # 6. Always-loaded context bloat check
    if always_loaded_bytes > ALWAYS_LOADED_WARN_BYTES:
        findings.append(
            Finding(
                check="context",
                severity="medium",
                title="heavy always-loaded instruction context ({} bytes)".format(always_loaded_bytes),
                detail="large always-loaded instruction files increase per-turn token cost and hurt prompt-cache efficiency",
                location=str(root),
                fix="keep root instruction files lean and move workflows into on-demand SKILL.md playbooks",
            )
        )

    # 7. Skills across all 4 standard directories
    _check_skills(root, findings)

    # 8. Hook JSON validity checks
    hook_json_files = [
        root / ".claude" / "settings.json",
        root / ".cursor" / "hooks.json",
    ]
    gh_hooks_dir = root / ".github" / "hooks"
    if gh_hooks_dir.is_dir():
        hook_json_files.extend(sorted(gh_hooks_dir.glob("*.json")))
    for hpath in hook_json_files:
        if not hpath.is_file():
            continue
        rel = str(hpath.relative_to(root))
        try:
            json.loads(hpath.read_text(encoding="utf-8"))
        except ValueError as exc:
            findings.append(
                Finding(
                    check="context",
                    severity="high",
                    title="invalid JSON in hook config: {}".format(rel),
                    detail=str(exc),
                    location=rel,
                    fix="fix JSON syntax in {}".format(rel),
                )
            )

    return findings
