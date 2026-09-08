"""Terminal output. No dependencies; colour disabled when not a TTY."""

from __future__ import annotations

import os
import re
import sys
from typing import List, Optional, Sequence

_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}


def _colour_enabled() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("AGENTMETER_FORCE_COLOR"):
        return True
    return sys.stdout.isatty()


class Style:
    def __init__(self, enabled: Optional[bool] = None):
        self.enabled = _colour_enabled() if enabled is None else enabled

    def _wrap(self, code: str, text: str) -> str:
        return "\033[{}m{}\033[0m".format(code, text) if self.enabled else text

    def bold(self, text):
        return self._wrap("1", text)

    def dim(self, text):
        return self._wrap("2", text)

    def red(self, text):
        return self._wrap("31", text)

    def yellow(self, text):
        return self._wrap("33", text)

    def green(self, text):
        return self._wrap("32", text)

    def cyan(self, text):
        return self._wrap("36", text)

    def severity(self, level: str) -> str:
        label = level.upper().ljust(6)
        if level == "high":
            return self.red(label)
        if level == "medium":
            return self.yellow(label)
        if level == "low":
            return self.cyan(label)
        return self.dim(label)


def human_tokens(n: int) -> str:
    if n >= 1_000_000_000:
        return "{:.2f}B".format(n / 1_000_000_000)
    if n >= 1_000_000:
        return "{:.1f}M".format(n / 1_000_000)
    if n >= 1_000:
        return "{:.1f}K".format(n / 1_000)
    return str(n)


def money(value: float) -> str:
    if value and abs(value) < 0.01:
        return "<$0.01"
    return "${:,.2f}".format(value)


_ANSI_RE = re.compile(r"\033\[[0-9;]*m")


def _visible_len(text: str) -> int:
    """Width on screen, ignoring colour escapes."""
    return len(_ANSI_RE.sub("", str(text)))


def _pad(text, width: int, right: bool) -> str:
    padding = " " * max(width - _visible_len(text), 0)
    return padding + str(text) if right else str(text) + padding


def table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    style: Style,
    align: Optional[str] = None,
) -> str:
    """align: per-column 'l'/'r' string. Default left, then right for the rest."""
    if not rows:
        return style.dim("  (nothing to show)")
    if align is None:
        align = "l" + "r" * (len(headers) - 1)
    align = (align + "l" * len(headers))[: len(headers)]

    widths = [_visible_len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], _visible_len(cell))

    def render_row(cells, bold=False):
        parts = [
            _pad(cell, widths[i], align[i] == "r") for i, cell in enumerate(cells)
        ]
        line = "  ".join(parts).rstrip()
        return style.bold(line) if bold else line

    out = [render_row(headers, bold=True)]
    out.append(style.dim("  ".join("-" * w for w in widths)))
    out.extend(render_row(r) for r in rows)
    return "\n".join(out)


def findings(items: List, style: Style, indent: str = "") -> str:
    if not items:
        return indent + style.green("no issues found")
    ordered = sorted(items, key=lambda f: _SEVERITY_ORDER.get(f.severity, 9))
    lines = []
    for item in ordered:
        lines.append("{}{} {}".format(indent, style.severity(item.severity), style.bold(item.title)))
        if item.location:
            lines.append("{}       {}".format(indent, style.dim(item.location)))
        if item.detail:
            lines.append("{}       {}".format(indent, item.detail))
        if item.fix:
            lines.append("{}       {} {}".format(indent, style.dim("fix:"), style.cyan(item.fix)))
        lines.append("")
    return "\n".join(lines).rstrip()


def heading(text: str, style: Style) -> str:
    return "\n" + style.bold(text) + "\n" + style.dim("=" * len(text))
