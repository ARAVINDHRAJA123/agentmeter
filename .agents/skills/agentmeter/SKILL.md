---
name: agentmeter
description: Use agentmeter to check AI coding-tool spend, rate limits and repo agent-config problems (AGENTS.md size, skills, rules, hooks) from local logs.
---
# agentmeter Skill

Use this playbook when someone asks what their AI coding tools cost, why they hit a limit, or whether this repo's agent configuration is healthy.

## Workflow
1. **See what can be read:** `agentmeter --help`, then `agentmeter doctor` for detected tools and a combined health check.
2. **Audit agent config:** `agentmeter context [path] --json`. Exit code `1` means at least one high-severity finding. Fix high findings first; low findings (for example a skill only Copilot can see) are advisory.
3. **Spend and usage:** run the usage/report commands listed in `agentmeter --help`; `agentmeter report --open` writes a self-contained HTML report.
4. **Stay local:** agentmeter only reads log files on disk and sends nothing anywhere. Don't add network calls or new dependencies.
5. **Test changes:** `python -m pytest tests/ -q`.
