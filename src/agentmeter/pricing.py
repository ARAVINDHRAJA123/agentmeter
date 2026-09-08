"""Model pricing.

Prices drift. Rather than pretend a hard-coded table is authoritative, every
price carries the date it was last verified, unknown models are reported as
unknown (never silently priced at zero), and the whole table can be overridden
from ~/.config/agentmeter/pricing.json.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Dict, Optional

# Date the bundled table below was last checked against vendor pricing pages.
PRICES_VERIFIED = "2026-09-08"

CONFIG_DIR = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "agentmeter"
)
PRICING_OVERRIDE = os.path.join(CONFIG_DIR, "pricing.json")


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: float
    output: float
    cache_read: Optional[float] = None  # default: 10% of input
    cache_write: Optional[float] = None  # default: 125% of input (5-minute TTL)

    def read_rate(self) -> float:
        return self.cache_read if self.cache_read is not None else self.input * 0.10

    def write_rate(self) -> float:
        return self.cache_write if self.cache_write is not None else self.input * 1.25


# Anthropic first-party API rates. Cache read = 0.1x input, cache write (5m) =
# 1.25x input unless the model overrides it.
_ANTHROPIC: Dict[str, Price] = {
    "claude-fable-5-1": Price(10.00, 50.00, cache_read=0.25),
    "claude-fable-5": Price(10.00, 50.00),
    "claude-mythos-5-1": Price(10.00, 50.00),
    "claude-opus-5": Price(5.00, 25.00),
    "claude-opus-4-8": Price(5.00, 25.00),
    "claude-opus-4-7": Price(5.00, 25.00),
    "claude-opus-4-6": Price(5.00, 25.00),
    "claude-sonnet-5": Price(2.00, 10.00),
    "claude-sonnet-4-6": Price(3.00, 15.00),
    "claude-haiku-4-5": Price(1.00, 5.00),
}

# OpenAI / Codex rates. Cached input bills at 10% of input; cache writes at
# 1.25x the uncached input rate. Short-context rates -- prompts over 272K input
# tokens are billed at 2x input / 1.5x output for the whole request, which this
# table does not model (it would under-report such requests).
_OPENAI: Dict[str, Price] = {
    "gpt-5.6-sol": Price(4.00, 20.00),
    "gpt-5.6-terra": Price(2.00, 12.00),
    "gpt-5.6-luna": Price(0.20, 1.20),
    "gpt-5.4": Price(2.50, 15.00),
    "gpt-5.1-codex": Price(1.25, 10.00),
    "gpt-5.1-codex-max": Price(1.25, 10.00),
    "gpt-5.1": Price(1.25, 10.00),
    "gpt-5": Price(1.25, 10.00),
}

DEFAULT_PRICES: Dict[str, Price] = {**_ANTHROPIC, **_OPENAI}


def load_prices() -> Dict[str, Price]:
    """Bundled table, with ~/.config/agentmeter/pricing.json layered on top."""
    prices = dict(DEFAULT_PRICES)
    try:
        with open(PRICING_OVERRIDE, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return prices
    for model, entry in (raw.get("models") or {}).items():
        try:
            prices[model] = Price(
                input=float(entry["input"]),
                output=float(entry["output"]),
                cache_read=(
                    float(entry["cache_read"]) if "cache_read" in entry else None
                ),
                cache_write=(
                    float(entry["cache_write"]) if "cache_write" in entry else None
                ),
            )
        except (KeyError, TypeError, ValueError):
            continue
    return prices


def resolve(model: Optional[str], prices: Optional[Dict[str, Price]] = None):
    """Look up a model, tolerating date suffixes and vendor prefixes.

    Returns (canonical_name, Price) or (model, None) when genuinely unknown.
    """
    if not model:
        return None, None
    table = prices if prices is not None else load_prices()

    name = model.strip()
    if name in table:
        return name, table[name]

    # Strip provider prefixes: "anthropic.claude-opus-5", "openai/gpt-5.1".
    for sep in (".", "/"):
        if sep in name:
            tail = name.rsplit(sep, 1)[1]
            if tail in table:
                return tail, table[tail]

    # Strip a trailing date snapshot: claude-haiku-4-5-20251001 -> claude-haiku-4-5.
    parts = name.split("-")
    while len(parts) > 1:
        parts.pop()
        candidate = "-".join(parts)
        if candidate in table:
            return candidate, table[candidate]

    return model, None


def cost_of(record, prices: Optional[Dict[str, Price]] = None) -> Optional[float]:
    """USD for one UsageRecord, or None when the model or tokens are unknown.

    None is a deliberate signal, not zero: an unpriced record must be visible as
    unpriced rather than quietly dragging an average down.
    """
    if not record.tokens_known:
        return None
    _, price = resolve(record.model, prices)
    if price is None:
        return None
    return (
        record.input_tokens * price.input
        + record.output_tokens * price.output
        + record.cache_read_tokens * price.read_rate()
        + record.cache_write_tokens * price.write_rate()
    ) / 1_000_000


# List subscription prices, USD/month, for the value comparison.
DEFAULT_SUBSCRIPTIONS = {
    "claude-code": [("Pro", 20.0), ("Max 5x", 100.0), ("Max 20x", 200.0)],
    "codex": [("Plus", 20.0), ("Pro", 200.0)],
}


def load_subscriptions() -> Dict[str, list]:
    """Bundled plan prices, with the override file layered on top.

    Same file as model prices, under a "subscriptions" key:
        {"subscriptions": {"claude-code": [["Max 20x", 200.0]]}}
    """
    plans = {tool: list(entries) for tool, entries in DEFAULT_SUBSCRIPTIONS.items()}
    try:
        with open(PRICING_OVERRIDE, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return plans
    for tool, entries in (raw.get("subscriptions") or {}).items():
        parsed = []
        for entry in entries or []:
            try:
                name, cost = entry[0], float(entry[1])
            except (IndexError, KeyError, TypeError, ValueError):
                continue
            parsed.append((str(name), cost))
        if parsed:
            plans[tool] = parsed
    return plans
