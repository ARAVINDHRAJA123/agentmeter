"""Hallucinated-dependency linter.

The most expensive class of agent mistake is the confident one: an import of a
package that does not exist, or that exists but was never added to the project's
manifest. It looks like working code, passes review, and fails at import time --
in CI if you are lucky, in production if you are not.

This checks every import in the target files against what is actually
resolvable: the standard library, the project's declared dependencies, and the
project's own modules. Anything left over is reported.

Deliberately conservative. Optional imports guarded by try/except ImportError
are downgraded, and dynamic imports are ignored entirely, because a linter that
cries wolf gets switched off.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from typing import Dict, Iterable, List, Optional, Set

from .model import Finding

PY_EXT = (".py",)
JS_EXT = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")

NODE_BUILTINS = {
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console",
    "constants", "crypto", "dgram", "diagnostics_channel", "dns", "domain",
    "events", "fs", "http", "http2", "https", "inspector", "module", "net",
    "os", "path", "perf_hooks", "process", "punycode", "querystring",
    "readline", "repl", "stream", "string_decoder", "sys", "timers", "tls",
    "trace_events", "tty", "url", "util", "v8", "vm", "wasi", "worker_threads",
    "zlib", "test",
}

# Provided by a host runtime rather than npm, so they are never in package.json.
JS_HOST_PROVIDED = {"vscode", "electron", "bun", "deno", "chrome", "figma"}

# The leading lookbehind is zero-width on purpose: consuming the preceding
# separator would put match.start() on the previous line and report every
# import one line too high.
_JS_IMPORT_RE = re.compile(
    r"""(?<![\w$.])(?:import|export)\s+(?:[\w*${},\s]+\s+from\s+)?['"](?P<mod>[^'"]+)['"]"""
    r"""|(?<![\w$.])require\(\s*['"](?P<req>[^'"]+)['"]\s*\)"""
    r"""|(?<![\w$.])import\(\s*['"](?P<dyn>[^'"]+)['"]\s*\)""",
    re.MULTILINE,
)


class LintScopeError(RuntimeError):
    """Raised when the requested scope could not be determined."""


# --------------------------------------------------------------------------
# project context


def _stdlib_names() -> Set[str]:
    names = set(getattr(sys, "stdlib_module_names", ()))
    if not names:  # Python < 3.10
        names = set(sys.builtin_module_names)
    return names


def _installed_python_modules() -> Set[str]:
    """Top-level import names provided by distributions in THIS interpreter.

    packages_distributions() maps import name -> distributions, so `yaml` from
    PyYAML and `cv2` from opencv-python resolve correctly.
    """
    names: Set[str] = set()
    try:
        from importlib import metadata

        mapping = getattr(metadata, "packages_distributions", None)
        if mapping is not None:
            names.update(mapping().keys())
    except Exception:
        pass
    return names


VENV_DIRS = (".venv", "venv", "env", ".env", "virtualenv")


def _venv_modules(project: str) -> Set[str]:
    """Import names available in the project's own virtualenv.

    Without this, a project is linted against whatever happens to be installed
    in the interpreter running agentmeter -- so every dependency the project
    installed in its venv gets reported as missing. That is the difference
    between a useful linter and one you switch off on day one.

    Entries at the top level of site-packages ARE import names, which also fixes
    the distribution-name-vs-import-name mismatch (google-cloud-firestore
    installs the `google` package).
    """
    names: Set[str] = set()
    for venv in VENV_DIRS:
        base = os.path.join(project, venv)
        if not os.path.isdir(base):
            continue
        roots = []
        lib = os.path.join(base, "lib")
        if os.path.isdir(lib):
            for entry in os.listdir(lib):
                candidate = os.path.join(lib, entry, "site-packages")
                if os.path.isdir(candidate):
                    roots.append(candidate)
        # Windows layout
        candidate = os.path.join(base, "Lib", "site-packages")
        if os.path.isdir(candidate):
            roots.append(candidate)

        for root in roots:
            try:
                entries = os.listdir(root)
            except OSError:
                continue
            for entry in entries:
                if entry.endswith(".py"):
                    names.add(entry[:-3])
                elif entry.endswith((".dist-info", ".egg-info", ".pth")):
                    continue
                elif entry.startswith("_") and entry.endswith("_"):
                    continue
                elif os.path.isdir(os.path.join(root, entry)):
                    names.add(entry)
    return names


def _declared_python_deps(project: str) -> Set[str]:
    """Distribution names from pyproject.toml / requirements*.txt / setup.py."""
    names: Set[str] = set()

    pyproject = os.path.join(project, "pyproject.toml")
    if os.path.isfile(pyproject):
        try:
            import tomllib
        except ImportError:
            tomllib = None
        if tomllib is not None:
            try:
                with open(pyproject, "rb") as fh:
                    data = tomllib.load(fh)
                deps = list((data.get("project") or {}).get("dependencies") or [])
                for group in ((data.get("project") or {}).get(
                    "optional-dependencies"
                ) or {}).values():
                    deps.extend(group)
                poetry = (
                    (data.get("tool") or {}).get("poetry") or {}
                ).get("dependencies") or {}
                deps.extend(poetry.keys())
                for dep in deps:
                    names.add(_normalise_dist(dep))
            except Exception:
                pass

    for name in os.listdir(project) if os.path.isdir(project) else []:
        if name.startswith("requirements") and name.endswith(".txt"):
            try:
                with open(os.path.join(project, name), encoding="utf-8") as fh:
                    for line in fh:
                        line = line.split("#", 1)[0].strip()
                        if line and not line.startswith("-"):
                            names.add(_normalise_dist(line))
            except OSError:
                pass
    return {n for n in names if n}


def _normalise_dist(spec: str) -> str:
    spec = spec.strip().strip("\"'")
    spec = re.split(r"[<>=!~\[; ]", spec, maxsplit=1)[0]
    return spec.strip().lower().replace("-", "_")


def _local_python_modules(project: str) -> Set[str]:
    """Every module name importable from somewhere inside the project.

    Deliberately generous. Real repos put importable code under backend/, app/,
    cli/, services/ and so on, and their tests import those modules by bare name
    because pytest inserts the containing directory on sys.path. Restricting
    this to the project root and src/ makes the linter fire on working code --
    a false positive here costs far more than a missed hallucination.
    """
    names: Set[str] = set()
    skip = {
        ".git", "node_modules", "__pycache__", "dist", "build", ".next",
        ".tox", ".mypy_cache", ".pytest_cache", "site-packages",
    } | set(VENV_DIRS)

    for dirpath, dirnames, filenames in os.walk(project):
        dirnames[:] = [
            d for d in dirnames if d not in skip and not d.startswith(".")
        ]
        if not any(f.endswith(".py") for f in filenames):
            continue
        # Any directory holding .py files is an import root: its modules are
        # importable by bare name from within it, and the directory itself is
        # importable from its parent -- with or without __init__.py, since PEP
        # 420 makes plain directories namespace packages.
        for filename in filenames:
            if filename.endswith(".py") and filename != "__init__.py":
                names.add(filename[:-3])
        names.add(os.path.basename(dirpath))
    return names


# Distributions whose import name differs from their package name. Resolving
# these from a manifest alone is impossible without installing them, so the
# common offenders are mapped explicitly.
DIST_TO_IMPORT = {
    "pyyaml": {"yaml"},
    "pillow": {"PIL"},
    "opencv_python": {"cv2"},
    "opencv_python_headless": {"cv2"},
    "beautifulsoup4": {"bs4"},
    "scikit_learn": {"sklearn"},
    "scikit_image": {"skimage"},
    "python_dateutil": {"dateutil"},
    "python_dotenv": {"dotenv"},
    "msgpack_python": {"msgpack"},
    "attrs": {"attr"},
    "protobuf": {"google"},
    "setuptools": {"setuptools", "pkg_resources"},
    "typing_extensions": {"typing_extensions"},
    "pytest_cov": {"pytest_cov"},
    "google_api_python_client": {"googleapiclient", "google"},
}


def _import_names_for_declared(declared: Set[str]) -> Set[str]:
    """Import names implied by a set of declared distribution names."""
    names = set(declared)
    for dist in declared:
        names.update(DIST_TO_IMPORT.get(dist, ()))
        # Every google-* distribution installs into the `google` namespace.
        if dist.startswith("google_"):
            names.add("google")
        if dist.startswith("azure_"):
            names.add("azure")
    return names


def _configured_ignores(project: str) -> Set[str]:
    """Modules the user has declared as provided by their runtime.

    Some imports legitimately never appear in a manifest because a host supplies
    them -- Airflow inside its scheduler image, dbutils on Databricks. Those are
    real, correct code, so there has to be a way to say so once instead of
    reading the same finding forever.

        [tool.agentmeter]
        lint_ignore = ["airflow", "pendulum"]
    """
    ignores: Set[str] = set()
    pyproject = os.path.join(project, "pyproject.toml")
    if not os.path.isfile(pyproject):
        return ignores
    try:
        import tomllib
    except ImportError:
        return ignores
    try:
        with open(pyproject, "rb") as fh:
            data = tomllib.load(fh)
    except Exception:
        return ignores
    section = (data.get("tool") or {}).get("agentmeter") or {}
    for name in section.get("lint_ignore") or []:
        if isinstance(name, str):
            ignores.add(name.strip())
    return ignores


def _declared_node_deps(project: str) -> Set[str]:
    names: Set[str] = set()
    path = os.path.join(project, "package.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return names
    for field in (
        "dependencies",
        "devDependencies",
        "peerDependencies",
        "optionalDependencies",
    ):
        block = data.get(field)
        if isinstance(block, dict):
            names.update(block.keys())
    return names


def _tsconfig_aliases(project: str) -> Set[str]:
    """Path-alias prefixes from tsconfig/jsconfig, e.g. '@/' or '~/'."""
    prefixes: Set[str] = set()
    for name in ("tsconfig.json", "jsconfig.json"):
        path = os.path.join(project, name)
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        # Strip // and /* */ comments -- tsconfig is JSON-with-comments.
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        text = re.sub(r"(^|\s)//[^\n]*", "", text)
        try:
            data = json.loads(text)
        except ValueError:
            continue
        paths = ((data.get("compilerOptions") or {}).get("paths") or {})
        for key in paths:
            prefixes.add(key.split("*", 1)[0])
    return prefixes


# --------------------------------------------------------------------------
# extraction


def _python_imports(source: str, path: str) -> List:
    """[(module, lineno, optional)] for absolute top-level imports."""
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError:
        return []

    optional_lines: Set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            handles_import_error = any(
                (
                    isinstance(h.type, ast.Name)
                    and h.type.id in {"ImportError", "ModuleNotFoundError", "Exception"}
                )
                or (
                    isinstance(h.type, ast.Tuple)
                    and any(
                        isinstance(e, ast.Name)
                        and e.id in {"ImportError", "ModuleNotFoundError"}
                        for e in h.type.elts
                    )
                )
                or h.type is None
                for h in node.handlers
            )
            if handles_import_error:
                for child in ast.walk(node):
                    if isinstance(child, (ast.Import, ast.ImportFrom)):
                        optional_lines.add(child.lineno)

    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append(
                    (alias.name.split(".")[0], node.lineno, node.lineno in optional_lines)
                )
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                continue  # relative import: resolved by the package itself
            if not node.module:
                continue
            found.append(
                (node.module.split(".")[0], node.lineno, node.lineno in optional_lines)
            )
    return found


def _js_code_positions(source: str) -> bytearray:
    """1 for each character that is real code, 0 inside a comment or string.

    The specifier of a genuine import is itself a string, so this is applied to
    the *keyword* position rather than the specifier: `import`/`require` in live
    code is code, while the same word inside a comment or a quoted string is
    not. That distinguishes a real import from a commented-out one and from a
    string that merely contains import-shaped text.
    """
    mask = bytearray(b"\x01") * len(source)
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        if ch == "/" and nxt == "/":
            while i < n and source[i] != "\n":
                mask[i] = 0
                i += 1
            continue
        if ch == "/" and nxt == "*":
            while i < n and not (source[i] == "*" and i + 1 < n and source[i + 1] == "/"):
                mask[i] = 0
                i += 1
            for _ in range(min(2, n - i)):
                mask[i] = 0
                i += 1
            continue
        if ch in "\"'`":
            quote = ch
            mask[i] = 0
            i += 1
            while i < n:
                if source[i] == "\\":
                    mask[i] = 0
                    if i + 1 < n:
                        mask[i + 1] = 0
                    i += 2
                    continue
                if source[i] == quote:
                    mask[i] = 0
                    i += 1
                    break
                # An unterminated single/double quoted string cannot span lines.
                if source[i] == "\n" and quote != "`":
                    break
                mask[i] = 0
                i += 1
            continue
        i += 1
    return mask


def _js_imports(source: str) -> List:
    """[(specifier, lineno)] for static and dynamic module specifiers."""
    mask = _js_code_positions(source)
    found = []
    for match in _JS_IMPORT_RE.finditer(source):
        spec = match.group("mod") or match.group("req") or match.group("dyn")
        if not spec:
            continue
        start = match.start()
        # The keyword must be live code, not text inside a comment or string.
        if start < len(mask) and not mask[start]:
            continue
        lineno = source.count("\n", 0, start) + 1
        found.append((spec, lineno))
    return found


def _package_root(spec: str) -> str:
    """'@scope/pkg/sub' -> '@scope/pkg'; 'lodash/fp' -> 'lodash'."""
    if spec.startswith("@"):
        parts = spec.split("/")
        return "/".join(parts[:2]) if len(parts) >= 2 else spec
    return spec.split("/")[0]


# --------------------------------------------------------------------------
# checking


def _iter_files(target: str, exts) -> Iterable[str]:
    if os.path.isfile(target):
        if target.endswith(tuple(exts)):
            yield target
        return
    skip = {
        ".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
        ".next", ".tox", ".mypy_cache", ".pytest_cache", "site-packages",
    }
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".")]
        for name in filenames:
            if name.endswith(tuple(exts)):
                yield os.path.join(dirpath, name)


def changed_files(project: str) -> Optional[List[str]]:
    """Files touched relative to HEAD, or None outside a git repo."""
    try:
        proc = subprocess.run(
            ["git", "-C", project, "diff", "--name-only", "--diff-filter=ACMR", "HEAD"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    files = [
        os.path.join(project, line.strip())
        for line in proc.stdout.splitlines()
        if line.strip()
    ]
    untracked = subprocess.run(
        ["git", "-C", project, "ls-files", "--others", "--exclude-standard"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if untracked.returncode == 0:
        files.extend(
            os.path.join(project, line.strip())
            for line in untracked.stdout.splitlines()
            if line.strip()
        )
    return [f for f in files if os.path.isfile(f)]


def run(
    project: str, only_changed: bool = False, ignore: Optional[Iterable[str]] = None
) -> List[Finding]:
    project = os.path.abspath(project)
    findings: List[Finding] = []

    subset = None
    if only_changed:
        subset = changed_files(project)
        if subset is None:
            # Falling back to a full scan here would gate CI on the whole
            # repository while the output claims it only looked at the diff.
            raise LintScopeError(
                "cannot determine changed files: {} is not a git repository, or "
                "git is unavailable. Re-run without --changed to scan "
                "everything.".format(project)
            )
    ignored = _configured_ignores(project) | {n.strip() for n in (ignore or [])}

    stdlib = _stdlib_names()
    installed = _installed_python_modules() | _venv_modules(project)
    declared = _import_names_for_declared(_declared_python_deps(project))
    local = _local_python_modules(project)
    node_deps = _declared_node_deps(project)
    node_roots = {_package_root(d) for d in node_deps}
    aliases = _tsconfig_aliases(project)

    py_files = (
        [f for f in subset if f.endswith(PY_EXT)]
        if subset is not None
        else list(_iter_files(project, PY_EXT))
    )
    js_files = (
        [f for f in subset if f.endswith(JS_EXT)]
        if subset is not None
        else list(_iter_files(project, JS_EXT))
    )

    for path in py_files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                source = fh.read()
        except OSError:
            continue
        # A module can import its own siblings by bare name.
        siblings = {
            n[:-3]
            for n in os.listdir(os.path.dirname(path) or ".")
            if n.endswith(".py")
        }
        for module, lineno, optional in _python_imports(source, path):
            if (
                module in stdlib
                or module in installed
                or module in local
                or module in siblings
                or module in ignored
                or module in declared
                or _normalise_dist(module) in declared
            ):
                continue
            findings.append(
                Finding(
                    check="lint",
                    severity="low" if optional else "high",
                    title="unresolved import: {}".format(module),
                    detail=(
                        "optional import guarded by try/except ImportError"
                        if optional
                        else "not in the standard library, not a module in this "
                        "project, not installed in its virtualenv, and not "
                        "declared in its dependencies -- either the package "
                        "does not exist or it is an undeclared dependency"
                    ),
                    location="{}:{}".format(os.path.relpath(path, project), lineno),
                    fix="add it to the project's dependencies, or fix the name",
                )
            )

    for path in js_files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                source = fh.read()
        except OSError:
            continue
        for spec, lineno in _js_imports(source):
            if spec.startswith(".") or spec.startswith("/"):
                continue
            if any(spec.startswith(prefix) for prefix in aliases if prefix):
                continue
            if spec.startswith("node:") or spec.startswith("bun:"):
                continue
            root = _package_root(spec)
            if (
                root in NODE_BUILTINS
                or root in node_roots
                or root in JS_HOST_PROVIDED
                or root in ignored
            ):
                continue
            findings.append(
                Finding(
                    check="lint",
                    severity="high",
                    title="undeclared package: {}".format(root),
                    detail=(
                        "imported as '{}' but absent from package.json and not a "
                        "Node builtin".format(spec)
                    ),
                    location="{}:{}".format(os.path.relpath(path, project), lineno),
                    fix="npm install {} --save".format(root),
                )
            )

    return findings
