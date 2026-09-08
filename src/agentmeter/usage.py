"""Aggregation and the subscription value comparison."""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

from . import pricing


@dataclass
class Bucket:
    key: str
    sessions: set = field(default_factory=set)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost: float = 0.0
    unpriced_records: int = 0
    records: int = 0

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )

    @property
    def session_count(self) -> int:
        return len(self.sessions)


def within_days(records: Iterable, days: Optional[int]) -> List:
    if not days:
        return list(records)
    cutoff = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=days)
    return [r for r in records if r.ts >= cutoff]


def _key_for(record, dimension: str) -> str:
    if dimension == "tool":
        return record.tool
    if dimension == "model":
        return record.model or "(unknown model)"
    if dimension == "project":
        return record.project or "(no project)"
    if dimension == "day":
        return record.ts.astimezone().strftime("%Y-%m-%d")
    if dimension == "month":
        return record.ts.astimezone().strftime("%Y-%m")
    if dimension == "session":
        return "{}/{}".format(record.tool, record.session_id[:12])
    if dimension == "hour":
        return record.ts.astimezone().strftime("%Y-%m-%d %H:00")
    raise ValueError("unknown dimension: {}".format(dimension))


def aggregate(records: Iterable, dimension: str = "tool", prices=None) -> List[Bucket]:
    table = prices if prices is not None else pricing.load_prices()
    buckets: Dict[str, Bucket] = {}
    for record in records:
        key = _key_for(record, dimension)
        bucket = buckets.get(key)
        if bucket is None:
            bucket = buckets[key] = Bucket(key=key)
        bucket.records += 1
        bucket.sessions.add((record.tool, record.session_id))
        bucket.input_tokens += record.input_tokens
        bucket.output_tokens += record.output_tokens
        bucket.cache_read_tokens += record.cache_read_tokens
        bucket.cache_write_tokens += record.cache_write_tokens
        cost = pricing.cost_of(record, table)
        if cost is None:
            bucket.unpriced_records += 1
        else:
            bucket.cost += cost
    ordered = sorted(buckets.values(), key=lambda b: (-b.cost, -b.total_tokens, b.key))
    return ordered


def totals(records: Iterable, prices=None) -> Bucket:
    table = prices if prices is not None else pricing.load_prices()
    combined = Bucket(key="total")
    for record in records:
        combined.records += 1
        combined.sessions.add((record.tool, record.session_id))
        combined.input_tokens += record.input_tokens
        combined.output_tokens += record.output_tokens
        combined.cache_read_tokens += record.cache_read_tokens
        combined.cache_write_tokens += record.cache_write_tokens
        cost = pricing.cost_of(record, table)
        if cost is None:
            combined.unpriced_records += 1
        else:
            combined.cost += cost
    return combined


def unpriced_models(records: Iterable, prices=None) -> Dict[str, int]:
    """Models seen in the data that have no price, and how many records each.

    Tools that do not report tokens at all are excluded -- their records are
    unpriceable for a different reason, and adding a price would not fix them.
    """
    table = prices if prices is not None else pricing.load_prices()
    missing: Dict[str, int] = {}
    for record in records:
        if not record.tokens_known:
            continue
        _, price = pricing.resolve(record.model, table)
        if price is None:
            key = record.model or "(unknown model)"
            missing[key] = missing.get(key, 0) + 1
    return missing


@dataclass
class PlanComparison:
    name: str
    monthly_cost: float
    ratio: float

    @property
    def worth_it(self) -> bool:
        return self.ratio >= 1.0


@dataclass
class ValueVerdict:
    tool: str
    window_days: int
    api_equivalent_cost: float
    plans: List[PlanComparison]
    unpriced_records: int


def value_for_tool(
    records, tool: str, days: int = 30, prices=None, subscriptions=None
) -> Optional[ValueVerdict]:
    """What this tool's tokens would have cost at API rates, against plan prices.

    Deliberately not a plan recommendation. Subscription tiers are rate-limited,
    not token-metered, so token counts cannot tell you which tier you need --
    only what the usage was worth. Every plan is shown with its ratio and the
    caller decides.

    `days` must be positive: the result is normalised to 30 days, and there is no
    meaningful monthly figure for an all-time window.
    """
    if not days or days <= 0:
        raise ValueError("value_for_tool needs a positive day window")

    plans = (subscriptions or pricing.load_subscriptions()).get(tool)
    if not plans:
        return None
    scoped = [r for r in within_days(records, days) if r.tool == tool]
    if not scoped:
        return None

    bucket = totals(scoped, prices)
    # Scale to a full month so a 7-day window is comparable to a monthly price.
    monthly = bucket.cost * (30.0 / days)

    comparisons = [
        PlanComparison(name=name, monthly_cost=cost, ratio=(monthly / cost) if cost else 0.0)
        for name, cost in plans
    ]

    return ValueVerdict(
        tool=tool,
        window_days=days,
        api_equivalent_cost=monthly,
        plans=comparisons,
        unpriced_records=bucket.unpriced_records,
    )
