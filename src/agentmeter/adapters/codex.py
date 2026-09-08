"""OpenAI Codex adapter.

Reads ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl. Each file is one session:
a `session_meta` header, then a stream of events.

The trap: `event_msg` payloads of type `token_count` carry a `total_token_usage`
block that is CUMULATIVE for the session -- on a real rollout the sequence runs
23,223 -> 48,188 -> 73,270 -> ... -> 1,182,826. Summing those events inflates a
session by two orders of magnitude. We take the final reading per session.

`last_token_usage` on the same payload is the per-turn delta; summing those is
equivalent, but the final cumulative value is resilient to dropped events, so
that is what we use.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
from typing import Dict, Iterator, List, Optional

from ..model import ToolStatus, UsageRecord

TOOL = "codex"


def root() -> str:
    return os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")


def _sessions_dir() -> str:
    return os.path.join(root(), "sessions")


def detect() -> ToolStatus:
    sessions = _sessions_dir()
    if not os.path.isdir(sessions):
        return ToolStatus(TOOL, installed=False, note="no ~/.codex/sessions directory")
    return ToolStatus(
        TOOL,
        installed=True,
        root=root(),
        parses_usage=True,
        note="cumulative per-session token counts",
    )


def _rollouts() -> Iterator[str]:
    sessions = _sessions_dir()
    if not os.path.isdir(sessions):
        return
    for dirpath, _dirnames, filenames in os.walk(sessions):
        for name in filenames:
            if name.startswith("rollout-") and name.endswith(".jsonl"):
                yield os.path.join(dirpath, name)


def _parse_ts(value) -> Optional[_dt.datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    return parsed.astimezone(_dt.timezone.utc)


def _session_from_file(path: str) -> Optional[UsageRecord]:
    session_id = None
    cwd = None
    model = None
    started = None
    last_ts = None
    final_usage: Optional[Dict] = None

    try:
        handle = open(path, "r", encoding="utf-8", errors="replace")
    except OSError:
        return None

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

            payload = entry.get("payload")
            if not isinstance(payload, dict):
                continue
            kind = entry.get("type")
            ts = _parse_ts(entry.get("timestamp"))
            if ts is not None:
                last_ts = ts

            if kind == "session_meta":
                session_id = payload.get("session_id") or payload.get("id")
                cwd = payload.get("cwd")
                model = payload.get("model") or model
                started = _parse_ts(payload.get("timestamp")) or ts
            elif kind == "turn_context":
                model = payload.get("model") or model
                cwd = payload.get("cwd") or cwd
            elif kind == "event_msg" and payload.get("type") == "token_count":
                info = payload.get("info")
                if isinstance(info, dict):
                    total = info.get("total_token_usage")
                    if isinstance(total, dict):
                        # Cumulative: keep the latest, never accumulate.
                        final_usage = total

    if final_usage is None:
        return None

    ts = started or last_ts
    if ts is None:
        return None

    total_in = int(final_usage.get("input_tokens") or 0)
    cached = int(final_usage.get("cached_input_tokens") or 0)
    # input_tokens includes the cached portion; split so cached tokens are
    # priced at the cache-read rate rather than full input rate.
    uncached = max(total_in - cached, 0)

    return UsageRecord(
        tool=TOOL,
        ts=ts,
        session_id=session_id or os.path.basename(path),
        model=model,
        project=cwd,
        input_tokens=uncached,
        output_tokens=int(final_usage.get("output_tokens") or 0),
        cache_read_tokens=cached,
        cache_write_tokens=int(final_usage.get("cache_write_input_tokens") or 0),
        reasoning_tokens=int(final_usage.get("reasoning_output_tokens") or 0),
        dedupe_key=session_id or path,
    )


def collect(errors: Optional[List[str]] = None) -> List[UsageRecord]:
    records: List[UsageRecord] = []
    seen = set()
    for path in _rollouts():
        try:
            record = _session_from_file(path)
        except Exception as exc:  # a malformed rollout must not kill the scan
            if errors is not None:
                errors.append("{}: {}".format(path, exc))
            continue
        if record is None:
            continue
        if record.dedupe_key in seen:
            continue
        seen.add(record.dedupe_key)
        records.append(record)
    return records
