"""agentmeter command line."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from typing import List

from . import (
    __version__,
    adapters,
    analyse,
    contextlint,
    keyguard,
    lint,
    memsync,
    pricing,
    render,
    report,
    usage,
)
from .render import Style, human_tokens, money

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_ERROR = 2


# --------------------------------------------------------------------------


def cmd_tools(args) -> int:
    style = Style()
    statuses = adapters.detect_all()
    if args.json:
        print(
            json.dumps(
                [
                    {
                        "tool": s.tool,
                        "installed": s.installed,
                        "root": s.root,
                        "parses_usage": s.parses_usage,
                        "note": s.note,
                    }
                    for s in statuses
                ],
                indent=2,
            )
        )
        return EXIT_OK

    print(render.heading("Detected tools", style))
    rows = []
    for s in statuses:
        if not s.installed:
            state = style.dim("not installed")
        elif s.parses_usage:
            state = style.green("usage tracked")
        else:
            state = style.yellow("partial")
        rows.append([s.tool, state, s.note])
    print(render.table(["TOOL", "STATE", "NOTES"], rows, style, align="lll"))
    return EXIT_OK


def _window_label(days) -> str:
    return "last {} days".format(days) if days else "all time"


def _scan(args):
    only = [t.strip() for t in args.tool.split(",")] if getattr(args, "tool", None) else None
    result = adapters.scan(only)
    return result


def cmd_usage(args) -> int:
    style = Style()
    result = _scan(args)
    records = usage.within_days(result.records, args.days)
    prices = pricing.load_prices()
    buckets = usage.aggregate(records, args.by, prices)
    grand = usage.totals(records, prices)
    if getattr(args, "top", None):
        buckets = buckets[: args.top]

    if getattr(args, "csv", False):
        writer = csv.writer(sys.stdout)
        writer.writerow(
            [
                args.by,
                "sessions",
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "cache_write_tokens",
                "api_equivalent_usd",
                "unpriced_records",
            ]
        )
        for b in buckets:
            writer.writerow(
                [
                    b.key,
                    b.session_count,
                    b.input_tokens,
                    b.output_tokens,
                    b.cache_read_tokens,
                    b.cache_write_tokens,
                    "{:.4f}".format(b.cost),
                    b.unpriced_records,
                ]
            )
        return EXIT_OK

    if args.json:
        print(
            json.dumps(
                {
                    "window_days": args.days,
                    "dimension": args.by,
                    "prices_verified": pricing.PRICES_VERIFIED,
                    "totals": {
                        "sessions": grand.session_count,
                        "input_tokens": grand.input_tokens,
                        "output_tokens": grand.output_tokens,
                        "cache_read_tokens": grand.cache_read_tokens,
                        "cache_write_tokens": grand.cache_write_tokens,
                        "api_equivalent_usd": round(grand.cost, 4),
                        "unpriced_records": grand.unpriced_records,
                    },
                    "buckets": [
                        {
                            "key": b.key,
                            "sessions": b.session_count,
                            "input_tokens": b.input_tokens,
                            "output_tokens": b.output_tokens,
                            "cache_read_tokens": b.cache_read_tokens,
                            "cache_write_tokens": b.cache_write_tokens,
                            "api_equivalent_usd": round(b.cost, 4),
                            "unpriced_records": b.unpriced_records,
                        }
                        for b in buckets
                    ],
                    "errors": result.errors,
                },
                indent=2,
            )
        )
        return EXIT_OK

    print(
        render.heading(
            "Usage by {} ({})".format(args.by, _window_label(args.days)), style
        )
    )

    rows = []
    for b in buckets:
        cost = money(b.cost)
        if b.unpriced_records:
            cost += style.dim(" +{}?".format(b.unpriced_records))
        rows.append(
            [
                b.key,
                str(b.session_count),
                human_tokens(b.input_tokens),
                human_tokens(b.output_tokens),
                human_tokens(b.cache_read_tokens),
                cost,
            ]
        )
    print(
        render.table(
            ["KEY", "SESSIONS", "INPUT", "OUTPUT", "CACHE RD", "API-EQUIV"], rows, style
        )
    )

    print()
    print(
        "  {}  {} sessions, {} tokens, {} at API rates".format(
            style.bold("TOTAL"),
            grand.session_count,
            human_tokens(grand.total_tokens),
            style.bold(money(grand.cost)),
        )
    )
    if grand.unpriced_records:
        print(
            style.dim(
                "  {} records could not be priced and are excluded from the "
                "total.".format(grand.unpriced_records)
            )
        )
        missing = usage.unpriced_models(records, prices)
        if missing:
            listed = ", ".join(
                "{} ({})".format(name, count)
                for name, count in sorted(missing.items(), key=lambda kv: -kv[1])
            )
            print(style.yellow("  no price on file for: {}".format(listed)))
            print(
                style.dim(
                    "  add rates to {} to include them.".format(pricing.PRICING_OVERRIDE)
                )
            )
    print(
        style.dim(
            "  API-equivalent = what these tokens would cost at pay-as-you-go rates "
            "(prices verified {}).".format(pricing.PRICES_VERIFIED)
        )
    )
    print(
        style.dim(
            "  On a subscription you were not billed this; it is the value you drew "
            "from the plan."
        )
    )
    for err in result.errors[:5]:
        print(style.yellow("  warn: " + err))
    return EXIT_OK


def cmd_value(args) -> int:
    style = Style()
    if args.days <= 0:
        print(
            style.red("--days must be positive: value is normalised to a month"),
            file=sys.stderr,
        )
        return EXIT_ERROR

    result = _scan(args)
    prices = pricing.load_prices()
    subscriptions = pricing.load_subscriptions()
    verdicts = []
    for tool in subscriptions:
        verdict = usage.value_for_tool(
            result.records, tool, args.days, prices, subscriptions
        )
        if verdict is not None:
            verdicts.append(verdict)

    if args.json:
        print(
            json.dumps(
                {
                    "window_days": args.days,
                    "prices_verified": pricing.PRICES_VERIFIED,
                    "tools": [
                        {
                            "tool": v.tool,
                            "api_equivalent_usd_per_month": round(
                                v.api_equivalent_cost, 4
                            ),
                            "unpriced_records": v.unpriced_records,
                            "plans": [
                                {
                                    "name": p.name,
                                    "monthly_cost_usd": p.monthly_cost,
                                    "ratio": round(p.ratio, 4),
                                    "worth_it": p.worth_it,
                                }
                                for p in v.plans
                            ],
                        }
                        for v in verdicts
                    ],
                },
                indent=2,
            )
        )
        return EXIT_OK

    print(render.heading("Subscription value (last {} days)".format(args.days), style))
    if not verdicts:
        print(style.dim("  no usage found for any subscription tool in this window"))
        return EXIT_OK

    for verdict in verdicts:
        print()
        print("  {}".format(style.bold(verdict.tool)))
        print(
            "    Tokens used were worth {} at API rates, per 30 days".format(
                style.bold(money(verdict.api_equivalent_cost))
            )
        )
        rows = []
        for plan in verdict.plans:
            colour = style.green if plan.worth_it else style.yellow
            rows.append(
                [
                    plan.name,
                    money(plan.monthly_cost),
                    colour("{:.2f}x".format(plan.ratio)),
                    colour(
                        "plan is cheaper than API"
                        if plan.worth_it
                        else "API would be cheaper"
                    ),
                ]
            )
        print(
            "\n".join(
                "    " + line
                for line in render.table(
                    ["PLAN", "PRICE", "RATIO", ""], rows, style, align="lrrl"
                ).splitlines()
            )
        )
        if verdict.unpriced_records:
            print(
                style.dim(
                    "    ({} records unpriced and excluded)".format(
                        verdict.unpriced_records
                    )
                )
            )

    print()
    print(
        style.dim(
            "  Plan tiers are rate-limited, not token-metered, so this compares value "
            "-- it does not tell you which tier you need."
        )
    )
    print(
        style.dim(
            "  List prices as of {}; override models and plans in {}.".format(
                pricing.PRICES_VERIFIED, pricing.PRICING_OVERRIDE
            )
        )
    )
    return EXIT_OK


def cmd_limits(args) -> int:
    style = Style()
    result = _scan(args)
    records = usage.within_days(result.records, args.days)
    events = [e for e in usage.within_days(result.events, args.days)]
    prices = pricing.load_prices()
    reports = analyse.limit_reports(records, events, prices=prices)
    other = [e for e in events if e.kind != "rate_limit"]

    if args.json:
        print(
            json.dumps(
                {
                    "window_days": args.days,
                    "rate_limits": [
                        {
                            "at": r.event.ts.astimezone().isoformat(),
                            "project": r.event.project,
                            "session": r.event.session_id,
                            "tokens_in_prior_5h": r.tokens_before,
                            "api_equivalent_usd_in_prior_5h": round(r.cost_before, 4),
                            "sessions_in_prior_5h": r.sessions_before,
                        }
                        for r in reports
                    ],
                    "other_failures": [
                        {
                            "at": e.ts.astimezone().isoformat(),
                            "kind": e.kind,
                            "detail": e.detail,
                        }
                        for e in other
                    ],
                },
                indent=2,
            )
        )
        return EXIT_OK

    window = "last {} days".format(args.days) if args.days else "all time"
    print(render.heading("Rate limits hit ({})".format(window), style))

    if not reports:
        print(style.green("  no rate limits recorded in this window"))
    else:
        print(
            style.dim(
                "  Usage in the {} hours before each refusal.\n".format(
                    analyse.WINDOW_HOURS
                )
            )
        )
        rows = []
        for report in reports:
            rows.append(
                [
                    report.event.ts.astimezone().strftime("%Y-%m-%d %H:%M"),
                    human_tokens(report.tokens_before),
                    money(report.cost_before),
                    str(report.sessions_before),
                    os.path.basename(report.event.project or "") or "-",
                ]
            )
        print(
            render.table(
                ["WHEN", "TOKENS BEFORE", "WORTH", "SESSIONS", "PROJECT"],
                rows,
                style,
                align="lrrrl",
            )
        )
        print()
        print(
            "  {} rate limit(s). Median burn before a refusal: {}".format(
                style.bold(str(len(reports))),
                style.bold(
                    human_tokens(
                        sorted(r.tokens_before for r in reports)[len(reports) // 2]
                    )
                ),
            )
        )
        print(
            style.dim(
                "  Your plan ceiling is not recorded anywhere on disk, so this is "
                "your own burn next to the moments you were refused -- not a "
                "percentage of a limit."
            )
        )

    if other:
        kinds = {}
        for event in other:
            kinds[event.kind] = kinds.get(event.kind, 0) + 1
        print()
        print(
            style.dim(
                "  Other recorded failures: "
                + ", ".join("{} x {}".format(n, k) for k, n in sorted(kinds.items()))
            )
        )
    return EXIT_OK


def cmd_burn(args) -> int:
    style = Style()
    result = _scan(args)
    records = usage.within_days(result.records, args.days)
    prices = pricing.load_prices()
    windows = analyse.burn_windows(records, result.events, args.hours, prices)

    if args.json:
        print(
            json.dumps(
                {
                    "window_hours": args.hours,
                    "blocks": [
                        {
                            "start": w.start.isoformat(),
                            "end": w.end.isoformat(),
                            "tokens": w.tokens,
                            "api_equivalent_usd": round(w.cost, 4),
                            "sessions": w.session_count,
                            "rate_limits": w.limit_events,
                        }
                        for w in windows
                    ],
                },
                indent=2,
            )
        )
        return EXIT_OK

    print(
        render.heading(
            "Burn per {}-hour block ({})".format(
                args.hours, _window_label(args.days)
            ),
            style,
        )
    )
    if not windows:
        print(style.dim("  no usage in this window"))
        return EXIT_OK

    peak = max(w.tokens for w in windows)
    shown = windows[-args.limit :] if args.limit else windows
    rows = []
    for window in shown:
        bar_width = int(round((window.tokens / peak) * 24)) if peak else 0
        bar = "#" * bar_width
        if window.limit_events:
            bar = style.red(bar or "#")
        elif window.tokens == peak:
            bar = style.yellow(bar)
        rows.append(
            [
                window.start.strftime("%a %d %b %H:%M"),
                human_tokens(window.tokens),
                money(window.cost),
                str(window.session_count),
                style.red(str(window.limit_events)) if window.limit_events else "-",
                bar,
            ]
        )
    print(
        render.table(
            ["BLOCK START", "TOKENS", "WORTH", "SESS", "429", ""],
            rows,
            style,
            align="lrrrrl",
        )
    )
    print()
    print(
        style.dim(
            "  Claude Code scopes usage limits to rolling {}-hour blocks, so this is "
            "the shape that matters when you run out.".format(analyse.WINDOW_HOURS)
        )
    )
    if any(w.limit_events for w in windows):
        print(
            style.dim(
                "  Blocks marked in red contain a recorded rate limit."
            )
        )
    return EXIT_OK


def cmd_cache(args) -> int:
    style = Style()
    result = _scan(args)
    records = usage.within_days(result.records, args.days)
    prices = pricing.load_prices()
    stats = analyse.cache_stats(records, args.by, prices)

    if args.json:
        print(
            json.dumps(
                [
                    {
                        "key": s.key,
                        "cache_read": s.cache_read,
                        "cache_write": s.cache_write,
                        "fresh_input": s.fresh_input,
                        "hit_rate": round(s.hit_rate, 4) if s.hit_rate else None,
                        "api_equivalent_usd": round(s.cost, 4),
                        "usd_without_cache": round(s.cost_without_cache, 4),
                        "usd_saved_by_cache": round(s.saved, 4),
                    }
                    for s in stats
                ],
                indent=2,
            )
        )
        return EXIT_OK

    print(render.heading("Cache efficiency ({})".format(_window_label(args.days)), style))
    if not stats:
        print(style.dim("  no priced usage in this window"))
        return EXIT_OK

    rows = []
    for s in stats:
        hit = s.hit_rate
        if hit is None:
            hit_text = "-"
        else:
            colour = style.green if hit >= 0.8 else (style.yellow if hit >= 0.5 else style.red)
            hit_text = colour("{:.0%}".format(hit))
        rows.append(
            [
                s.key,
                hit_text,
                human_tokens(s.cache_read),
                human_tokens(s.cache_write),
                human_tokens(s.fresh_input),
                # Negative means cache writes were never read back -- you paid a
                # 25% premium to build a cache nothing used.
                style.green(money(s.saved))
                if s.saved >= 0
                else style.red(money(s.saved)),
            ]
        )
    print(
        render.table(
            ["KEY", "HIT RATE", "FROM CACHE", "CACHE WRITES", "FRESH IN", "SAVED"],
            rows,
            style,
            align="lrrrrr",
        )
    )
    total_saved = sum(s.saved for s in stats)
    print()
    print(
        "  Caching saved {} against paying full input rate for the same tokens.".format(
            style.bold(money(total_saved))
        )
    )
    print(
        style.dim(
            "  A low hit rate means the prompt prefix keeps changing, so every turn "
            "re-pays full price for context it already sent."
        )
    )
    wasted = [s for s in stats if s.saved < 0]
    if wasted:
        print(
            style.yellow(
                "  Negative saving on {}: cache writes cost 25% more than plain "
                "input and were never read back.".format(
                    ", ".join(s.key for s in wasted)
                )
            )
        )
    return EXIT_OK


def cmd_report(args) -> int:
    style = Style()
    result = adapters.scan()
    html = report.build(result, days=args.days, prices=pricing.load_prices())

    out = os.path.abspath(os.path.expanduser(args.output))
    parent = os.path.dirname(out)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("<!doctype html>\n<meta charset=utf-8>\n")
        fh.write('<meta name="viewport" content="width=device-width,initial-scale=1">\n')
        fh.write(html)

    print(render.heading("Report written", style))
    print("  {}".format(style.bold(out)))
    print(style.dim("  A single self-contained file. No server, no network."))

    if args.open:
        import subprocess

        opener = "open" if sys.platform == "darwin" else "xdg-open"
        try:
            subprocess.run([opener, out], check=False, timeout=15)
        except (OSError, subprocess.SubprocessError):
            print(style.yellow("  could not open a browser automatically"))
    else:
        print(style.dim("  Open it with:  open {}".format(out)))
    return EXIT_OK


def cmd_keyguard(args) -> int:
    style = Style()
    items = keyguard.run(args.path)
    if args.json:
        print(json.dumps([vars(f) for f in items], indent=2))
        return EXIT_FINDINGS if items else EXIT_OK
    print(render.heading("Stray API keys", style))
    print(render.findings(items, style, indent="  "))
    if not items:
        print(
            style.dim(
                "  No provider API keys in the environment or shell startup files, "
                "so subscription billing is not being bypassed."
            )
        )
    return EXIT_FINDINGS if items else EXIT_OK


def cmd_lint(args) -> int:
    style = Style()
    ignore = [n for n in (args.ignore or "").split(",") if n.strip()]
    try:
        items = lint.run(args.path, only_changed=args.changed, ignore=ignore)
    except lint.LintScopeError as exc:
        print(style.red(str(exc)), file=sys.stderr)
        return EXIT_ERROR
    if args.json:
        print(json.dumps([vars(f) for f in items], indent=2))
    else:
        scope = "changed files" if args.changed else "all files"
        print(render.heading("Dependency check ({})".format(scope), style))
        print(render.findings(items, style, indent="  "))
    return EXIT_FINDINGS if any(f.severity == "high" for f in items) else EXIT_OK


def cmd_memsync(args) -> int:
    style = Style()
    project = os.path.abspath(args.path)

    if args.apply or args.source:
        if not args.source:
            print(
                style.red("--apply requires --from <file> to name the source of truth"),
                file=sys.stderr,
            )
            return EXIT_ERROR
        try:
            sync_plan = memsync.plan(project, args.source, include_missing=args.create)
        except FileNotFoundError as exc:
            print(style.red(str(exc)), file=sys.stderr)
            return EXIT_ERROR

        print(render.heading("Sync plan", style))
        print("  source: {}".format(style.bold(sync_plan.source.relpath)))
        if not sync_plan.writes:
            print(style.green("  everything already matches the source"))
            return EXIT_OK
        for target in sync_plan.writes:
            action = "create" if not target.exists else "overwrite"
            print("    {} {}".format(style.yellow(action), target.relpath))
        if not args.apply:
            print()
            print(style.dim("  dry run. Re-run with --apply to write these files."))
            return EXIT_OK
        written = memsync.apply(sync_plan)
        print()
        print(style.green("  wrote: {}".format(", ".join(written))))
        print(style.dim("  previous contents saved alongside as <file>.bak"))
        return EXIT_OK

    files = memsync.survey(project)
    print(render.heading("Instruction files", style))
    rows = []
    for f in files:
        if f.exists:
            rows.append([f.relpath, f.tool, "{} bytes".format(f.size), f.digest])
        else:
            rows.append([f.relpath, f.tool, style.dim("absent"), ""])
    print(render.table(["FILE", "TOOL", "SIZE", "DIGEST"], rows, style, align="llrl"))
    items = memsync.check(project)
    print()
    print(render.findings(items, style, indent="  "))
    return EXIT_FINDINGS if items else EXIT_OK


def cmd_context(args) -> int:
    style = Style()
    items = contextlint.run(args.path)
    if args.json:
        print(json.dumps([vars(f) for f in items], indent=2))
    else:
        print(render.heading("Multi-IDE context check", style))
        print(render.findings(items, style, indent="  "))
    return EXIT_FINDINGS if any(f.severity == "high" for f in items) else EXIT_OK


def cmd_doctor(args) -> int:
    style = Style()
    project = os.path.abspath(args.path)
    all_findings: List = []

    print(render.heading("agentmeter doctor", style))
    print(style.dim("  project: {}".format(project)))

    statuses = adapters.detect_all()
    installed = [s for s in statuses if s.installed]
    print()
    print(
        "  Tools: {}".format(
            ", ".join(
                "{}{}".format(s.tool, "" if s.parses_usage else "*") for s in installed
            )
            or "none detected"
        )
    )
    if any(not s.parses_usage for s in installed):
        print(style.dim("  * detected but usage is not fully tracked -- see `agentmeter tools`"))

    result = adapters.scan()
    records = usage.within_days(result.records, 30)
    prices = pricing.load_prices()
    grand = usage.totals(records, prices)
    print()
    print(
        "  Last 30 days: {} sessions, {} tokens, {} at API rates".format(
            grand.session_count,
            human_tokens(grand.total_tokens),
            style.bold(money(grand.cost)),
        )
    )

    events = usage.within_days(result.events, 30)
    reports = analyse.limit_reports(records, events, prices=prices)
    if reports:
        median = sorted(r.tokens_before for r in reports)[len(reports) // 2]
        print(
            "  Rate limited {} time(s); typically after {} tokens in {} hours. "
            "See `agentmeter limits`.".format(
                style.red(str(len(reports))),
                style.bold(human_tokens(median)),
                analyse.WINDOW_HOURS,
            )
        )

    stats = analyse.cache_stats(records, prices=prices)
    if stats:
        saved = sum(s.cost_without_cache - s.cost for s in stats)
        worst = min(
            (s for s in stats if s.hit_rate is not None),
            key=lambda s: s.hit_rate,
            default=None,
        )
        print(
            "  Caching saved {}{}".format(
                style.bold(money(saved)),
                (
                    "; lowest hit rate is {} on {}".format(
                        "{:.0%}".format(worst.hit_rate), worst.key
                    )
                    if worst is not None and worst.hit_rate < 0.8
                    else ""
                ),
            )
        )

    print(render.heading("Stray API keys", style))
    key_findings = keyguard.run(project)
    all_findings.extend(key_findings)
    print(render.findings(key_findings, style, indent="  "))

    print(render.heading("Instruction file drift", style))
    mem_findings = memsync.check(project)
    all_findings.extend(mem_findings)
    print(render.findings(mem_findings, style, indent="  "))

    print(render.heading("Multi-IDE context check", style))
    ctx_findings = contextlint.run(project)
    all_findings.extend(ctx_findings)
    print(render.findings(ctx_findings, style, indent="  "))

    print(render.heading("Dependency check", style))
    try:
        lint_findings = lint.run(project, only_changed=args.changed)
    except lint.LintScopeError as exc:
        print(style.yellow("  skipped: {}".format(exc)))
        lint_findings = []
    all_findings.extend(lint_findings)
    print(render.findings(lint_findings[:20], style, indent="  "))
    if len(lint_findings) > 20:
        print(
            style.dim(
                "  ... and {} more; run `agentmeter lint` for the full list".format(
                    len(lint_findings) - 20
                )
            )
        )

    highs = [f for f in all_findings if f.severity == "high"]
    print()
    if highs:
        print(style.red("  {} high-severity finding(s)".format(len(highs))))
    else:
        print(style.green("  no high-severity findings"))
    return EXIT_FINDINGS if highs else EXIT_OK


# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentmeter",
        description=(
            "See what your AI coding tools actually cost, why you hit limits, "
            "and what they got wrong. Reads local log files only -- nothing is "
            "uploaded anywhere."
        ),
        epilog=(
            "getting started:\n"
            "  agentmeter tools              what it can read on this machine\n"
            "  agentmeter doctor             everything at once (start here)\n"
            "  agentmeter report --open      a visual report in your browser\n"
            "\n"
            "money:\n"
            "  agentmeter usage --by project     where the tokens went\n"
            "  agentmeter cache                  what caching saved or wasted\n"
            "  agentmeter value                  your usage vs plan prices\n"
            "\n"
            "limits:\n"
            "  agentmeter limits             when you were rate limited\n"
            "  agentmeter burn               usage per 5-hour block\n"
            "\n"
            "checks:\n"
            "  agentmeter keyguard           API keys that bypass your plan\n"
            "  agentmeter lint --changed     imports that do not resolve\n"
            "  agentmeter memsync            drifted CLAUDE.md / AGENTS.md\n"
            "  agentmeter context            audit Copilot/Claude/Cursor/Codex/Windsurf configs\n"
            "\n"
            "exit codes: 0 clean, 1 high-severity finding, 2 usage error.\n"
            "every command accepts --json.\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("tools", help="show which AI coding tools were found")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_tools)

    p = sub.add_parser("usage", help="token usage and API-equivalent cost")
    p.add_argument("--days", type=int, default=30, help="window in days (0 = all time)")
    p.add_argument(
        "--by",
        default="tool",
        choices=["tool", "model", "project", "session", "hour", "day", "month"],
        help="grouping dimension",
    )
    p.add_argument("--tool", help="restrict to a comma-separated list of tools")
    p.add_argument("--top", type=int, help="show only the N costliest rows")
    p.add_argument("--json", action="store_true")
    p.add_argument("--csv", action="store_true", help="emit CSV for a spreadsheet")
    p.set_defaults(func=cmd_usage)

    p = sub.add_parser("limits", help="when you hit rate limits, and the burn before")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--tool")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_limits)

    p = sub.add_parser("burn", help="usage per rolling block, the shape of a limit")
    p.add_argument("--days", type=int, default=7)
    p.add_argument(
        "--hours", type=int, default=analyse.WINDOW_HOURS, help="block size in hours"
    )
    p.add_argument("--limit", type=int, default=24, help="show the last N blocks")
    p.add_argument("--tool")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_burn)

    p = sub.add_parser("cache", help="cache hit rate and what caching saved")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--by", default="tool", choices=["tool", "model"])
    p.add_argument("--tool")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_cache)

    p = sub.add_parser("report", help="write a visual HTML report you can open")
    p.add_argument("--days", type=int, default=30)
    p.add_argument(
        "-o",
        "--output",
        default="~/agentmeter-report.html",
        help="where to write the file (default: ~/agentmeter-report.html)",
    )
    p.add_argument(
        "--open", action="store_true", help="open it in your browser afterwards"
    )
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("value", help="compare API-equivalent spend against plan prices")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--tool")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_value)

    p = sub.add_parser("keyguard", help="find API keys that bypass your subscription")
    p.add_argument(
        "path", nargs="?", default=".", help="project to scan for .env files"
    )
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_keyguard)

    p = sub.add_parser("lint", help="find imports of packages that do not exist")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument(
        "--changed", action="store_true", help="only files changed vs git HEAD"
    )
    p.add_argument(
        "--ignore",
        help="comma-separated modules provided by a host runtime (also settable "
        "as lint_ignore under [tool.agentmeter] in pyproject.toml)",
    )
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_lint)

    p = sub.add_parser("memsync", help="check or sync per-tool instruction files")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--from", dest="source", help="file to treat as the source of truth")
    p.add_argument("--apply", action="store_true", help="write the changes")
    p.add_argument(
        "--create", action="store_true", help="also create instruction files that are absent"
    )
    p.set_defaults(func=cmd_memsync)

    p = sub.add_parser(
        "context",
        help="audit multi-IDE agent configs (Copilot, Claude, Cursor, Codex, Windsurf)",
    )
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_context)

    p = sub.add_parser("doctor", help="run every check at once")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--changed", action="store_true")
    p.set_defaults(func=cmd_doctor)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return EXIT_OK
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
