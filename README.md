# agentmeter

One view of what your AI coding tools actually cost, and a few checks for what
they get wrong. Runs entirely on your machine, reads only local log files, sends
nothing anywhere. Zero dependencies.

```bash
pip install -e .
agentmeter doctor
```

## What it does

| Command | Answers |
|---|---|
| `agentmeter tools` | Which AI coding tools are on this machine, and how completely each can be measured |
| `agentmeter usage` | Where the tokens went — by tool, model, project, day or month |
| `agentmeter value` | What your usage was worth at API rates, next to what you pay for a plan |
| `agentmeter keyguard` | API keys that silently divert billing away from a subscription you already pay for |
| `agentmeter lint` | Imports of packages that do not exist or were never declared |
| `agentmeter memsync` | `CLAUDE.md` / `AGENTS.md` / `GEMINI.md` copies that have drifted apart |
| `agentmeter doctor` | All of the above in one pass |

Exit code is `1` when a high-severity finding exists, so `lint` and `doctor`
work as CI gates.

## Tool support, honestly

| Tool | Source | Token counts |
|---|---|---|
| Claude Code | `~/.claude/projects/**/*.jsonl` | Full, per message |
| Codex | `~/.codex/sessions/**/rollout-*.jsonl` | Full, per session |
| Antigravity | `~/.gemini/antigravity/conversations/*.db` | **No** — sessions and model names only |
| Cursor | detection only | **Not implemented** |

Antigravity stores usage inside protobuf blobs that cannot be decoded without
the schema, so its sessions are counted but never priced. Cursor was not
installed on the machine this was developed against, so rather than ship a
parser written from guesswork it reports only whether Cursor is present. Both
gaps are visible in `agentmeter tools` rather than hidden behind a plausible
number.

## Two accounting traps

Both were found by checking against a real 412 MB corpus, and both produce
believable wrong answers rather than obvious ones.

**Claude Code duplicates records.** Sidechains, resumed sessions and compaction
replay earlier turns into the transcript. In the corpus, 34,310 usage records
held only 15,789 unique `(message.id, requestId)` pairs — summing them
over-reports by 117%. agentmeter dedupes on that pair.

**Codex token counts are cumulative.** Each `token_count` event restates the
session total: one real rollout ran 23,223 → 48,188 → … → 1,182,826 across 25
events. Adding them inflates that session about twelvefold. agentmeter takes the
final reading per session.

Both are pinned by tests in `tests/test_adapters.py`.

## What the numbers mean

`API-equivalent` is what your tokens would have cost at pay-as-you-go rates. On
a subscription you were **not** billed this — it is the value you drew from the
plan, which is why `value` shows every tier's ratio rather than recommending
one. Plan tiers are rate-limited, not token-metered, so token counts cannot tell
you which tier you need.

A model with no price on file is reported as unpriced and excluded from totals,
never silently counted as free. Prices carry the date they were verified and are
overridable:

```json
// ~/.config/agentmeter/pricing.json
{
  "models":        { "gpt-6-astra": { "input": 5.0, "output": 25.0 } },
  "subscriptions": { "claude-code": [["Max 20x", 200.0]] }
}
```

Long-context surcharges (OpenAI bills 2× input over 272K tokens) are not
modelled, so such requests are under-reported.

## keyguard

Finds provider API keys in your environment and shell startup files, and
cross-checks them against each tool's own auth state — a leftover
`ANTHROPIC_API_KEY` bills every session at API rates while the subscription sits
idle, and nothing tells you until the invoice.

Key values are never printed, stored, or transmitted. Findings show a
fingerprint (`sk-ant...4f2a`) — enough to identify which key, not enough to use
it.

## lint

Checks every import against what is actually resolvable: the standard library,
the project's **own virtualenv**, its declared dependencies, and its own
modules — including modules under `backend/`, `cli/` and similar, which tests
import by bare name.

It verifies resolvability, not existence. An unresolved import is either a
hallucinated package or an undeclared dependency; both are worth fixing, and the
finding does not pretend to know which. Imports guarded by `try/except
ImportError` are reported at low severity, and imports supplied by a host
runtime can be silenced:

```toml
[tool.agentmeter]
lint_ignore = ["airflow", "pendulum"]   # provided by the scheduler image
```

Across six real repositories this reports zero findings once runtime-provided
modules are declared.

## memsync

Reports instruction files that look like **copies that diverged** — at least 60%
identical but no longer the same. Files that merely differ are left alone:
keeping a short `CLAUDE.md` and a long `GEMINI.md` is a legitimate setup, not a
defect.

`--apply` requires an explicit `--from`, writes a `.bak` beside anything it
overwrites, and prints the plan first. Without `--apply` it is a dry run.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install pytest
PYTHONPATH=src .venv/bin/python -m pytest tests/ -q
```

## Limitations

- Antigravity token counts and Cursor usage are not available (see above).
- OpenAI long-context surcharges are not modelled.
- Prices are a bundled snapshot; verify them against vendor pages before
  treating any figure as authoritative.
- `value` compares worth, not entitlement — it cannot tell you which plan tier
  your rate limits require.
- Subscription usage is not billed per token. Every dollar figure here is a
  comparison, never an invoice.
