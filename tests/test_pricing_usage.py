import datetime as _dt

from agentmeter import pricing, usage
from agentmeter.model import UsageRecord


def _record(**kw):
    base = dict(
        tool="claude-code",
        ts=_dt.datetime.now(_dt.timezone.utc),
        session_id="s",
        model="claude-sonnet-5",
        project="/tmp/p",
    )
    base.update(kw)
    return UsageRecord(**base)


def test_unknown_model_is_unpriced_not_free():
    """Returning 0.0 for an unknown model silently understates every total."""
    record = _record(model="some-model-released-tomorrow", input_tokens=1_000_000)
    assert pricing.cost_of(record) is None


def test_known_model_prices_each_token_class():
    record = _record(
        model="claude-sonnet-5",
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_tokens=1_000_000,
        cache_write_tokens=1_000_000,
    )
    # $2 input + $10 output + $0.20 cache read (10%) + $2.50 cache write (125%)
    assert pricing.cost_of(record) == 14.70


def test_date_suffix_resolves_to_base_model():
    name, price = pricing.resolve("claude-haiku-4-5-20251001")
    assert name == "claude-haiku-4-5"
    assert price is not None


def test_vendor_prefix_resolves():
    assert pricing.resolve("anthropic.claude-opus-5")[1] is not None
    assert pricing.resolve("openai/gpt-5.4")[1] is not None


def test_unknown_model_is_reported_verbatim():
    name, price = pricing.resolve("totally-unknown")
    assert name == "totally-unknown"
    assert price is None


def test_none_model_resolves_to_nothing():
    assert pricing.resolve(None) == (None, None)


def test_tokens_unknown_records_are_never_priced():
    record = _record(tokens_known=False, input_tokens=999)
    assert pricing.cost_of(record) is None


def test_fable_uses_its_own_cache_read_rate():
    record = _record(model="claude-fable-5-1", cache_read_tokens=1_000_000)
    assert pricing.cost_of(record) == 0.25  # not 10% of $10


def test_override_file_replaces_bundled_price(tmp_path, monkeypatch):
    override = tmp_path / "pricing.json"
    override.write_text('{"models": {"my-model": {"input": 1.0, "output": 2.0}}}')
    monkeypatch.setattr(pricing, "PRICING_OVERRIDE", str(override))
    prices = pricing.load_prices()
    assert prices["my-model"].input == 1.0
    # bundled entries survive
    assert "claude-opus-5" in prices


def test_malformed_override_is_ignored(tmp_path, monkeypatch):
    override = tmp_path / "pricing.json"
    override.write_text("{ not json")
    monkeypatch.setattr(pricing, "PRICING_OVERRIDE", str(override))
    assert "claude-opus-5" in pricing.load_prices()


# --------------------------------------------------------------------- usage


def test_unpriced_records_are_excluded_and_counted():
    records = [
        _record(model="claude-sonnet-5", input_tokens=1_000_000),
        _record(model="mystery-model", input_tokens=1_000_000),
    ]
    total = usage.totals(records)
    assert total.cost == 2.0
    assert total.unpriced_records == 1


def test_sessions_are_deduped_across_records():
    records = [
        _record(session_id="a", input_tokens=1),
        _record(session_id="a", input_tokens=1),
        _record(session_id="b", input_tokens=1),
    ]
    assert usage.totals(records).session_count == 2


def test_same_session_id_in_different_tools_counts_twice():
    records = [
        _record(tool="claude-code", session_id="1"),
        _record(tool="codex", session_id="1"),
    ]
    assert usage.totals(records).session_count == 2


def test_window_filters_by_age():
    now = _dt.datetime.now(_dt.timezone.utc)
    records = [
        _record(ts=now, input_tokens=1),
        _record(ts=now - _dt.timedelta(days=45), input_tokens=1),
    ]
    assert len(usage.within_days(records, 30)) == 1
    assert len(usage.within_days(records, 0)) == 2
    assert len(usage.within_days(records, None)) == 2


def test_unpriced_models_excludes_token_less_tools():
    """A tool that reports no tokens is unpriceable for a different reason.

    Listing it as "no price on file" would send the user off to add a price that
    would change nothing.
    """
    records = [
        _record(tool="antigravity", model="gemini-3.7-flash", tokens_known=False),
        _record(model="mystery", input_tokens=10),
    ]
    missing = usage.unpriced_models(records)
    assert "mystery" in missing
    assert "gemini-3.7-flash" not in missing


def test_value_normalises_a_short_window_to_a_month():
    now = _dt.datetime.now(_dt.timezone.utc)
    # $2 of spend in a 7-day window -> ~$8.57/month
    records = [_record(ts=now, model="claude-sonnet-5", input_tokens=1_000_000)]
    verdict = usage.value_for_tool(records, "claude-code", days=7)
    assert verdict is not None
    assert round(verdict.api_equivalent_cost, 2) == round(2.0 * 30 / 7, 2)


def test_value_returns_none_without_usage():
    assert usage.value_for_tool([], "claude-code", days=30) is None


def test_value_rejects_a_non_positive_window():
    """All-time spend has no meaningful ratio against a monthly price."""
    records = [_record(model="claude-sonnet-5", input_tokens=1_000_000)]
    for bad in (0, -1, None):
        try:
            usage.value_for_tool(records, "claude-code", days=bad)
        except ValueError:
            continue
        raise AssertionError("expected ValueError for days={!r}".format(bad))


def test_value_reports_every_plan():
    records = [_record(model="claude-sonnet-5", input_tokens=1_000_000)]
    verdict = usage.value_for_tool(records, "claude-code", days=30)
    assert [p.name for p in verdict.plans] == ["Pro", "Max 5x", "Max 20x"]
    # $2/month of value: worth less than even the cheapest plan.
    assert all(not p.worth_it for p in verdict.plans)


def test_heavy_usage_beats_the_top_plan():
    records = [_record(model="claude-opus-5", output_tokens=100_000_000)]  # $2,500
    verdict = usage.value_for_tool(records, "claude-code", days=30)
    assert all(p.worth_it for p in verdict.plans)
    assert verdict.plans[-1].ratio == 2500.0 / 200.0


def test_subscription_override_is_applied(tmp_path, monkeypatch):
    override = tmp_path / "pricing.json"
    override.write_text('{"subscriptions": {"claude-code": [["Team", 150.0]]}}')
    monkeypatch.setattr(pricing, "PRICING_OVERRIDE", str(override))
    plans = pricing.load_subscriptions()
    assert plans["claude-code"] == [("Team", 150.0)]
    assert "codex" in plans  # untouched tools survive


def test_aggregate_groups_by_dimension():
    records = [
        _record(model="claude-opus-5", input_tokens=1_000_000),
        _record(model="claude-sonnet-5", input_tokens=1_000_000),
        _record(model="claude-sonnet-5", input_tokens=1_000_000),
    ]
    buckets = {b.key: b for b in usage.aggregate(records, "model")}
    assert buckets["claude-sonnet-5"].input_tokens == 2_000_000
    assert buckets["claude-opus-5"].cost == 5.0
