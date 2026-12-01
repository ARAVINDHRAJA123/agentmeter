"""Tests for keyguard, lint, memsync and rendering."""

import os

import pytest

from agentmeter import keyguard, lint, memsync, render


@pytest.fixture(autouse=True)
def _clean_keyguard_env(monkeypatch):
    """Ensure ambient developer API keys in the shell don't pollute unit tests."""
    for name in keyguard.WATCHED:
        monkeypatch.delenv(name, raising=False)


# ------------------------------------------------------------------ keyguard


def test_fingerprint_never_reveals_the_key():
    secret = "sk-ant-api03-SUPERSECRETVALUE-abcd"
    printed = keyguard.fingerprint(secret)
    assert "SUPERSECRET" not in printed
    assert printed == "sk-ant...abcd"


def test_short_values_are_not_partially_revealed():
    assert "abc" not in keyguard.fingerprint("abcdefgh")


def test_environment_key_is_reported(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-realkeyvalue-9999")
    findings = keyguard.check_environment()
    assert any(f.severity == "high" for f in findings)
    assert not any("realkeyvalue" in f.detail for f in findings)


def test_placeholder_values_are_ignored(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "your_api_key")
    assert keyguard.check_environment() == []


def test_indirection_is_ignored(monkeypatch):
    """`export KEY=$(op read ...)` in a profile leaves a literal $ at scan time."""
    monkeypatch.setenv("OPENAI_API_KEY", "$SOME_OTHER_VAR")
    assert keyguard.check_environment() == []


def test_unrelated_env_vars_are_ignored(monkeypatch):
    monkeypatch.setenv("MY_APP_TOKEN", "sk-something-long-enough")
    assert keyguard.check_environment() == []


def test_shell_file_export_is_found(tmp_path):
    rc = tmp_path / ".zshrc"
    rc.write_text(
        "# comment\n"
        "export PATH=/usr/bin\n"
        'export ANTHROPIC_API_KEY="sk-ant-api03-longenoughvalue"\n'
    )
    findings = keyguard.check_shell_files([str(rc)])
    assert len(findings) == 1
    assert findings[0].location.endswith(":3")
    assert "longenoughvalue" not in findings[0].detail


def test_commented_export_is_ignored(tmp_path):
    rc = tmp_path / ".zshrc"
    rc.write_text('# export ANTHROPIC_API_KEY="sk-ant-api03-longenoughvalue"\n')
    assert keyguard.check_shell_files([str(rc)]) == []


def test_missing_shell_file_is_not_an_error():
    assert keyguard.check_shell_files(["/nonexistent/path/.zshrc"]) == []


# ---------------------------------------------------------------------- lint


def _project(tmp_path, files):
    for relpath, content in files.items():
        path = tmp_path / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return str(tmp_path)


def test_stdlib_imports_are_clean(tmp_path):
    project = _project(tmp_path, {"a.py": "import os\nimport json\nfrom typing import List\n"})
    assert lint.run(project) == []


def test_invented_package_is_flagged(tmp_path):
    project = _project(tmp_path, {"a.py": "import definitely_not_a_real_package_xyz\n"})
    findings = lint.run(project)
    assert len(findings) == 1
    assert findings[0].severity == "high"
    assert "definitely_not_a_real_package_xyz" in findings[0].title


def test_declared_dependency_is_accepted(tmp_path):
    project = _project(
        tmp_path,
        {
            "a.py": "import some_unusual_lib\n",
            "requirements.txt": "some-unusual-lib==1.0\n",
        },
    )
    assert lint.run(project) == []


def test_local_module_is_accepted(tmp_path):
    project = _project(
        tmp_path, {"a.py": "import helpers\n", "helpers.py": "VALUE = 1\n"}
    )
    assert lint.run(project) == []


def test_local_package_is_accepted(tmp_path):
    project = _project(
        tmp_path,
        {"a.py": "import mypkg\n", "mypkg/__init__.py": "", "mypkg/core.py": ""},
    )
    assert lint.run(project) == []


def test_src_layout_module_is_accepted(tmp_path):
    project = _project(
        tmp_path,
        {"a.py": "import mylib\n", "src/mylib/__init__.py": ""},
    )
    assert lint.run(project) == []


def test_module_in_a_subdirectory_is_accepted(tmp_path):
    """Tests import backend/ modules by bare name; pytest puts them on sys.path.

    Regression: a root-only scan reported 16 false positives on a working repo.
    """
    project = _project(
        tmp_path,
        {
            "backend/lint_engine.py": "RULES = []\n",
            "backend/main.py": "app = None\n",
            "tests/test_it.py": "import lint_engine\nimport main\n",
        },
    )
    assert lint.run(project) == []


def test_namespace_package_directory_is_accepted(tmp_path):
    """`backend/` with no __init__.py is still importable (PEP 420)."""
    project = _project(
        tmp_path,
        {"backend/thing.py": "X = 1\n", "tests/test_it.py": "from backend import thing\n"},
    )
    assert lint.run(project) == []


def test_packages_in_the_project_venv_are_accepted(tmp_path):
    """Linting must use the project's venv, not the interpreter running us.

    Regression: every dependency installed in a project venv was reported
    missing, which is the fastest way to get a linter switched off.
    """
    project = _project(tmp_path, {"a.py": "import some_installed_pkg\n"})
    site = tmp_path / "venv" / "lib" / "python3.11" / "site-packages"
    (site / "some_installed_pkg").mkdir(parents=True)
    (site / "some_installed_pkg" / "__init__.py").write_text("")
    assert lint.run(project) == []


def test_google_namespace_dist_maps_to_its_import_name(tmp_path):
    """google-cloud-firestore installs `google`, not `google_cloud_firestore`."""
    project = _project(
        tmp_path,
        {
            "a.py": "from google.cloud import firestore\n",
            "requirements.txt": "google-cloud-firestore>=2.19\n",
        },
    )
    assert lint.run(project) == []


def test_known_dist_import_aliases_resolve(tmp_path):
    project = _project(
        tmp_path,
        {
            "a.py": "import yaml\nimport bs4\nfrom PIL import Image\n",
            "requirements.txt": "PyYAML\nbeautifulsoup4\nPillow\n",
        },
    )
    assert lint.run(project) == []


def test_runtime_provided_modules_can_be_ignored(tmp_path):
    project = _project(tmp_path, {"dag.py": "import airflow\nimport pendulum\n"})
    assert len(lint.run(project)) == 2
    assert lint.run(project, ignore=["airflow", "pendulum"]) == []


def test_ignore_list_is_read_from_pyproject(tmp_path):
    project = _project(
        tmp_path,
        {
            "dag.py": "import airflow\n",
            "pyproject.toml": '[tool.agentmeter]\nlint_ignore = ["airflow"]\n',
        },
    )
    assert lint.run(project) == []


def test_host_provided_js_modules_are_not_flagged(tmp_path):
    project = _project(
        tmp_path,
        {"package.json": "{}", "ext.ts": 'import * as vscode from "vscode";\n'},
    )
    assert lint.run(project) == []


def test_relative_imports_are_ignored(tmp_path):
    project = _project(tmp_path, {"pkg/__init__.py": "", "pkg/a.py": "from . import b\nfrom .c import d\n"})
    assert lint.run(project) == []


def test_optional_import_is_downgraded(tmp_path):
    source = "try:\n    import optional_thing_xyz\nexcept ImportError:\n    optional_thing_xyz = None\n"
    project = _project(tmp_path, {"a.py": source})
    findings = lint.run(project)
    assert len(findings) == 1
    assert findings[0].severity == "low"


def test_syntax_error_does_not_crash(tmp_path):
    project = _project(tmp_path, {"a.py": "def broken(:\n"})
    assert lint.run(project) == []


def test_undeclared_npm_package_is_flagged(tmp_path):
    project = _project(
        tmp_path,
        {
            "package.json": '{"dependencies": {"react": "^18.0.0"}}',
            "a.js": 'import x from "not-a-real-package";\n',
        },
    )
    findings = lint.run(project)
    assert len(findings) == 1
    assert "not-a-real-package" in findings[0].title


def test_node_builtins_and_declared_deps_are_clean(tmp_path):
    project = _project(
        tmp_path,
        {
            "package.json": '{"dependencies": {"react": "^18.0.0", "@scope/pkg": "1.0.0"}}',
            "a.js": (
                'import fs from "fs";\n'
                'import path from "node:path";\n'
                'import React from "react";\n'
                'import thing from "@scope/pkg/sub/deep";\n'
                'const local = require("./helper");\n'
            ),
        },
    )
    assert lint.run(project) == []


def test_subpath_import_resolves_to_root_package(tmp_path):
    project = _project(
        tmp_path,
        {
            "package.json": '{"dependencies": {"lodash": "^4.0.0"}}',
            "a.ts": 'import merge from "lodash/fp/merge";\n',
        },
    )
    assert lint.run(project) == []


def test_tsconfig_alias_is_not_flagged(tmp_path):
    project = _project(
        tmp_path,
        {
            "package.json": "{}",
            "tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}',
            "a.ts": 'import x from "@/components/Button";\n',
        },
    )
    assert lint.run(project) == []


def test_tsconfig_with_comments_is_parsed(tmp_path):
    project = _project(
        tmp_path,
        {
            "package.json": "{}",
            "tsconfig.json": '{\n // a comment\n "compilerOptions": {"paths": {"~/*": ["./src/*"]}}\n}',
            "a.ts": 'import x from "~/lib/thing";\n',
        },
    )
    assert lint.run(project) == []


def test_commented_out_js_imports_are_not_flagged(tmp_path):
    """Commented-out imports are everywhere; each one was a false positive."""
    project = _project(
        tmp_path,
        {
            "package.json": '{"dependencies": {}}',
            "a.js": (
                '// import x from "commented-out-pkg";\n'
                '/* import y from "block-commented-pkg"; */\n'
                "const s = 'require(\"string-literal-pkg\")';\n"
            ),
        },
    )
    assert lint.run(project) == []


def test_js_import_line_numbers_are_exact(tmp_path):
    """A finding that points at the wrong line sends the reader to wrong code."""
    project = _project(
        tmp_path,
        {
            "package.json": '{"dependencies": {}}',
            "a.js": (
                "const a = 1;\n"
                "const b = 2;\n"
                "const c = 3;\n"
                'import real from "actually-used-pkg";\n'
            ),
        },
    )
    findings = lint.run(project)
    assert len(findings) == 1
    assert findings[0].location == "a.js:4"


def test_first_line_import_line_number(tmp_path):
    project = _project(
        tmp_path,
        {"package.json": "{}", "a.js": 'import x from "missing-pkg";\n'},
    )
    assert lint.run(project)[0].location == "a.js:1"


def test_multiline_js_still_finds_real_imports(tmp_path):
    project = _project(
        tmp_path,
        {
            "package.json": "{}",
            "a.ts": (
                "// leading comment\n"
                'import {a} from "pkg-one";\n'
                'const m = require("pkg-two");\n'
                'const d = await import("pkg-three");\n'
            ),
        },
    )
    found = {(f.title.split(": ")[1], f.location) for f in lint.run(project)}
    assert found == {
        ("pkg-one", "a.ts:2"),
        ("pkg-two", "a.ts:3"),
        ("pkg-three", "a.ts:4"),
    }


def test_changed_scope_fails_loudly_outside_git(tmp_path):
    """Silently scanning everything would gate CI on untouched files."""
    project = _project(tmp_path, {"a.py": "import fake_pkg_zzz\n"})
    try:
        lint.run(project, only_changed=True)
    except lint.LintScopeError:
        return
    raise AssertionError("expected LintScopeError outside a git repository")


def test_vendor_directories_are_skipped(tmp_path):
    project = _project(
        tmp_path,
        {
            "package.json": "{}",
            "node_modules/dep/index.js": 'import y from "whatever-unlisted";\n',
        },
    )
    assert lint.run(project) == []


# ------------------------------------------------------------------- memsync


def test_identical_files_are_not_drift(tmp_path):
    body = "# Rules\n\nBe terse.\n"
    project = _project(tmp_path, {"CLAUDE.md": body, "AGENTS.md": body})
    assert memsync.check(project) == []


def test_diverged_copies_are_flagged(tmp_path):
    base = "# Project rules\n\n" + "\n".join("Rule {}.".format(i) for i in range(40))
    project = _project(
        tmp_path,
        {"CLAUDE.md": base, "AGENTS.md": base + "\nOne extra rule that drifted.\n"},
    )
    findings = memsync.check(project)
    assert len(findings) == 1
    assert findings[0].severity == "medium"


def test_genuinely_different_documents_are_not_flagged(tmp_path):
    """Different files for different tools is a valid setup, not a defect."""
    project = _project(
        tmp_path,
        {
            "CLAUDE.md": "# Claude\n\nUse tabs. Run pytest before committing.\n",
            "GEMINI.md": (
                "# Project state\n\n"
                + "\n".join("Historical note {}: something else entirely.".format(i) for i in range(80))
            ),
        },
    )
    assert memsync.check(project) == []


def test_single_file_is_never_drift(tmp_path):
    project = _project(tmp_path, {"CLAUDE.md": "# Rules\n"})
    assert memsync.check(project) == []


def test_sync_backs_up_before_overwriting(tmp_path):
    project = _project(
        tmp_path, {"CLAUDE.md": "# new content\n", "AGENTS.md": "# old content\n"}
    )
    plan = memsync.plan(project, "CLAUDE.md")
    written = memsync.apply(plan)

    assert written == ["AGENTS.md"]
    assert open(os.path.join(project, "AGENTS.md")).read() == "# new content\n"
    assert open(os.path.join(project, "AGENTS.md.bak")).read() == "# old content\n"


def test_sync_skips_absent_targets_by_default(tmp_path):
    project = _project(tmp_path, {"CLAUDE.md": "# content\n"})
    plan = memsync.plan(project, "CLAUDE.md")
    assert plan.writes == []
    assert not os.path.exists(os.path.join(project, "AGENTS.md"))


def test_sync_creates_absent_targets_when_asked(tmp_path):
    project = _project(tmp_path, {"CLAUDE.md": "# content\n"})
    plan = memsync.plan(project, "CLAUDE.md", include_missing=True)
    memsync.apply(plan)
    assert os.path.exists(os.path.join(project, "AGENTS.md"))


def test_missing_source_raises(tmp_path):
    project = _project(tmp_path, {"CLAUDE.md": "# content\n"})
    try:
        memsync.plan(project, "NOPE.md")
    except FileNotFoundError:
        return
    raise AssertionError("expected FileNotFoundError")


# -------------------------------------------------------------------- render


def test_table_width_ignores_colour_codes():
    style = render.Style(enabled=True)
    out = render.table(["A", "B"], [[style.red("xx"), "1"]], style, align="ll")
    # Header underline is sized from visible width, not escape-inflated length.
    assert len(out.splitlines()[1].replace("\033[2m", "").replace("\033[0m", "")) < 20


def test_human_tokens_scales():
    assert render.human_tokens(999) == "999"
    assert render.human_tokens(1500) == "1.5K"
    assert render.human_tokens(2_500_000) == "2.5M"
    assert render.human_tokens(3_000_000_000) == "3.00B"


def test_money_marks_sub_cent_amounts():
    assert render.money(0.001) == "<$0.01"
    assert render.money(0) == "$0.00"
    assert render.money(1234.5) == "$1,234.50"
