"""Tests for agentmeter multi-IDE context, rules, skills, and hooks linter."""

from __future__ import annotations

from pathlib import Path

from agentmeter import cli, contextlint


def test_contextlint_clean_repo_has_no_findings(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "check.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text(
        "# AGENTS\nRun `scripts/check.py` before pushing.\n",
        encoding="utf-8",
    )
    skill = tmp_path / ".github" / "skills" / "review"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: review\ndescription: Review changes.\n---\n# Review\n",
        encoding="utf-8",
    )
    assert contextlint.run(str(tmp_path)) == []


def test_contextlint_flags_silent_skip_traps_and_limits(tmp_path: Path) -> None:
    # 1. Plain .md in .cursor/rules/
    cr = tmp_path / ".cursor" / "rules"
    cr.mkdir(parents=True)
    (cr / "ignored.md").write_text("# Ignored by Cursor\n", encoding="utf-8")

    # 2. Windsurf rule > 12,000 chars
    wr = tmp_path / ".windsurf" / "rules"
    wr.mkdir(parents=True)
    (wr / "huge.md").write_text("x" * 12500, encoding="utf-8")

    # 3. Claude subagent with invalid name
    ca = tmp_path / ".claude" / "agents"
    ca.mkdir(parents=True)
    (ca / "bad.md").write_text("---\nname: bad:name\ndescription: Bad\n---\nBody\n", encoding="utf-8")

    # 4. Copilot agent with unsupported tags
    ga = tmp_path / ".github" / "agents"
    ga.mkdir(parents=True)
    (ga / "Old.agent.md").write_text(
        "---\nname: Old\ndescription: Legacy\ntags: [legacy]\n---\nBody\n",
        encoding="utf-8",
    )

    # 5. Dead local reference in AGENTS.md + broken hook JSON
    (tmp_path / "AGENTS.md").write_text(
        "# AGENTS\nRead `docs/nonexistent_guide.md` first.\n",
        encoding="utf-8",
    )
    (tmp_path / ".cursor" / "hooks.json").write_text("{broken json", encoding="utf-8")

    findings = contextlint.run(str(tmp_path))
    titles = "\n".join(f.title for f in findings)
    assert "plain .md file ignored by Cursor rules" in titles
    assert "Windsurf rule exceeds 12,000-char limit" in titles
    assert "Claude subagent skipped" in titles
    assert "unsupported `tags` key" in titles
    assert "dead file reference" in titles
    assert "invalid JSON in hook config" in titles


def test_contextlint_cli_exit_codes_and_json(tmp_path: Path, capsys) -> None:
    (tmp_path / "AGENTS.md").write_text("# Clean\n", encoding="utf-8")
    assert cli.main(["context", str(tmp_path), "--json"]) == 0
    assert capsys.readouterr().out.strip() == "[]"

    cr = tmp_path / ".cursor" / "rules"
    cr.mkdir(parents=True)
    (cr / "bad.md").write_text("# Bad\n", encoding="utf-8")
    assert cli.main(["context", str(tmp_path), "--json"]) == 1
    out = capsys.readouterr().out
    assert "ignored.md" not in out and "bad.md" in out
