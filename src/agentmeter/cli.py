"""agentmeter command line."""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
from typing import List

from . import __version__, adapters, keyguard, lint, memsync, pricing, render, usage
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

    window = "last {} days".format(args.days) if args.days else "all time"
    print(render.heading("Usage by {} ({})".format(args.by, window), style))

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


def cmd_keyguard(args) -> int:
    style = Style()
    items = keyguard.run()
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
    grand = usage.totals(records)
    print()
    print(
        "  Last 30 days: {} sessions, {} tokens, {} at API rates".format(
            grand.session_count,
            human_tokens(grand.total_tokens),
            style.bold(money(grand.cost)),
        )
    )

    print(render.heading("Stray API keys", style))
    key_findings = keyguard.run()
    all_findings.extend(key_findings)
    print(render.findings(key_findings, style, indent="  "))

    print(render.heading("Instruction file drift", style))
    mem_findings = memsync.check(project)
    all_findings.extend(mem_findings)
    print(render.findings(mem_findings, style, indent="  "))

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
        description="See what your AI coding tools actually cost and catch what they get wrong.",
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
        choices=["tool", "model", "project", "day", "month"],
        help="grouping dimension",
    )
    p.add_argument("--tool", help="restrict to a comma-separated list of tools")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_usage)

    p = sub.add_parser("value", help="compare API-equivalent spend against plan prices")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--tool")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_value)

    p = sub.add_parser("keyguard", help="find API keys that bypass your subscription")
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
