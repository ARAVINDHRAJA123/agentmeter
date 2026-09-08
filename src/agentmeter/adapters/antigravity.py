"""Google Antigravity adapter -- partial by design.

Antigravity stores each conversation as a SQLite database under
~/.gemini/antigravity/conversations/<uuid>.db. The interesting columns
(`gen_metadata.data`, `steps.step_payload`) hold serialised protobuf, not JSON.

Model identifiers survive as length-prefixed strings inside those blobs and can
be recovered, so we can report *that* a session ran and *which* model it used.
Token counts are not recoverable without the .proto schema, so every record is
emitted with tokens_known=False: it counts as activity, and is never priced.

Reporting an unpriceable session honestly is the point. Guessing a token count
here would quietly corrupt every total the tool prints.
"""

from __future__ import annotations

import datetime as _dt
import os
import re
import sqlite3
from typing import Iterator, List, Optional

from ..model import ToolStatus, UsageRecord

TOOL = "antigravity"

# Model ids as they appear inside the protobuf blobs, e.g. "gemini-3.7-flash".
_MODEL_RE = re.compile(rb"(gemini-[0-9][0-9A-Za-z.\-]{1,32})")


def root() -> str:
    return os.path.expanduser("~/.gemini/antigravity")


def _conversations_dir() -> str:
    return os.path.join(root(), "conversations")


def detect() -> ToolStatus:
    conversations = _conversations_dir()
    if not os.path.isdir(conversations):
        return ToolStatus(TOOL, installed=False, note="no ~/.gemini/antigravity")
    return ToolStatus(
        TOOL,
        installed=True,
        root=root(),
        parses_usage=False,
        note="sessions and models only -- token counts are protobuf-encoded, not priced",
    )


def _databases() -> Iterator[str]:
    conversations = _conversations_dir()
    if not os.path.isdir(conversations):
        return
    for name in sorted(os.listdir(conversations)):
        if name.endswith(".db"):
            yield os.path.join(conversations, name)


def _model_of(path: str) -> Optional[str]:
    """Most frequent gemini-* string in the metadata blobs."""
    counts = {}
    try:
        # Read-only, and never create a file that does not exist.
        uri = "file:{}?mode=ro".format(path.replace("?", "%3f").replace("#", "%23"))
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
    except sqlite3.Error:
        return None
    try:
        cur = conn.execute("SELECT data FROM gen_metadata LIMIT 500")
        for (blob,) in cur:
            if not isinstance(blob, (bytes, bytearray)):
                continue
            for match in _MODEL_RE.findall(bytes(blob)):
                name = match.decode("ascii", "ignore").rstrip(".-")
                counts[name] = counts.get(name, 0) + 1
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if not counts:
        return None
    return max(counts.items(), key=lambda kv: kv[1])[0]


def collect(errors: Optional[List[str]] = None) -> List[UsageRecord]:
    records: List[UsageRecord] = []
    for path in _databases():
        try:
            stat = os.stat(path)
        except OSError as exc:
            if errors is not None:
                errors.append("{}: {}".format(path, exc))
            continue
        try:
            model = _model_of(path)
        except Exception as exc:
            if errors is not None:
                errors.append("{}: {}".format(path, exc))
            model = None

        records.append(
            UsageRecord(
                tool=TOOL,
                ts=_dt.datetime.fromtimestamp(stat.st_mtime, _dt.timezone.utc),
                session_id=os.path.splitext(os.path.basename(path))[0],
                model=model,
                project=None,
                tokens_known=False,
                dedupe_key=path,
            )
        )
    return records
