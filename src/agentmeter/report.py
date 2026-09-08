"""Self-contained HTML report.

The terminal output is the tool; this is for when you want to look at a month of
data at once, or show someone. It writes one .html file with everything inlined
-- no server, no network, no CDN, no JavaScript libraries. Open it with a
double-click, mail it to yourself, it still works.

Your usage data never leaves the file.
"""

from __future__ import annotations

import datetime as _dt
import html
from typing import List, Optional

from . import analyse, pricing, usage
from .render import human_tokens, money

_CSS = """
:root {
  --bg: #fbfaf9; --panel: #ffffff; --ink: #1c1a17; --muted: #6b6560;
  --line: #e6e1db; --accent: #b4532a; --good: #2f7d5d; --warn: #b8860b;
  --bad: #a8322b; --bar: #d9d2c9;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #171614; --panel: #201e1b; --ink: #ece7e1; --muted: #9c948b;
    --line: #322e2a; --accent: #e08a5f; --good: #6dbb95; --warn: #d9ad4a;
    --bad: #e0736a; --bar: #3a352f;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--ink);
  font: 15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  padding: 32px 20px 64px;
}
.wrap { max-width: 940px; margin: 0 auto; }
h1 { font-size: 26px; margin: 0 0 4px; letter-spacing: -0.02em; }
h2 { font-size: 16px; margin: 34px 0 12px; letter-spacing: -0.01em; }
.sub { color: var(--muted); font-size: 13px; margin-bottom: 26px; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }
.card {
  background: var(--panel); border: 1px solid var(--line);
  border-radius: 10px; padding: 14px 16px;
}
.card .label { font-size: 11px; text-transform: uppercase; letter-spacing: 0.07em; color: var(--muted); }
.card .value { font-size: 23px; font-weight: 650; margin-top: 5px; letter-spacing: -0.02em; }
.card .note { font-size: 12px; color: var(--muted); margin-top: 3px; }
.panel {
  background: var(--panel); border: 1px solid var(--line);
  border-radius: 10px; padding: 4px 16px 12px; overflow-x: auto;
}
table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
th {
  text-align: left; font-size: 11px; text-transform: uppercase;
  letter-spacing: 0.06em; color: var(--muted); font-weight: 600;
  padding: 11px 8px 7px; border-bottom: 1px solid var(--line); white-space: nowrap;
}
td { padding: 7px 8px; border-bottom: 1px solid var(--line); }
tr:last-child td { border-bottom: 0; }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.name { font-weight: 550; }
.good { color: var(--good); } .warn { color: var(--warn); } .bad { color: var(--bad); }
.muted { color: var(--muted); }
.barcell { width: 46%; min-width: 130px; }
.bar { height: 9px; background: var(--bar); border-radius: 5px; overflow: hidden; }
.bar > i { display: block; height: 100%; background: var(--accent); border-radius: 5px; }
.bar.hit > i { background: var(--bad); }
.note-block {
  font-size: 12.5px; color: var(--muted); margin-top: 10px;
  border-left: 2px solid var(--line); padding-left: 11px;
}
footer { margin-top: 44px; font-size: 12px; color: var(--muted); }
"""


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _card(label, value, note="") -> str:
    return (
        '<div class="card"><div class="label">{}</div>'
        '<div class="value">{}</div>'
        '<div class="note">{}</div></div>'
    ).format(_esc(label), _esc(value), _esc(note))


def _table(headers, rows, aligns=None) -> str:
    aligns = aligns or ["l"] * len(headers)
    head = "".join(
        '<th class="{}">{}</th>'.format("num" if a == "r" else "", _esc(h))
        for h, a in zip(headers, aligns)
    )
    body = []
    for row in rows:
        cells = []
        for cell, align in zip(row, aligns):
            if isinstance(cell, tuple):  # (text, css_class)
                text, klass = cell
                klass = "{} {}".format("num" if align == "r" else "", klass).strip()
                cells.append('<td class="{}">{}</td>'.format(klass, _esc(text)))
            elif isinstance(cell, dict):  # raw html, already safe
                cells.append(
                    '<td class="{}">{}</td>'.format(
                        "num" if align == "r" else cell.get("class", ""),
                        cell["html"],
                    )
                )
            else:
                cells.append(
                    '<td class="{}">{}</td>'.format(
                        "num" if align == "r" else "", _esc(cell)
                    )
                )
        body.append("<tr>{}</tr>".format("".join(cells)))
    return (
        '<div class="panel"><table><thead><tr>{}</tr></thead>'
        "<tbody>{}</tbody></table></div>"
    ).format(head, "".join(body) or '<tr><td class="muted">nothing to show</td></tr>')


def build(scan_result, days: int = 30, prices=None) -> str:
    table = prices if prices is not None else pricing.load_prices()
    records = usage.within_days(scan_result.records, days)
    events = usage.within_days(scan_result.events, days)
    grand = usage.totals(records, table)
    window = "last {} days".format(days) if days else "all time"
    generated = _dt.datetime.now().astimezone().strftime("%d %b %Y, %H:%M")

    parts = [
        "<title>agentmeter report</title>",
        "<style>{}</style>".format(_CSS),
        '<div class="wrap">',
        "<h1>agentmeter</h1>",
        '<div class="sub">Local AI coding tool usage &middot; {} &middot; generated {}</div>'.format(
            _esc(window), _esc(generated)
        ),
    ]

    # ---------------------------------------------------------------- cards
    reports = analyse.limit_reports(records, events, prices=table)
    stats = analyse.cache_stats(records, prices=table)
    saved = sum(s.saved for s in stats)

    cards = [
        _card("API-equivalent", money(grand.cost), "not a bill — see below"),
        _card("Tokens", human_tokens(grand.total_tokens), "{} sessions".format(grand.session_count)),
        _card("Saved by caching", money(saved), "vs full input rate"),
    ]
    if reports:
        median = sorted(r.tokens_before for r in reports)[len(reports) // 2]
        cards.append(
            _card(
                "Rate limits hit",
                str(len(reports)),
                "usually after {} in {}h".format(
                    human_tokens(median), analyse.WINDOW_HOURS
                ),
            )
        )
    parts.append('<div class="cards">{}</div>'.format("".join(cards)))

    # ---------------------------------------------------------------- by tool
    parts.append("<h2>Where it went</h2>")
    rows = []
    for bucket in usage.aggregate(records, "tool", table):
        note = ""
        if bucket.unpriced_records:
            note = " ({} unpriced)".format(bucket.unpriced_records)
        rows.append(
            [
                ("{}{}".format(bucket.key, note), "name"),
                bucket.session_count,
                human_tokens(bucket.total_tokens),
                money(bucket.cost),
            ]
        )
    parts.append(_table(["Tool", "Sessions", "Tokens", "API-equivalent"], rows, ["l", "r", "r", "r"]))

    # --------------------------------------------------------------- by model
    model_rows = []
    for bucket in usage.aggregate(records, "model", table)[:10]:
        model_rows.append(
            [
                (bucket.key, "name"),
                human_tokens(bucket.input_tokens + bucket.cache_read_tokens),
                human_tokens(bucket.output_tokens),
                money(bucket.cost) if not bucket.unpriced_records else "unpriced",
            ]
        )
    if model_rows:
        parts.append("<h2>By model</h2>")
        parts.append(
            _table(["Model", "Input", "Output", "API-equivalent"], model_rows, ["l", "r", "r", "r"])
        )

    # ------------------------------------------------------------- by project
    project_rows = []
    for bucket in usage.aggregate(records, "project", table)[:10]:
        name = bucket.key
        if name and name != "(no project)":
            name = name.rstrip("/").split("/")[-1] or name
        project_rows.append(
            [(name, "name"), bucket.session_count, human_tokens(bucket.total_tokens), money(bucket.cost)]
        )
    if project_rows:
        parts.append("<h2>By project</h2>")
        parts.append(
            _table(["Project", "Sessions", "Tokens", "API-equivalent"], project_rows, ["l", "r", "r", "r"])
        )

    # ------------------------------------------------------------------ burn
    windows = analyse.burn_windows(records, events, prices=table)
    if windows:
        peak = max(w.tokens for w in windows) or 1
        burn_rows = []
        for w in windows[-16:]:
            pct = int(round(w.tokens / peak * 100))
            bar = '<div class="bar{}"><i style="width:{}%"></i></div>'.format(
                " hit" if w.limit_events else "", pct
            )
            burn_rows.append(
                [
                    (w.start.strftime("%a %d %b %H:%M"), "name"),
                    human_tokens(w.tokens),
                    money(w.cost),
                    ("{}".format(w.limit_events) if w.limit_events else "–",
                     "bad" if w.limit_events else "muted"),
                    {"html": bar, "class": "barcell"},
                ]
            )
        parts.append("<h2>Burn per {}-hour block</h2>".format(analyse.WINDOW_HOURS))
        parts.append(
            _table(["Block", "Tokens", "Worth", "429s", ""], burn_rows, ["l", "r", "r", "r", "l"])
        )
        parts.append(
            '<div class="note-block">Red bars contain a recorded rate limit. '
            "Usage limits are scoped to rolling {}-hour blocks, so this is the "
            "shape that matters when you run out.</div>".format(analyse.WINDOW_HOURS)
        )

    # ----------------------------------------------------------------- cache
    if stats:
        cache_rows = []
        for s in stats:
            if s.hit_rate is None:
                hit = ("–", "muted")
            else:
                klass = "good" if s.hit_rate >= 0.8 else ("warn" if s.hit_rate >= 0.5 else "bad")
                hit = ("{:.0%}".format(s.hit_rate), klass)
            cache_rows.append(
                [
                    (s.key, "name"),
                    hit,
                    human_tokens(s.cache_read),
                    human_tokens(s.cache_write),
                    (money(s.saved), "good" if s.saved >= 0 else "bad"),
                ]
            )
        parts.append("<h2>Cache efficiency</h2>")
        parts.append(
            _table(
                ["Tool", "Hit rate", "From cache", "Cache writes", "Saved"],
                cache_rows,
                ["l", "r", "r", "r", "r"],
            )
        )
        parts.append(
            '<div class="note-block">Cache reads cost 10% of full input rate; '
            "cache writes cost 125%. A low hit rate means the prompt prefix keeps "
            "changing, so every turn re-pays full price for context it already "
            "sent. A negative saving means writes were never read back.</div>"
        )

    # ---------------------------------------------------------------- limits
    if reports:
        limit_rows = []
        for r in reports[-12:]:
            project = r.event.project or ""
            project = project.rstrip("/").split("/")[-1] if project else "–"
            limit_rows.append(
                [
                    (r.event.ts.astimezone().strftime("%d %b %H:%M"), "name"),
                    human_tokens(r.tokens_before),
                    money(r.cost_before),
                    r.sessions_before,
                    project,
                ]
            )
        parts.append("<h2>Rate limits</h2>")
        parts.append(
            _table(
                ["When", "Tokens before", "Worth", "Sessions", "Project"],
                limit_rows,
                ["l", "r", "r", "r", "l"],
            )
        )
        parts.append(
            '<div class="note-block">Usage in the {} hours before each refusal. '
            "Your plan’s ceiling is not recorded anywhere on disk, so this is "
            "your own burn next to the moments you were actually refused — "
            "not a percentage of a limit.</div>".format(analyse.WINDOW_HOURS)
        )

    # --------------------------------------------------------------- coverage
    cov_rows = []
    for status in scan_result.statuses:
        if not status.installed:
            state = ("not installed", "muted")
        elif status.parses_usage:
            state = ("usage tracked", "good")
        else:
            state = ("partial", "warn")
        cov_rows.append([(status.tool, "name"), state, (status.note, "muted")])
    parts.append("<h2>What this covers</h2>")
    parts.append(_table(["Tool", "State", "Notes"], cov_rows, ["l", "l", "l"]))

    parts.append(
        "<footer><strong>API-equivalent is not a bill.</strong> On a subscription "
        "you were not charged this — it is what the same tokens would have "
        "cost at pay-as-you-go rates, which is the value you drew from your plan. "
        "Unpriced models are excluded from totals rather than counted as free. "
        "Prices verified {}.<br>Generated locally by agentmeter. No data left "
        "this machine.</footer>".format(_esc(pricing.PRICES_VERIFIED))
    )
    parts.append("</div>")
    return "\n".join(parts)
