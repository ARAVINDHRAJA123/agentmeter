"""Core data types shared by every adapter."""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class UsageRecord:
    """One billable unit of work reported by a tool's local logs.

    Adapters emit these; everything downstream (aggregation, costing, reports)
    only ever sees this shape.
    """

    tool: str
    ts: _dt.datetime
    session_id: str
    model: Optional[str]
    project: Optional[str]
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    # Identity used to drop replayed/duplicated log lines. None = already unique.
    dedupe_key: Optional[str] = None
    # False when the tool records that work happened but not how many tokens it
    # cost. Such records are counted as sessions but never priced.
    tokens_known: bool = True

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )


@dataclass
class ToolStatus:
    """What we found on disk for one tool."""

    tool: str
    installed: bool
    root: Optional[str] = None
    parses_usage: bool = False
    note: str = ""
    records: int = 0


@dataclass
class Finding:
    """A single actionable problem surfaced by a check."""

    check: str
    severity: str  # "high" | "medium" | "low" | "info"
    title: str
    detail: str = ""
    location: str = ""
    fix: str = ""


@dataclass
class ScanResult:
    records: list = field(default_factory=list)
    statuses: list = field(default_factory=list)
    errors: list = field(default_factory=list)
