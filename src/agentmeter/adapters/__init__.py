"""Adapter registry.

Every adapter exposes detect() -> ToolStatus and collect(errors) -> [UsageRecord].
"""

from __future__ import annotations

from typing import List, Optional

from ..model import ScanResult
from . import antigravity, claude_code, codex, cursor

ADAPTERS = (claude_code, codex, antigravity, cursor)

ADAPTERS_BY_NAME = {mod.TOOL: mod for mod in ADAPTERS}


def detect_all() -> List:
    return [mod.detect() for mod in ADAPTERS]


def scan(only: Optional[List[str]] = None) -> ScanResult:
    """Collect usage from every installed tool (or just the named ones)."""
    result = ScanResult()
    for mod in ADAPTERS:
        if only and mod.TOOL not in only:
            continue
        status = mod.detect()
        if not status.installed:
            result.statuses.append(status)
            continue
        records = mod.collect(result.errors)
        status.records = len(records)
        result.statuses.append(status)
        result.records.extend(records)
    result.records.sort(key=lambda r: r.ts)
    return result
