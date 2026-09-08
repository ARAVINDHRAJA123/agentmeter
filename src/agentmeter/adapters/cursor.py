"""Cursor adapter -- detection only.

Cursor was not installed on the machine this adapter was written against, so
there was no way to verify a log format. Rather than ship a parser written from
guesswork -- which would either crash or, far worse, silently report plausible
wrong numbers -- this adapter only reports whether Cursor is present and says
plainly that usage parsing is unimplemented.

To finish it: point AGENTMETER_CURSOR_ROOT at the install, inspect the state
database, and implement collect().
"""

from __future__ import annotations

import os
from typing import List, Optional

from ..model import ToolStatus, UsageRecord

TOOL = "cursor"

_CANDIDATES = (
    "~/Library/Application Support/Cursor",
    "~/.cursor",
    "~/.config/Cursor",
)


def root() -> Optional[str]:
    override = os.environ.get("AGENTMETER_CURSOR_ROOT")
    if override and os.path.isdir(override):
        return override
    for candidate in _CANDIDATES:
        path = os.path.expanduser(candidate)
        if os.path.isdir(path):
            return path
    return None


def detect() -> ToolStatus:
    found = root()
    if not found:
        return ToolStatus(TOOL, installed=False, note="not installed")
    return ToolStatus(
        TOOL,
        installed=True,
        root=found,
        parses_usage=False,
        note="detected, but usage parsing is UNIMPLEMENTED (format unverified)",
    )


def collect(errors: Optional[List[str]] = None) -> List[UsageRecord]:
    return []
