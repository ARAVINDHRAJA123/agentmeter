"""Stray API key detection.

A subscription to Claude Code or Codex is only used when no API key is in play.
Leave an ANTHROPIC_API_KEY exported in your shell profile and every session
silently bills pay-as-you-go while the subscription you already paid for sits
idle. The bill arrives a month later with nothing to point at.

This module finds those keys in the current environment and in shell startup
files, and cross-checks them against each tool's own auth state.

Key VALUES are never printed, logged, or returned -- only a fingerprint of the
form "sk-ant-...4f2a", which is enough to identify which key without disclosing
it. Nothing here writes to disk or transmits anything.
"""

from __future__ import annotations

import os
import re
from typing import List, Optional

from .model import Finding

# env var -> (tool it diverts, human name)
WATCHED = {
    "ANTHROPIC_API_KEY": ("claude-code", "Anthropic"),
    "ANTHROPIC_AUTH_TOKEN": ("claude-code", "Anthropic"),
    "OPENAI_API_KEY": ("codex", "OpenAI"),
    "CODEX_API_KEY": ("codex", "OpenAI"),
    "GEMINI_API_KEY": ("gemini", "Google"),
    "GOOGLE_API_KEY": ("gemini", "Google"),
}

SHELL_FILES = (
    "~/.zshrc",
    "~/.zprofile",
    "~/.zshenv",
    "~/.bashrc",
    "~/.bash_profile",
    "~/.profile",
    "~/.config/fish/config.fish",
)

# `export FOO=bar`, `FOO=bar`, `set -x FOO bar` (fish). Commented lines excluded.
_ASSIGN_RE = re.compile(
    r"^\s*(?:export\s+|set\s+(?:-x\s+|-gx\s+))?(?P<name>[A-Z_][A-Z0-9_]*)"
    r"\s*(?:=|\s)\s*(?P<value>\S.*)?$"
)


def fingerprint(value: Optional[str]) -> str:
    """Identify a key without disclosing it."""
    if not value:
        return "(empty)"
    value = value.strip().strip("\"'")
    if len(value) <= 10:
        return "(short value, {} chars)".format(len(value))
    return "{}...{}".format(value[:6], value[-4:])


def _is_placeholder(value: str) -> bool:
    stripped = value.strip().strip("\"'")
    if not stripped:
        return True
    lowered = stripped.lower()
    if lowered.startswith("$"):  # indirection, e.g. $(op read ...) or $OTHER_VAR
        return True
    return lowered in {"your_api_key", "changeme", "xxx", "todo", "none", "null"}


def _codex_uses_subscription() -> Optional[bool]:
    """True when ~/.codex/auth.json says the account is on a ChatGPT plan."""
    import json

    path = os.path.join(
        os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "auth.json"
    )
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    mode = data.get("auth_mode")
    if isinstance(mode, str):
        return mode.lower() in {"chatgpt", "subscription"}
    return None


def check_environment() -> List[Finding]:
    findings: List[Finding] = []
    for name, (tool, vendor) in WATCHED.items():
        value = os.environ.get(name)
        if not value or _is_placeholder(value):
            continue
        findings.append(
            Finding(
                check="keyguard",
                severity="high",
                title="{} is set in this shell".format(name),
                detail=(
                    "{} key {} is exported. Any {} session started from this shell "
                    "bills at pay-as-you-go API rates instead of using your "
                    "subscription.".format(vendor, fingerprint(value), tool)
                ),
                location="environment",
                fix="unset {}   # then restart the tool".format(name),
            )
        )
    return findings


def check_shell_files(paths=SHELL_FILES) -> List[Finding]:
    findings: List[Finding] = []
    for raw in paths:
        path = os.path.expanduser(raw)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            continue

        for number, line in enumerate(lines, 1):
            if line.lstrip().startswith("#"):
                continue
            match = _ASSIGN_RE.match(line.rstrip("\n"))
            if not match:
                continue
            name = match.group("name")
            if name not in WATCHED:
                continue
            value = (match.group("value") or "").split("#", 1)[0].strip()
            if _is_placeholder(value):
                continue
            tool, vendor = WATCHED[name]
            findings.append(
                Finding(
                    check="keyguard",
                    severity="high",
                    title="{} is exported from a shell startup file".format(name),
                    detail=(
                        "{} key {} is set on every new shell, so {} bills at API "
                        "rates permanently -- not just in one session.".format(
                            vendor, fingerprint(value), tool
                        )
                    ),
                    location="{}:{}".format(path, number),
                    fix="remove or comment out this line, then open a new shell",
                )
            )
    return findings


def check_conflicts() -> List[Finding]:
    findings: List[Finding] = []
    codex_sub = _codex_uses_subscription()
    openai_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("CODEX_API_KEY")
    if codex_sub and openai_key and not _is_placeholder(openai_key):
        findings.append(
            Finding(
                check="keyguard",
                severity="high",
                title="Codex is signed in to a ChatGPT plan but an API key is set",
                detail=(
                    "~/.codex/auth.json reports auth_mode=chatgpt, so the plan is "
                    "active and paid for, while {} in the environment diverts "
                    "billing to the API.".format(fingerprint(openai_key))
                ),
                location="~/.codex/auth.json + environment",
                fix="unset OPENAI_API_KEY CODEX_API_KEY",
            )
        )
    return findings


def check_env_files(project: Optional[str] = None, max_depth: int = 3) -> List[Finding]:
    """Provider keys in .env files inside a project.

    Two separate risks: the tool may pick the key up and bill at API rates, and
    a .env that is not ignored by git is a key one commit away from a public
    repository. The second is why this reports whether git ignores the file.
    """
    import subprocess

    if not project:
        return []
    project = os.path.abspath(project)
    findings: List[Finding] = []
    skip = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}

    candidates = []
    base_depth = project.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(project):
        dirnames[:] = [d for d in dirnames if d not in skip]
        if dirpath.count(os.sep) - base_depth >= max_depth:
            dirnames[:] = []
        for name in filenames:
            if name == ".env" or name.startswith(".env."):
                if name.endswith((".example", ".sample", ".template")):
                    continue
                candidates.append(os.path.join(dirpath, name))

    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            continue

        for number, line in enumerate(lines, 1):
            if line.lstrip().startswith("#"):
                continue
            match = _ASSIGN_RE.match(line.rstrip("\n"))
            if not match:
                continue
            name = match.group("name")
            if name not in WATCHED:
                continue
            value = (match.group("value") or "").split("#", 1)[0].strip()
            if _is_placeholder(value):
                continue

            tracked = _git_would_track(project, path)
            severity = "high" if tracked else "medium"
            extra = (
                " This file is NOT ignored by git, so the key is one commit from "
                "being published."
                if tracked
                else " (git ignores this file)"
            )
            tool, vendor = WATCHED[name]
            findings.append(
                Finding(
                    check="keyguard",
                    severity=severity,
                    title="{} in {}".format(name, os.path.basename(path)),
                    detail=(
                        "{} key {} is stored in a .env file.{}".format(
                            vendor, fingerprint(value), extra
                        )
                    ),
                    location="{}:{}".format(os.path.relpath(path, project), number),
                    fix=(
                        "add this file to .gitignore, and load the key from a secret "
                        "manager instead"
                        if tracked
                        else "confirm the tool should bill to the API, not a plan"
                    ),
                )
            )
    return findings


def _git_would_track(project: str, path: str) -> bool:
    """True when git does NOT ignore the file (so committing it is possible)."""
    import subprocess

    try:
        proc = subprocess.run(
            ["git", "-C", project, "check-ignore", "-q", path],
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False  # no git: cannot claim it is committable
    # exit 0 = ignored, 1 = not ignored, 128 = not a repo
    return proc.returncode == 1


def run(project: Optional[str] = None) -> List[Finding]:
    return (
        check_environment()
        + check_shell_files()
        + check_conflicts()
        + check_env_files(project)
    )
