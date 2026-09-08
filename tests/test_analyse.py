import datetime as _dt

from agentmeter import analyse
from agentmeter.model import LimitEvent, UsageRecord


def _at(hour, day=1, minute=0):
    return _dt.datetime(2026, 9, day, hour, minute, tzinfo=_dt.timezone.utc).astimezone()


def _record(ts, tokens=1000, model="claude-sonnet-5", **kw):
    base = dict(
        tool="claude-code",
        ts=ts,
        session_id="s",
        model=model,
        project="/tmp/p",
        input_tokens=tokens,
    )
    base.update(kw)
    return UsageRecord(**base)


def _limit(ts):
    return LimitEvent(
        tool="claude-code", ts=ts, kind="rate_limit", status=429, session_id="s"
    )


# ------------------------------------------------------------------- windows


def test_records_fall_into_fixed_blocks():
    records = [_record(_at(1)), _record(_at(2)), _record(_at(7))]
    windows = analyse.burn_windows(records, hours=5)
    assert len(windows) == 2
    assert windows[0].records == 2
    assert windows[1].records == 1


def test_blocks_are_anchored_to_local_midnight():
    """A stable anchor means the same block means the same thing tomorrow.

    Asserted relative to local midnight rather than a fixed hour, so the test
    does not depend on the machine's timezone.
    """
    record = _record(_at(13))
    (window,) = analyse.burn_windows([record], hours=5)
    local = record.ts.astimezone()
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)

    offset = (window.start - midnight).total_seconds() / 3600
    assert offset % 5 == 0
    assert window.start <= local < window.end
    assert (window.end - window.start) == _dt.timedelta(hours=5)


def test_limit_events_are_attributed_to_their_block():
    records = [_record(_at(11))]
    windows = analyse.burn_windows(records, [_limit(_at(12))], hours=5)
    assert windows[0].limit_events == 1


def test_limit_outside_any_usage_block_is_not_attributed():
    records = [_record(_at(1))]
    windows = analyse.burn_windows(records, [_limit(_at(23))], hours=5)
    assert sum(w.limit_events for w in windows) == 0


def test_non_rate_limit_events_do_not_count():
    records = [_record(_at(11))]
    connection = LimitEvent(
        tool="claude-code", ts=_at(12), kind="connection", session_id="s"
    )
    windows = analyse.burn_windows(records, [connection], hours=5)
    assert windows[0].limit_events == 0


def test_empty_input_yields_no_windows():
    assert analyse.burn_windows([]) == []


# -------------------------------------------------------------------- limits


def test_report_counts_only_usage_before_the_refusal():
    records = [
        _record(_at(9), tokens=1000),   # inside the 5h lookback
        _record(_at(11), tokens=2000),  # inside
        _record(_at(14), tokens=9999),  # AFTER the refusal: must not count
    ]
    reports = analyse.limit_reports(records, [_limit(_at(12))])
    assert len(reports) == 1
    assert reports[0].tokens_before == 3000


def test_usage_older_than_the_lookback_is_excluded():
    records = [_record(_at(1), tokens=5000), _record(_at(11), tokens=1000)]
    reports = analyse.limit_reports(records, [_limit(_at(12))], lookback_hours=5)
    assert reports[0].tokens_before == 1000


def test_non_rate_limit_events_produce_no_report():
    connection = LimitEvent(
        tool="claude-code", ts=_at(12), kind="connection", session_id="s"
    )
    assert analyse.limit_reports([_record(_at(11))], [connection]) == []


def test_refusal_with_no_preceding_usage_is_still_reported():
    reports = analyse.limit_reports([], [_limit(_at(12))])
    assert len(reports) == 1
    assert reports[0].tokens_before == 0
    assert reports[0].minutes_of_activity == 0


# --------------------------------------------------------------------- cache


def test_hit_rate_is_share_of_input_served_from_cache():
    records = [
        _record(_at(1), input_tokens=100, cache_read_tokens=900, cache_write_tokens=0)
    ]
    (stats,) = analyse.cache_stats(records)
    assert stats.hit_rate == 0.9


def test_caching_saving_is_measured_against_full_input_rate():
    """1M cache-read tokens on Sonnet 5: $0.20 cached vs $2.00 uncached."""
    records = [_record(_at(1), input_tokens=0, cache_read_tokens=1_000_000)]
    (stats,) = analyse.cache_stats(records)
    assert round(stats.cost, 2) == 0.20
    assert round(stats.cost_without_cache, 2) == 2.00
    assert round(stats.saved, 2) == 1.80


def test_writes_never_read_back_are_a_net_loss():
    """Cache writes cost 1.25x input; with no reads that is pure overspend."""
    records = [_record(_at(1), input_tokens=0, cache_write_tokens=1_000_000)]
    (stats,) = analyse.cache_stats(records)
    assert stats.saved < 0
    assert stats.hit_rate == 0.0


def test_unpriced_records_do_not_break_cache_stats():
    records = [
        _record(_at(1), model="unknown-model", cache_read_tokens=1000),
        _record(_at(1), cache_read_tokens=1000),
    ]
    stats = analyse.cache_stats(records)
    assert stats  # no crash, and the priced record still contributes
    assert sum(s.cost for s in stats) > 0


def test_token_less_records_are_skipped():
    records = [_record(_at(1), tokens_known=False, input_tokens=500)]
    assert analyse.cache_stats(records) == []


def test_cache_stats_group_by_model():
    records = [
        _record(_at(1), model="claude-opus-5", cache_read_tokens=1000),
        _record(_at(1), model="claude-sonnet-5", cache_read_tokens=2000),
    ]
    keys = {s.key for s in analyse.cache_stats(records, by="model")}
    assert keys == {"claude-opus-5", "claude-sonnet-5"}


def test_hit_rate_is_none_without_input():
    records = [_record(_at(1), input_tokens=0, output_tokens=50)]
    (stats,) = analyse.cache_stats(records)
    assert stats.hit_rate is None
