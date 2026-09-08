"""Claude Code adapter.

Reads ~/.claude/projects/<slug>/<session>.jsonl. Every assistant message carries
a `message.usage` block with input/output/cache token counts.

Two traps, both confirmed empirically against real transcripts:

1. Duplicates. The same (message.id, requestId) pair is written many times --
   sidechains, resumed sessions and compaction all replay earlier turns. On a
   real 34,310-record corpus only 15,789 pairs were unique, so summing blindly
   over-reports by ~117%. We dedupe on that pair.

2. Two places to read tokens from. `usage` has top-level counters *and* an
   `iterations` list. When both are populated they agree exactly (verified
   across 34,229 records), but some records populate only one side. Read the
   top-level counters, fall back to the iteration sum, and never add the two.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
from typing import Iterator, List, Optional, Tuple

from ..model import LimitEvent, ToolStatus, UsageRecord

TOOL = "claude-code"


def root() -> str:
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")


def _projects_dir() -> str:
    return os.path.join(root(), "projects")


def detect() -> ToolStatus:
    projects = _projects_dir()
    if not os.path.isdir(projects):
        return ToolStatus(TOOL, installed=False, note="no ~/.claude/projects directory")
    return ToolStatus(
        TOOL,
        installed=True,
        root=root(),
        parses_usage=True,
        note="per-message token counts",
    )


def _transcripts() -> Iterator[str]:
    projects = _projects_dir()
    if not os.path.isdir(projects):
        return
    for dirpath, _dirnames, filenames in os.walk(projects):
        for name in filenames:
            if name.endswith(".jsonl"):
                yield os.path.join(dirpath, name)


def _parse_ts(value) -> Optional[_dt.datetime]:
    if not isinstance(value, str):
        return None
    text = value.replace("Z", "+00:00")
    try:
        parsed = _dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    return parsed.astimezone(_dt.timezone.utc)


def _tokens(usage: dict) -> Tuple[int, int, int, int]:
    """(input, output, cache_read, cache_write) from a usage block."""

    def top() -> Tuple[int, int, int, int]:
        return (
            int(usage.get("input_tokens") or 0),
            int(usage.get("output_tokens") or 0),
            int(usage.get("cache_read_input_tokens") or 0),
            int(usage.get("cache_creation_input_tokens") or 0),
        )

    counts = top()
    if any(counts):
        return counts

    iterations = usage.get("iterations")
    if not isinstance(iterations, list):
        return counts

    totals = [0, 0, 0, 0]
    for it in iterations:
        if not isinstance(it, dict):
            continue
        totals[0] += int(it.get("input_tokens") or 0)
        totals[1] += int(it.get("output_tokens") or 0)
        totals[2] += int(it.get("cache_read_input_tokens") or 0)
        totals[3] += int(it.get("cache_creation_input_tokens") or 0)
    return (totals[0], totals[1], totals[2], totals[3])


def _classify_error(entry: dict):
    """(kind, status, detail) for a record that represents a failed request."""
    status = entry.get("apiErrorStatus")
    error = entry.get("error")

    if isinstance(error, str):
        name = error.lower()
        if "rate" in name or status == 429:
            return "rate_limit", status, error
        if "overload" in name or status == 529:
            return "overloaded", status, error
        return "other", status, error

    if isinstance(error, dict):
        connection = error.get("connection")
        detail = error.get("formatted") or error.get("message") or "error"
        if connection:
            return "connection", status, str(detail)
        return "other", status, str(detail)

    if status == 429:
        return "rate_limit", status, "429"
    if status == 529:
        return "overloaded", status, "529"
    if status:
        return "other", status, str(status)
    return None, None, ""


def collect_events(errors: Optional[List[str]] = None) -> List[LimitEvent]:
    """Recorded refusals and connection failures, newest last."""
    events: List[LimitEvent] = []
    seen = set()

    for path in _transcripts():
        try:
            handle = open(path, "r", encoding="utf-8", errors="replace")
        except OSError as exc:
            if errors is not None:
                errors.append("{}: {}".format(path, exc))
            continue

        with handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                if not (
                    entry.get("isApiErrorMessage")
                    or entry.get("apiErrorStatus")
                    or entry.get("error")
                ):
                    continue

                kind, status, detail = _classify_error(entry)
                if kind is None:
                    continue
                ts = _parse_ts(entry.get("timestamp"))
                if ts is None:
                    continue

                key = entry.get("uuid") or "{}:{}:{}".format(ts.isoformat(), kind, detail)
                if key in seen:
                    continue
                seen.add(key)

                events.append(
                    LimitEvent(
                        tool=TOOL,
                        ts=ts,
                        kind=kind,
                        status=status,
                        session_id=entry.get("sessionId") or "",
                        project=entry.get("cwd"),
                        detail=detail[:200],
                    )
                )

    events.sort(key=lambda e: e.ts)
    return events


def collect(errors: Optional[List[str]] = None) -> List[UsageRecord]:
    records: List[UsageRecord] = []
    seen = set()

    for path in _transcripts():
        try:
            handle = open(path, "r", encoding="utf-8", errors="replace")
        except OSError as exc:
            if errors is not None:
                errors.append("{}: {}".format(path, exc))
            continue

        with handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict) or entry.get("type") != "assistant":
                    continue

                message = entry.get("message")
                if not isinstance(message, dict):
                    continue
                usage = message.get("usage")
                if not isinstance(usage, dict):
                    continue

                message_id = message.get("id")
                request_id = entry.get("requestId")
                if message_id and request_id:
                    key = "{}:{}".format(message_id, request_id)
                    if key in seen:
                        continue
                    seen.add(key)
                else:
                    # No stable identity to dedupe on; fall back to the line's
                    # own uuid so we at least drop byte-identical replays.
                    key = entry.get("uuid")
                    if key:
                        if key in seen:
                            continue
                        seen.add(key)

                inp, out, cread, cwrite = _tokens(usage)
                if not (inp or out or cread or cwrite):
                    continue

                ts = _parse_ts(entry.get("timestamp"))
                if ts is None:
                    continue

                model = message.get("model")
                if model == "<synthetic>":
                    model = None

                records.append(
                    UsageRecord(
                        tool=TOOL,
                        ts=ts,
                        session_id=entry.get("sessionId") or os.path.basename(path),
                        model=model,
                        project=entry.get("cwd"),
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cread,
                        cache_write_tokens=cwrite,
                        dedupe_key=key,
                    )
                )

    return records
