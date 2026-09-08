"""Adapter tests.

These encode the two accounting traps found in real transcripts. Both produce
plausible-looking numbers when they go wrong, so they are the tests that matter.
"""

import json
import os

from agentmeter.adapters import claude_code, codex


def _write(path, entries):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for entry in entries:
            fh.write(json.dumps(entry) + "\n")


def _assistant(msg_id, req_id, usage, ts="2026-09-01T10:00:00.000Z", model="claude-sonnet-5"):
    return {
        "type": "assistant",
        "timestamp": ts,
        "sessionId": "sess-1",
        "requestId": req_id,
        "uuid": "{}-{}".format(msg_id, req_id),
        "cwd": "/tmp/project",
        "message": {"id": msg_id, "model": model, "usage": usage},
    }


# --------------------------------------------------------------------- claude


def test_duplicate_records_counted_once(tmp_path, monkeypatch):
    """The same (message.id, requestId) is replayed by sidechains and resumes.

    On the real corpus this was 34,310 rows for 15,789 unique pairs -- summing
    blindly over-reports by ~117%.
    """
    root = tmp_path / "claude"
    usage = {"input_tokens": 100, "output_tokens": 50}
    _write(
        str(root / "projects" / "proj" / "s.jsonl"),
        [_assistant("msg_1", "req_1", usage)] * 6,
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root))

    records = claude_code.collect()
    assert len(records) == 1
    assert records[0].input_tokens == 100
    assert records[0].output_tokens == 50


def test_distinct_requests_are_kept(tmp_path, monkeypatch):
    root = tmp_path / "claude"
    usage = {"input_tokens": 10, "output_tokens": 5}
    _write(
        str(root / "projects" / "proj" / "s.jsonl"),
        [_assistant("msg_1", "req_1", usage), _assistant("msg_2", "req_2", usage)],
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root))
    assert len(claude_code.collect()) == 2


def test_iterations_are_a_fallback_not_an_addition(tmp_path, monkeypatch):
    """Top-level counters and `iterations` describe the same tokens.

    When both are populated they agree exactly; adding them double-counts.
    """
    root = tmp_path / "claude"
    both = {
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_read_input_tokens": 900,
        "cache_creation_input_tokens": 10,
        "iterations": [
            {
                "input_tokens": 100,
                "output_tokens": 50,
                "cache_read_input_tokens": 900,
                "cache_creation_input_tokens": 10,
            }
        ],
    }
    _write(str(root / "projects" / "p" / "s.jsonl"), [_assistant("m1", "r1", both)])
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root))

    (record,) = claude_code.collect()
    assert record.input_tokens == 100
    assert record.output_tokens == 50
    assert record.cache_read_tokens == 900
    assert record.cache_write_tokens == 10


def test_iterations_used_when_top_level_is_zero(tmp_path, monkeypatch):
    root = tmp_path / "claude"
    zeroed = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "iterations": [
            {"input_tokens": 2, "output_tokens": 381, "cache_read_input_tokens": 932960}
        ],
    }
    _write(str(root / "projects" / "p" / "s.jsonl"), [_assistant("m1", "r1", zeroed)])
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root))

    (record,) = claude_code.collect()
    assert record.output_tokens == 381
    assert record.cache_read_tokens == 932960


def test_synthetic_model_is_not_priced_as_a_real_one(tmp_path, monkeypatch):
    root = tmp_path / "claude"
    _write(
        str(root / "projects" / "p" / "s.jsonl"),
        [
            _assistant(
                "m1", "r1", {"input_tokens": 5, "output_tokens": 5}, model="<synthetic>"
            )
        ],
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root))
    (record,) = claude_code.collect()
    assert record.model is None


def test_malformed_lines_are_skipped(tmp_path, monkeypatch):
    root = tmp_path / "claude"
    path = root / "projects" / "p" / "s.jsonl"
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with open(str(path), "w", encoding="utf-8") as fh:
        fh.write("not json\n")
        fh.write("\n")
        fh.write(json.dumps({"type": "user", "message": {}}) + "\n")
        fh.write(json.dumps(_assistant("m", "r", {"input_tokens": 1})) + "\n")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root))
    assert len(claude_code.collect()) == 1


# ---------------------------------------------------------------------- codex


def _rollout(tmp_path, totals, session="sess-a", model="gpt-5.6-luna"):
    path = tmp_path / "codex" / "sessions" / "2026" / "09" / "01" / (
        "rollout-2026-09-01T10-00-00-{}.jsonl".format(session)
    )
    entries = [
        {
            "type": "session_meta",
            "timestamp": "2026-09-01T10:00:00.000Z",
            "payload": {
                "session_id": session,
                "cwd": "/tmp/p",
                "model": model,
                "timestamp": "2026-09-01T10:00:00.000Z",
            },
        }
    ]
    for total in totals:
        entries.append(
            {
                "type": "event_msg",
                "timestamp": "2026-09-01T10:05:00.000Z",
                "payload": {"type": "token_count", "info": {"total_token_usage": total}},
            }
        )
    _write(str(path), entries)
    return path


def test_cumulative_token_counts_are_not_summed(tmp_path, monkeypatch):
    """`total_token_usage` grows monotonically within a session.

    A real rollout ran 23,223 -> ... -> 1,182,826 across 25 events. Summing them
    inflates that session roughly 12x.
    """
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    _rollout(
        tmp_path,
        [
            {"input_tokens": 100, "output_tokens": 10, "cached_input_tokens": 0},
            {"input_tokens": 250, "output_tokens": 25, "cached_input_tokens": 50},
            {"input_tokens": 400, "output_tokens": 40, "cached_input_tokens": 100},
        ],
    )
    (record,) = codex.collect()
    # Final reading only: 400 total input, of which 100 was cached.
    assert record.input_tokens == 300
    assert record.cache_read_tokens == 100
    assert record.output_tokens == 40


def test_cached_tokens_are_split_out_of_input(tmp_path, monkeypatch):
    """`input_tokens` is inclusive of `cached_input_tokens`.

    Without the split, cached tokens get charged the full input rate -- 10x too
    much on OpenAI's pricing.
    """
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    _rollout(
        tmp_path,
        [{"input_tokens": 1000, "output_tokens": 10, "cached_input_tokens": 900}],
    )
    (record,) = codex.collect()
    assert record.input_tokens == 100
    assert record.cache_read_tokens == 900
    assert record.input_tokens + record.cache_read_tokens == 1000


def test_cached_greater_than_input_does_not_go_negative(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    _rollout(
        tmp_path,
        [{"input_tokens": 100, "output_tokens": 1, "cached_input_tokens": 500}],
    )
    (record,) = codex.collect()
    assert record.input_tokens == 0


def test_sessions_without_token_events_are_dropped(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    _rollout(tmp_path, [])
    assert codex.collect() == []


def test_each_session_counted_once(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    _rollout(tmp_path, [{"input_tokens": 10, "output_tokens": 1}], session="a")
    _rollout(tmp_path, [{"input_tokens": 20, "output_tokens": 2}], session="b")
    records = codex.collect()
    assert len(records) == 2
    assert {r.session_id for r in records} == {"a", "b"}


def test_missing_directories_are_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "nope"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "also-nope"))
    assert claude_code.collect() == []
    assert codex.collect() == []
    assert claude_code.detect().installed is False
    assert codex.detect().installed is False
