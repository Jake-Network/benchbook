"""Integrity of a commit against its merge-base: the guarded paths it changed, whether a change only adds tests or
weakens them (T04), and whether the [checks] declarations moved."""
from __future__ import annotations

import ast
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from ..core.globs import matching
from .declarations import Base
from .gitrepo import _diff_u0, _git, _Unreadable, changed_paths, config_at

MAX_GUARD_FILES = 100  # stored in metrics; guard_touched is computed from all of them
# T04: an added line with one of these makes a guarded file weakened even when nothing was deleted.
SKIP_MARKERS = ("pytest.mark.skip", "pytest.mark.xfail", "pytest.skip(", "unittest.skip", "it.skip(", "describe.skip(",
                "test.skip(", "xit(", "t.Skip(", "#[ignore]", "@Disabled", "@Ignore")
# Files whose any change can weaken every test (an autouse fixture, a collection hook): never "added only", except a
# new one that only imports plain functions from the repository (_imports_only_conftest).
ALWAYS_WEAKENING = ("conftest.py",)


@dataclass
class Integrity:
    guard_files: list[str]  # changed files (deleted ones included) that match a guard glob
    checks_changed: bool  # the commit's [checks] differ from the merge-base's, or the pin moved under the work
    # T04: guard_files split by what the change did. added: new files (binary ones included; a new conftest.py only
    # when it only imports, _imports_only_conftest); appended: lines added, none deleted or changed; weakened:
    # anything else, a skip marker added, or any other change to a conftest.py.
    guard_added: list[str] = field(default_factory=list)
    guard_appended: list[str] = field(default_factory=list)
    guard_weakened_files: list[str] = field(default_factory=list)
    tests_before: int | None = None  # JUnit testcases that ran at the merge-base, over the JUnit checks
    tests_after: int | None = None
    # The JUnit checks that ran fewer testcases than at the merge-base, each compared with itself: tests added to one
    # check never make up for tests gone from another.
    fewer_tests_in: list[str] = field(default_factory=list)
    # The commit's own config.toml [checks] differ from the merge-base's (or cannot be read): checks_changed without
    # a pin that moved. Not stored; an attempt read back from the ledger infers it (verify._from_stored).
    config_changed: bool = False

    @property
    def guard_touched(self) -> bool:
        return bool(self.guard_files)

    @property
    def fewer_tests(self) -> bool:
        return bool(self.fewer_tests_in)

    @property
    def guard_weakened(self) -> bool:
        """What sends a commit to a person (T04): a guarded file weakened, or a JUnit check ran fewer tests than at
        the merge-base. Tests only added are not."""
        return bool(self.guard_weakened_files) or self.fewer_tests


def integrity(repo: Path, base: Base, commit: str, pin_moved: bool = False) -> Integrity:
    """Step 2. pin_moved: the pinned checks changed under the work (pin_changed), which counts as a [checks] change."""
    guard_files = matching(changed_paths(repo, base.merge_base, commit), base.guard_paths)
    added, appended, weakened = classify_guard(repo, base.merge_base, commit, guard_files)
    try:
        found = config_at(repo, commit)
    except _Unreadable:
        return Integrity(guard_files, True, added, appended, weakened, config_changed=True)
    before = config_at(repo, base.merge_base)
    old = before[0].get("checks") if before else None
    new = found[0].get("checks") if found else None
    # parsed tables: comments and layout are no change
    return Integrity(guard_files, old != new or pin_moved, added, appended, weakened, config_changed=old != new)


def classify_guard(repo: Path, merge_base: str, commit: str,
                   files: Sequence[str]) -> tuple[list[str], list[str], list[str]]:
    """T04: (added, appended, weakened) of the changed guarded files. A new file is added and a file with lines added
    and none deleted is appended, unless an added line carries a SKIP_MARKERS entry or the file is a conftest.py;
    everything else (deleted, rewritten, a binary change) is weakened. A new binary file is added: it cannot change an
    assertion, and a test that reads it is classified on its own. A new conftest.py is added only when it only
    imports (_imports_only_conftest). A Python file whose deleted lines are all in import statements can also count as
    lines added when the import bindings are preserved (_imports_extended)."""
    if not files:
        return [], [], []
    out = _git(repo, "diff", "--numstat", "--no-renames", "-z", merge_base, commit, "--", *files).stdout
    deleted: dict[str, int | None] = {}
    for entry in out.split("\0"):
        parts = entry.split("\t")
        if len(parts) == 3 and parts[2]:
            deleted[parts[2]] = int(parts[1]) if parts[1].isdigit() else None  # "-": binary
    status = {}
    names = _git(repo, "diff", "--name-status", "--no-renames", "-z", merge_base, commit, "--", *files).stdout
    items = [x for x in names.split("\0") if x]
    for st, path in zip(items[::2], items[1::2], strict=False):
        status[path] = st[:1]
    added: list[str] = []
    appended: list[str] = []
    weakened: list[str] = []
    for f in files:
        st, dels = status.get(f, ""), deleted.get(f)
        if st == "A" and Path(f).name in ALWAYS_WEAKENING:
            (added if _imports_only_conftest(repo, merge_base, commit, f) else weakened).append(f)
        elif st == "A" and dels is None:  # a new binary file
            (added if _new_data_file(repo, commit, f) else weakened).append(f)
        elif Path(f).name in ALWAYS_WEAKENING or st not in ("A", "M") or dels is None:
            weakened.append(f)
        elif _adds_skip(diff := _diff_u0(repo, merge_base, commit, f)):
            weakened.append(f)
        elif st == "M" and dels > 0 and not _imports_extended(repo, merge_base, commit, f, diff):
            weakened.append(f)
        else:
            (added if st == "A" else appended).append(f)
    return added, appended, weakened


def _adds_skip(diff: str) -> bool:
    return any(line.startswith("+") and not line.startswith("+++") and any(m in line for m in SKIP_MARKERS)
               for line in diff.splitlines())


# A new binary file is added only when it is data: Python can import (or a path hook can load) these instead of
# source.
CODE_SUFFIXES = frozenset({".so", ".pyd", ".pyc", ".pyo", ".pth", ".zip", ".egg", ".whl", ".dll", ".dylib", ".py"})
UNREADABLE = "\0unreadable"  # _resolve: the first candidate exists but is not Python that parses (a symlink, say)
MAX_IMPORT_DEPTH = 50  # repository modules a new conftest.py reaches through imports, checked before giving up
FIXTURE_KEYWORDS = frozenset({"scope", "params", "ids", "name"})  # an imported fixture: autouse only as False


def _new_data_file(repo: Path, commit: str, path: str) -> bool:
    """A new file git counts as binary is added when it is data: not a format Python loads code from, and really
    binary (a NUL byte or not UTF-8). A text file marked binary in .gitattributes is read as text: added unless it
    carries a skip marker."""
    if PurePosixPath(path).suffix.lower() in CODE_SUFFIXES or _mode(repo, commit, path) != "100644":
        return False
    p = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", f"{commit}:{path}"], capture_output=True,
                       stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        return False
    if b"\0" in p.stdout:
        return True
    try:
        text = p.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return not any(m in text for m in SKIP_MARKERS)


def _mode(repo: Path, commit: str, path: str) -> str | None:
    """The git mode of path at commit (100644, 100755, 120000 for a symlink...), None when there is no such file."""
    if "\0" in path:  # UNREADABLE
        return None
    out = _git(repo, "ls-tree", "-z", commit, "--", path, check=False).stdout
    for entry in out.split("\0"):
        meta, _, name = entry.partition("\t")
        if name == path and meta.split(" ")[1:2] == ["blob"]:
            return meta.split(" ")[0]
    return None


def _parsed_at(repo: Path, commit: str, path: str) -> ast.Module | None:
    """The Python file at commit, parsed; None when it is not there, is a symlink or does not parse."""
    if _mode(repo, commit, path) not in ("100644", "100755"):
        return None
    shown = _git(repo, "show", f"{commit}:{path}", check=False)
    if shown.returncode != 0:
        return None
    try:
        return ast.parse(shown.stdout)
    except (SyntaxError, ValueError):
        return None


def _body(tree: ast.Module) -> list[ast.stmt]:
    """The top-level statements without the module docstring."""
    b = tree.body
    if b and isinstance(b[0], ast.Expr) and isinstance(b[0].value, ast.Constant) and isinstance(b[0].value.value, str):
        return b[1:]
    return b


def _imports_only_conftest(repo: Path, merge_base: str, commit: str, path: str) -> bool:
    """Whether a new conftest.py at commit cannot change an existing test. Every top-level statement (a module
    docstring aside) is an import; none is a * import or binds a pytest_ name (pytest registers a hook by name). Each
    repository module it imports, and every repository module those import in turn, is inert (_inert: imports and
    plainly decorated defs only, so importing it runs nothing). Each name of `from M import ...` with M in the
    repository is a def bound once in M that is not an autouse fixture or a hook, and a fixture among them does not
    take a name an existing test file under the conftest's folder uses (it would replace that fixture there). An
    `import M` of a module outside the repository (pytest, the standard library) only binds a name, while the
    module of `from M import ...` must be in the repository; `from __future__` is no module. Anything else is
    weakened: pytest_plugins, a name M imports from elsewhere, a symlink."""
    tree = _parsed_at(repo, commit, path)
    if tree is None:
        return False
    seen: set[str] = set()
    fixtures: list[str] = []
    for node in _body(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            return False
        if any(a.name == "*" or _bound_name(a).startswith("pytest_") for a in node.names):
            return False
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            continue
        for module in _imported_modules(repo, commit, path, node):
            if not _inert(repo, commit, module, seen):
                return False
        if isinstance(node, ast.ImportFrom):
            found = _resolve(repo, commit, path, node.level, node.module)
            if found is None:  # the module of a from-import must be in the repository
                return False
            names = _plain_defs(repo, commit, found, [a.name for a in node.names])
            if names is None:
                return False
            fixtures += names
    return not fixtures or not set(fixtures) & _names_used_under(repo, merge_base, PurePosixPath(path).parent)


def _basedir(repo: Path, commit: str, path: str) -> PurePosixPath:
    """The folder pytest's default import mode (prepend) puts first on sys.path for a file: the first folder up from
    it without an __init__.py."""
    d = PurePosixPath(path).parent
    while str(d) != "." and _mode(repo, commit, str(d / "__init__.py")) is not None:
        d = d.parent
    return d


def _resolve(repo: Path, commit: str, importer: str, level: int, module: str | None) -> str | None:
    """The repository file `from <level dots><module> import` in importer loads, in Python's order (a package
    before a module); for an absolute import, from importer's basedir, the root, then src/. None when no candidate
    exists (a module from outside the repository); UNREADABLE when the first one that exists cannot be read as Python
    (a symlink, a file that does not parse), which must not fall through to the next."""
    parts = module.split(".") if module else []
    if level:
        where = PurePosixPath(importer).parent
        for _ in range(level - 1):
            where = where.parent
        roots = [where]
    else:
        roots = list(dict.fromkeys([_basedir(repo, commit, importer), PurePosixPath("."), PurePosixPath("src")]))
    for root in roots:
        stem = root.joinpath(*parts)
        for candidate in ([str(stem / "__init__.py"), f"{stem}.py"] if parts else [str(stem / "__init__.py")]):
            if _mode(repo, commit, candidate) is not None:
                return candidate if _parsed_at(repo, commit, candidate) is not None else UNREADABLE
    return None


def _imported_modules(repo: Path, commit: str, importer: str, node: ast.Import | ast.ImportFrom) -> list[str]:
    """The repository files an import statement runs: each module and the __init__.py of the packages above it."""
    out: list[str] = []
    targets: list[tuple[int, str | None]]
    if isinstance(node, ast.Import):
        targets = [(0, a.name) for a in node.names]
    else:
        targets = [(node.level, node.module)]
    for level, module in targets:
        parts = module.split(".") if module else []
        for i in range(1, len(parts) + 1) if parts else [0]:
            found = _resolve(repo, commit, importer, level, ".".join(parts[:i]) or None)
            if found is not None:
                out.append(found)
    return out


def _bindings(tree: ast.Module) -> dict[str, int]:
    """How many top-level statements bind each name (a def, a class, an import, an assignment target...)."""
    count: dict[str, int] = {}
    for node in tree.body:
        names: list[str] = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [_bound_name(a) for a in node.names]
        else:
            names = [n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
        for n in names:
            count[n] = count.get(n, 0) + 1
    return count


def _inert(repo: Path, commit: str, path: str, seen: set[str]) -> bool:
    """Whether importing a repository module runs nothing but other inert modules: its top-level statements are
    imports and defs whose decorators are pytest's own with literal arguments (_pytest_decorator)."""
    if path in seen:
        return True
    if len(seen) >= MAX_IMPORT_DEPTH:
        return False
    seen.add(path)
    tree = _parsed_at(repo, commit, path)
    if tree is None:
        return False
    bound = _bindings(tree)
    for node in _body(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                continue
            if not all(_inert(repo, commit, m, seen) for m in _imported_modules(repo, commit, path, node)):
                return False
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(_pytest_decorator(d, tree, bound) is None for d in node.decorator_list):
                return False
        else:
            return False
    return True


def _pytest_decorator(d: ast.expr, tree: ast.Module, bound: dict[str, int]) -> tuple[str, dict[str, Any]] | None:
    """(fixture or hookimpl, its keyword arguments) when d is pytest's own decorator, bare or called with literal
    keyword arguments only: `@pytest.fixture` / `@pytest.hookimpl` with `pytest` bound once by `import pytest`, or
    `@fixture` / `@hookimpl` bound once by `from pytest import ...` without an alias. Applying it only marks the
    function. None for any other decorator, which may run anything when the module is imported."""
    call = d if isinstance(d, ast.Call) else None
    target = call.func if call is not None else d
    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "pytest":
        kind = target.attr
        ok = bound.get("pytest") == 1 and any(isinstance(n, ast.Import) and any(
            a.name == "pytest" and a.asname is None for a in n.names) for n in tree.body)
    elif isinstance(target, ast.Name):
        kind = target.id
        ok = bound.get(kind) == 1 and any(
            isinstance(n, ast.ImportFrom) and n.module == "pytest" and not n.level
            and any(a.name == kind and a.asname is None for a in n.names) for n in tree.body)
    else:
        return None
    if kind not in ("fixture", "hookimpl") or not ok:
        return None
    if call is None:
        return kind, {}
    if call.args or any(kw.arg is None for kw in call.keywords):
        return None
    kwargs: dict[str, Any] = {}
    for kw in call.keywords:
        try:
            kwargs[str(kw.arg)] = ast.literal_eval(kw.value)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            return None
    return kind, kwargs


def _plain_defs(repo: Path, commit: str, module: str, names: list[str]) -> list[str] | None:
    """The fixture names among names, each a def bound once at the top of module with plain fixture decorators
    only; None when one is not (another binding, a class, an autouse fixture, a hookimpl or any other decorator)."""
    tree = _parsed_at(repo, commit, module)
    if tree is None:
        return None
    bound = _bindings(tree)
    defs = {d.name: d for d in tree.body if isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef))}
    fixtures: list[str] = []
    for n in names:
        if n not in defs or bound.get(n) != 1:
            return None
        for d in defs[n].decorator_list:
            found = _pytest_decorator(d, tree, bound)
            if found is None or found[0] != "fixture":
                return None
            kind, kwargs = found
            if set(kwargs) - FIXTURE_KEYWORDS - {"autouse"} or kwargs.get("autouse", False) is not False:
                return None
            name = kwargs.get("name", n)
            if not isinstance(name, str):
                return None
            fixtures.append(name)
    return fixtures


def _names_used_under(repo: Path, merge_base: str, folder: PurePosixPath) -> set[str]:
    """Every parameter name and string constant in the Python files under folder at the merge-base: the fixtures
    the existing tests there can request (by argument, usefixtures or getfixturevalue)."""
    out: set[str] = set()
    where = [] if str(folder) == "." else ["--", str(folder)]
    files = _git(repo, "ls-tree", "-r", "-z", "--name-only", merge_base, *where, check=False).stdout.split("\0")
    for f in files:
        if f.endswith(".py") and (tree := _parsed_at(repo, merge_base, f)) is not None:
            for n in ast.walk(tree):
                if isinstance(n, ast.arg):
                    out.add(n.arg)
                elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                    out.update(n.value.replace(",", " ").split())
    return out


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@", re.MULTILINE)


def _imports_extended(repo: Path, merge_base: str, commit: str, path: str, diff: str) -> bool:
    """Allow a Python test to extend module-level imports without changing existing bindings or statement order."""
    if not path.endswith(".py"):
        return False
    deleted = {start + i for m in HUNK.finditer(diff)
               for start, n in [(int(m.group(1)), 1 if m.group(2) is None else int(m.group(2)))] for i in range(n)}
    trees = []
    for ref in (merge_base, commit):
        shown = _git(repo, "show", f"{ref}:{path}", check=False)
        if shown.returncode != 0:
            return False
        try:
            trees.append(ast.parse(shown.stdout))
        except (SyntaxError, ValueError):
            return False
    old, new = trees
    top_level = {node for node in old.body if isinstance(node, (ast.Import, ast.ImportFrom))}
    in_import: set[int] = set()
    elsewhere: set[int] = set()
    for node in ast.walk(old):
        if node in top_level and isinstance(node, (ast.Import, ast.ImportFrom)):
            in_import.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
        elif isinstance(node, ast.stmt):
            # A compound statement holds its body's lines: only its header line is its own.
            own = node.lineno if hasattr(node, "body") else None
            elsewhere.update([own] if own is not None else range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return bool(deleted and deleted <= in_import and not deleted & elsewhere and _keeps_import_bindings(old, new))


def _bound_name(alias: ast.alias) -> str:
    return alias.asname or alias.name.split(".", 1)[0]


def _added_imports(old: ast.stmt | None, new: ast.Import | ast.ImportFrom) -> list[ast.alias] | None:
    """New names in the same import statement when its old names are still in order."""
    if not isinstance(old, (ast.Import, ast.ImportFrom)) or type(old) is not type(new):
        return None
    if isinstance(old, ast.ImportFrom) and isinstance(new, ast.ImportFrom):
        if (old.level, old.module) != (new.level, new.module):
            return None
    added = []
    remaining = iter(old.names)
    expected = next(remaining, None)
    for alias in new.names:
        if expected is not None and (alias.name, alias.asname) == (expected.name, expected.asname):
            expected = next(remaining, None)
        else:
            added.append(alias)
    return added if expected is None else None


def _keeps_import_bindings(old: ast.Module, new: ast.Module) -> bool:
    # References matter as much as declarations: a new import can also shadow a builtin used in an assertion.
    names: set[str] = set()
    for node in ast.walk(old):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.alias):
            names.add(_bound_name(node))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)

    remaining = iter(old.body)
    expected = next(remaining, None)
    for node in new.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            added = _added_imports(expected, node)
            if added is None:
                added = node.names
            else:
                expected = next(remaining, None)
            if added and isinstance(node, ast.ImportFrom) and node.module == "__future__":
                return False
            for alias in added:
                name = _bound_name(alias)
                if name == "*" or name in names:
                    return False
                names.add(name)
        elif expected is not None and ast.dump(node) == ast.dump(expected):
            expected = next(remaining, None)
    return expected is None
