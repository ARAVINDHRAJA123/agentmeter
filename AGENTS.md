# AGENTS.md — agentmeter

Local, zero-dependency CLI that reads AI coding-tool logs (Claude Code, Codex, Cursor, Antigravity) to report spend, rate limits and mistakes, and lints a repo's multi-IDE agent configuration.

## Non-Negotiable Rules
1. **Local only.** Read log files on disk; never send data over the network.
2. **Zero runtime dependencies.** Standard library only; `pytest` is a test dependency.
3. **Read-only.** Write nothing except agentmeter's own config and the reports the user asks for.

## Entry Points
- **CLI:** `src/agentmeter/cli.py` (`agentmeter --help`).
- **Log adapters:** `src/agentmeter/adapters/`.
- **Agent-config lint:** `src/agentmeter/contextlint.py` (`agentmeter context`).
- **Tests:** `python -m pytest tests/ -q`.
- **Skill Playbook:** `.github/skills/agentmeter/SKILL.md`, mirrored to `.claude/skills/` (Claude Code) and `.agents/skills/` (Codex). Keep the three copies identical.
