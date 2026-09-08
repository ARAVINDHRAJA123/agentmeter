"""Burn-rate windows, rate-limit correlation and cache efficiency.

These answer the three questions the raw totals cannot:

  "why did I run out?"    -> burn windows and recorded refusals
  "when did I run out?"   -> limit events, with the burn that preceded them
  "why is it so expensive?" -> cache efficiency

Nothing here estimates a plan ceiling. The logs do not record one, and inventing
a percentage-of-limit would be the most useful-looking lie the tool could tell.
What it reports instead is your own burn next to the moments you were actually
refused, which is evidence you can act on.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

from . import pricing

# Claude Code's usage limits are scoped to rolling 5-hour blocks, so that is the
# window that makes burn comparable to the limit you actually hit.
WINDOW_HOURS = 5


@dataclass
class Window:
    start: _dt.datetime
    end: _dt.datetime
    tokens: int = 0
    cost: float = 0.0
    records: int = 0
    sessions: set = field(default_factory=set)
    limit_events: int = 0

    @property
    def session_count(self) -> int:
        return len(self.sessions)


def burn_windows(
    records: Iterable,
    events: Optional[Iterable] = None,
    hours: int = WINDOW_HOURS,
    prices=None,
) -> List[Window]:
    """Bucket usage into fixed blocks anchored to the local day.

    Anchoring to midnight rather than to first activity keeps blocks stable
    between runs, so the same block means the same thing tomorrow.
    """
    table = prices if prices is not None else pricing.load_prices()
    records = sorted(records, key=lambda r: r.ts)
    if not records:
        return []

    span = _dt.timedelta(hours=hours)
    buckets: Dict[_dt.datetime, Window] = {}

    def bucket_start(ts: _dt.datetime) -> _dt.datetime:
        local = ts.astimezone()
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        index = int((local - midnight).total_seconds() // span.total_seconds())
        return midnight + index * span

    for record in records:
        start = bucket_start(record.ts)
        window = buckets.get(start)
        if window is None:
            window = buckets[start] = Window(start=start, end=start + span)
        window.records += 1
        window.tokens += record.total_tokens
        window.sessions.add((record.tool, record.session_id))
        cost = pricing.cost_of(record, table)
        if cost:
            window.cost += cost

    for event in events or []:
        if event.kind != "rate_limit":
            continue
        start = bucket_start(event.ts)
        window = buckets.get(start)
        if window is not None:
            window.limit_events += 1

    return sorted(buckets.values(), key=lambda w: w.start)


@dataclass
class LimitReport:
    event: object
    tokens_before: int
    cost_before: float
    minutes_of_activity: int
    sessions_before: int


def limit_reports(
    records: Iterable, events: Iterable, lookback_hours: int = WINDOW_HOURS, prices=None
) -> List[LimitReport]:
    """For each recorded rate limit, the usage in the window leading up to it."""
    table = prices if prices is not None else pricing.load_prices()
    records = sorted(records, key=lambda r: r.ts)
    reports: List[LimitReport] = []
    span = _dt.timedelta(hours=lookback_hours)

    for event in events:
        if event.kind != "rate_limit":
            continue
        window_start = event.ts - span
        preceding = [r for r in records if window_start <= r.ts <= event.ts]
        tokens = sum(r.total_tokens for r in preceding)
        cost = 0.0
        for record in preceding:
            value = pricing.cost_of(record, table)
            if value:
                cost += value
        if preceding:
            minutes = int(
                (preceding[-1].ts - preceding[0].ts).total_seconds() // 60
            )
        else:
            minutes = 0
        reports.append(
            LimitReport(
                event=event,
                tokens_before=tokens,
                cost_before=cost,
                minutes_of_activity=minutes,
                sessions_before=len({(r.tool, r.session_id) for r in preceding}),
            )
        )
    return reports


@dataclass
class CacheStats:
    key: str
    cache_read: int = 0
    cache_write: int = 0
    fresh_input: int = 0
    output: int = 0
    cost: float = 0.0
    cost_without_cache: float = 0.0

    @property
    def total_input(self) -> int:
        return self.cache_read + self.cache_write + self.fresh_input

    @property
    def hit_rate(self) -> Optional[float]:
        """Share of input tokens served from cache."""
        total = self.total_input
        return (self.cache_read / total) if total else None

    @property
    def saved(self) -> float:
        return self.cost_without_cache - self.cost

    @property
    def write_read_ratio(self) -> Optional[float]:
        """Writes per read. High means the cache is being rebuilt, not reused."""
        return (self.cache_write / self.cache_read) if self.cache_read else None


def cache_stats(records: Iterable, by: str = "tool", prices=None) -> List[CacheStats]:
    """Cache effectiveness, and what caching saved against paying full rate.

    A low hit rate on an agentic tool means the prompt prefix is being
    invalidated between turns -- the single most expensive thing that can
    silently go wrong, since every turn then re-pays full input rate.
    """
    table = prices if prices is not None else pricing.load_prices()
    buckets: Dict[str, CacheStats] = {}

    for record in records:
        if not record.tokens_known:
            continue
        key = record.tool if by == "tool" else (record.model or "(unknown model)")
        stats = buckets.get(key)
        if stats is None:
            stats = buckets[key] = CacheStats(key=key)

        stats.cache_read += record.cache_read_tokens
        stats.cache_write += record.cache_write_tokens
        stats.fresh_input += record.input_tokens
        stats.output += record.output_tokens

        cost = pricing.cost_of(record, table)
        if cost is None:
            continue
        stats.cost += cost

        # The same tokens with no cache at all: everything at full input rate.
        _, price = pricing.resolve(record.model, table)
        if price is not None:
            uncached = (
                (
                    record.input_tokens
                    + record.cache_read_tokens
                    + record.cache_write_tokens
                )
                * price.input
                + record.output_tokens * price.output
            ) / 1_000_000
            stats.cost_without_cache += uncached

    return sorted(buckets.values(), key=lambda s: -s.total_input)
