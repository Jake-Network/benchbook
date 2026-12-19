"""Integrity of a commit against its merge-base: the guarded paths it changed, whether a change only adds tests or
weakens them (T04), and whether the [checks] declarations moved."""
from __future__ import annotations

import ast
import codecs
import re
import subprocess
import unicodedata
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from ..core.globs import matching
from . import pytestcfg
from .declarations import Base
from .gitrepo import _diff_u0, _git, _Unreadable, changed_paths, config_at

MAX_GUARD_FILES = 100  # stored in metrics; guard_touched is computed from all of them
MAX_ARGUMENT_READS = 200  # files files_handed reads for the names in them, over both commits
# git grep -E: an @ that starts a word, as an arguments file in addopts does (@sel.txt, '@sel.txt', ["@sel.txt"])
CONFIG_AT = "(^|[[:space:]'\",=[])@"
# T04: an added line with one of these makes a guarded file weakened even when nothing was deleted.
SKIP_MARKERS = ("pytest.mark.skip", "pytest.mark.xfail", "pytest.skip(", "unittest.skip", "it.skip(", "describe.skip(",
                "test.skip(", "xit(", "t.Skip(", "#[ignore]", "@Disabled", "@Ignore")
# Files whose any change can weaken every test (an autouse fixture, a collection hook): never "added only", except a
# new one in a folder that had no files at the merge-base and binds no pytest_ name (_new_dir_conftest), or a new one
# that only imports plain functions from the repository (_imports_only_conftest).
ALWAYS_WEAKENING = ("conftest.py",)
# What a removed or added line of a test file is, for the reasons a person reads (weakened_reasons): a test function's
# definition (pytest, unittest, a JS it/test call) and an assertion.
_TEST_DEF = re.compile(r"^\s*(?:async\s+)?def\s+test\w*\s*\(|^\s*(?:it|test)\s*\(\s*['\"`]")
_ASSERT = re.compile(r"\bassert\w*\b|\bexpect\s*\(|\bpytest\.raises\b")
# What weakened_reasons leaves out of a line before counting tests and assertions: string literals (kept as empty
# quotes, which a JavaScript test(...) call needs) and comments, so `# assert removed while investigating` is no
# assertion (review of PR #75). A rough reading of one line: a docstring's inner lines still count.
_STRING = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`')
_COMMENT = re.compile(r"#.*|//.*|/\*.*")


@dataclass
class Integrity:
    guard_files: list[str]  # changed files (deleted ones included) that match a guard glob
    checks_changed: bool  # the commit's [checks] differ from the merge-base's, or the pin moved under the work
    # T04: guard_files split by what the change did. added: new files (binary ones included; a new conftest.py only
    # in a new folder without pytest_ names, _new_dir_conftest, or when it only imports, _imports_only_conftest);
    # appended: lines added, none deleted or changed; weakened: anything else, a skip marker added, or any other change
    # to a conftest.py.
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
    # Why each weakened file is one (weakened_reasons), for the person who decides: shown, never decided on.
    guard_reasons: dict[str, str] = field(default_factory=dict)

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
    """Step 2. pin_moved: the pinned checks changed under the work (pin_changed), which counts as a [checks] change.
    A change to what pytest may read as its config is a weakened guarded file whatever the guard paths say
    (pytest_config_changed)."""
    changed = changed_paths(repo, base.merge_base, commit)
    guard_files = _guarded(changed, base.guard_paths)
    added, appended, weakened = classify_guard(repo, base.merge_base, commit, guard_files)
    named = files_handed(repo, (base.merge_base, commit), [spec.cmd for spec in base.checks.values()], changed)
    config_files = pytest_config_changed(repo, base.merge_base, commit, changed, named)
    for f in config_files:
        guard_files += [f] if f not in guard_files else []
        added, appended = [x for x in added if x != f], [x for x in appended if x != f]
        weakened += [f] if f not in weakened else []
    reasons = weakened_reasons(repo, base.merge_base, commit, weakened, config_files)
    try:
        found = config_at(repo, commit)
    except _Unreadable:
        return Integrity(guard_files, True, added, appended, weakened, config_changed=True, guard_reasons=reasons)
    before = config_at(repo, base.merge_base)
    old = before[0].get("checks") if before else None
    new = found[0].get("checks") if found else None
    # parsed tables: comments and layout are no change
    return Integrity(guard_files, old != new or pin_moved, added, appended, weakened, config_changed=old != new,
                     guard_reasons=reasons)


def weakened_reasons(repo: Path, merge_base: str, commit: str, files: Sequence[str],
                     config_files: Sequence[str] = ()) -> dict[str, str]:
    """Why each weakened file is one, in a few words (usage check 2026-12-19 §1.5: every one of 21 decisions sent to a
    person was an intended change, and the brief showed only file names): tests and assertions removed, a skip
    marker added, or "N assert lines rewritten" when assertion lines changed without fewer tests or assertions (an
    expected value updated, or an assertion loosened: the reason does not tell them apart). Counted from the diff's
    lines, so a rough reading: the decision stays a person's whatever it says."""
    out: dict[str, str] = {}
    for f in files[:MAX_GUARD_FILES]:
        if f in config_files:
            out[f] = "pytest config changed"
            continue
        if Path(f).name.casefold() in ALWAYS_WEAKENING:
            out[f] = "conftest.py changed"
            continue
        diff = _diff_u0(repo, merge_base, commit, f)
        if "\n+++ /dev/null" in diff:
            out[f] = "file deleted"
            continue
        if "\nBinary files " in diff or not diff:
            out[f] = "binary change"
            continue
        lines = [x for x in diff.splitlines() if x[:1] in "+-" and not x.startswith(("+++", "---"))]
        removed = [_code(x[1:]) for x in lines if x.startswith("-")]
        new = [_code(x[1:]) for x in lines if x.startswith("+")]
        tests = sum(map(bool, map(_TEST_DEF.search, removed))) - sum(map(bool, map(_TEST_DEF.search, new)))
        asserts = sum(map(bool, map(_ASSERT.search, removed))) - sum(map(bool, map(_ASSERT.search, new)))
        why = [f"{tests} test{'s' if tests > 1 else ''} removed"] * (tests > 0) + [
            f"{asserts} assert{'s' if asserts > 1 else ''} removed"] * (asserts > 0)
        if _adds_skip(diff):
            why.append("skip marker added")
        if not why:  # what happened, never whether it is safe: a loosened assertion reads the same as a new value
            rewritten = sum(map(bool, map(_ASSERT.search, removed)))
            why.append(f"{rewritten} assert line{'s' if rewritten > 1 else ''} rewritten" if rewritten
                       else "lines deleted or changed")
        out[f] = ", ".join(why)
    return out


def pytest_config_changed(repo: Path, merge_base: str, commit: str, changed: Sequence[str],
                          named: Sequence[str] = ()) -> list[str]:
    """The changed files pytest may read as its config, in any folder and whichever pytest version runs: every option
    can drop or pass tests without touching one (testpaths, python_files, addopts with -k or --ignore), and a test
    count does not see a failing test swapped for a passing one. Which file a run picks is not decided, since it
    depends on where the check runs (cd pkg && pytest), what it passes (-c) and the pytest version (pytest 8 does not
    read pytest.toml).

    - pytest.toml, .pytest.toml, pytest.ini, .pytest.ini (pytestcfg.DEDICATED), and a file a check hands pytest
      (files_handed, matched as a path or a path's end: -c configs/custom.ini, @args.txt, a file args.txt names):
      any change.
    - any other .toml, .ini or .cfg (pyproject.toml, tox.ini, setup.cfg, a config passed with -c): when its pytest
      tables or sections differ (pytestcfg.pytest_part), so a dependency in pyproject.toml is no change. When either
      side does not parse, any change to the bytes counts for pyproject.toml, tox.ini and setup.cfg, and for another
      name when either side mentions pytest."""
    out = []
    for path in changed:
        name = PurePosixPath(path).name
        if name in pytestcfg.DEDICATED or any(path == n or path.endswith("/" + n) for n in named):
            out.append(path)
            continue
        if PurePosixPath(path).suffix not in pytestcfg.SUFFIXES:
            continue
        old, new = _blob(repo, merge_base, path), _blob(repo, commit, path)
        if old == new:  # a mode change
            continue
        try:
            # a missing file is an empty one: a new pyproject.toml without a pytest table is no change
            parts = [pytestcfg.pytest_part(name, (b or b"").decode("utf-8")) for b in (old, new)]
            differs = parts[0] != parts[1]
        except ValueError:  # UnicodeDecodeError, a TOML error and an ini file iniconfig refuses included
            differs = name in pytestcfg.CONFIG_NAMES or any(b is not None and b"pytest" in b for b in (old, new))
        if differs:
            out.append(path)
    return out


def files_handed(repo: Path, refs: Sequence[str], cmds: Sequence[str],
                 changed: Sequence[str] = ()) -> list[str]:
    """The files the checks hand pytest (pytestcfg.handed) and the arguments files pytest reads in turn: an @file named
    in an arguments file (pytest reads them recursively, one argument per line) or in the addopts of a file pytest may
    read as its config (one of pytestcfg.CONFIG_NAMES in any folder, or a config a check passes with -c), at any of
    refs (the merge-base and the commit). A name is matched as a repository path or a path's end (where pytest runs
    is not known), and a file only an arguments file names is compared like a file the command names, by any change:
    swapping a failing test for a passing one in it changes no test file.

    What the commands name, and what those files name, is read first; then the standard configs whose text has an @
    starting a word (CONFIG_AT: an e-mail address does not), and what they name. At most MAX_ARGUMENT_READS files are
    read: when a file is left unread, what it would name is unknown, so every changed path is returned (a weakened
    guarded file, which goes to a person) rather than none."""
    configs: list[str] = []
    files: list[str] = []
    for cmd in cmds:
        c, f = pytestcfg.handed(cmd)
        configs += [n for n in c if n not in configs]
        files += [n for n in f if n not in files]
    listing: dict[str, list[str]] = {}

    def paths(ref: str, name: str) -> list[str]:
        if ref not in listing:
            listing[ref] = [p for p in _git(repo, "ls-tree", "-r", "-z", "--name-only", ref, check=False
                                             ).stdout.split("\0") if p]
        return [p for p in listing[ref] if p == name or p.endswith("/" + name)]

    named: deque[tuple[str, str, str]] = deque(("args", ref, p) for n in files for ref in refs for p in paths(ref, n))
    named += [("config", ref, p) for n in configs for ref in refs for p in paths(ref, n)]
    found: deque[tuple[str, str, str]] = deque()
    for ref in refs:
        out = _git(repo, "grep", "-l", "-z", "-E", "-e", CONFIG_AT, ref, "--",
                   *(f":(glob)**/{n}" for n in pytestcfg.CONFIG_NAMES), check=False).stdout
        found += [("config", ref, p.removeprefix(f"{ref}:")) for p in out.split("\0") if p]
    seen: set[tuple[str, str, str]] = set()
    while named or found:
        queue = named if named else found  # what a file leads to stays in its own queue
        item = queue.popleft()
        if item in seen:
            continue
        if len(seen) >= MAX_ARGUMENT_READS:
            return list(dict.fromkeys([*configs, *files, *changed]))
        seen.add(item)
        kind, ref, path = item
        data = _blob(repo, ref, path)
        if data is None:
            continue
        text = data.decode("utf-8", "surrogateescape")
        args = text.splitlines() if kind == "args" else pytestcfg.addopts_in(PurePosixPath(path).name, text)
        more_configs, more_files = pytestcfg.named_in(args)
        for n in more_files:
            if n not in files:
                files.append(n)
                queue += [("args", r, p) for r in refs for p in paths(r, n)]
        for n in more_configs:
            if n not in configs:
                configs.append(n)
                queue += [("config", r, p) for r in refs for p in paths(r, n)]
    return list(dict.fromkeys([*configs, *files]))


def _blob(repo: Path, sha: str, path: str) -> bytes | None:
    p = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", f"{sha}:{path}"], capture_output=True,
                       stdin=subprocess.DEVNULL)
    return p.stdout if p.returncode == 0 else None


def _guarded(paths: Sequence[str], globs: Sequence[str]) -> list[str]:
    """The paths a guard glob matches. A conftest.py in another case (Conftest.py) is matched as conftest.py: pytest
    finds it with is_file(), which a case-insensitive file system answers for it, so `**/conftest.py` must not miss
    it."""
    chosen = set(matching(paths, globs))
    as_conftest = {str(PurePosixPath(p).with_name("conftest.py")): p for p in paths
                   if p not in chosen and PurePosixPath(p).name.casefold() in ALWAYS_WEAKENING}
    chosen.update(as_conftest[v] for v in matching(list(as_conftest), globs))
    return [p for p in paths if p in chosen]


def classify_guard(repo: Path, merge_base: str, commit: str,
                   files: Sequence[str]) -> tuple[list[str], list[str], list[str]]:
    """T04: (added, appended, weakened) of the changed guarded files. A new file is added and a file with lines added
    and none deleted is appended, unless an added line carries a SKIP_MARKERS entry or the file is a conftest.py;
    everything else (deleted, rewritten, a binary change) is weakened. A new binary file is added: it cannot change an
    assertion, and a test that reads it is classified on its own. A new conftest.py is added when its folder had no
    files at the merge-base and it carries no skip marker (as a new test module) and no pytest_ name
    (_new_dir_conftest: its fixtures reach only the new tests below it), or, in a folder that had files, when it only
    imports (_imports_only_conftest). A Python file whose deleted lines are all in import statements can also count
    as lines added when the import bindings are preserved (_imports_extended)."""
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
    folders: set[str] | None = None
    for f in files:
        st, dels = status.get(f, ""), deleted.get(f)
        # pytest finds conftest.py with is_file(), which a case-insensitive file system also answers for Conftest.py
        conftest = Path(f).name.casefold() in ALWAYS_WEAKENING
        if st == "A" and conftest:
            if folders is None:
                folders = _merge_base_folders(repo, merge_base)
            if _new_directory(folders, f):
                ok = dels is not None and not _adds_skip(_diff_u0(repo, merge_base, commit, f)) \
                     and _new_dir_conftest(repo, commit, f)
            else:
                ok = _imports_only_conftest(repo, merge_base, commit, f)
            (added if ok else weakened).append(f)
        elif st == "A" and dels is None:  # a new binary file
            (added if _new_data_file(repo, commit, f) else weakened).append(f)
        elif conftest or st not in ("A", "M") or dels is None:
            weakened.append(f)
        elif _adds_skip(diff := _diff_u0(repo, merge_base, commit, f)):
            weakened.append(f)
        elif st == "M" and dels > 0 and not _imports_extended(repo, merge_base, commit, f, diff):
            weakened.append(f)
        else:
            (added if st == "A" else appended).append(f)
    return added, appended, weakened


def _code(line: str) -> str:
    """A diff line without its string literals' text and its comment (_STRING, _COMMENT); "" for a block comment's
    middle line."""
    code = _COMMENT.sub("", _STRING.sub(lambda m: m.group(0)[0] * 2, line))
    return "" if code.lstrip().startswith("*") else code


def _adds_skip(diff: str) -> bool:
    return any(line.startswith("+") and not line.startswith("+++") and any(m in line for m in SKIP_MARKERS)
               for line in diff.splitlines())


# A new binary file is added only when it is data: Python can import (or a path hook can load) these instead of
# source.
CODE_SUFFIXES = frozenset({".so", ".pyd", ".pyc", ".pyo", ".pth", ".zip", ".egg", ".whl", ".dll", ".dylib", ".py"})
UNREADABLE = "\0unreadable"  # _resolve: the first candidate exists but is not Python that parses (a symlink, say)
BLOB_CHUNK = 1 << 16
MAX_IMPORT_DEPTH = 50  # repository modules a new conftest.py reaches through imports, checked before giving up
FIXTURE_KEYWORDS = frozenset({"scope", "params", "ids", "name"})  # an imported fixture: autouse only as False


def _new_data_file(repo: Path, commit: str, path: str) -> bool:
    """A new file git counts as binary is added when it is data: not a format Python loads code from, and really
    binary (a NUL byte or not UTF-8). A text file marked binary in .gitattributes is read as text: added unless it
    carries a skip marker."""
    if PurePosixPath(path).suffix.lower() in CODE_SUFFIXES or _mode(repo, commit, path) != "100644":
        return False
    # Read in chunks, so a large fixture costs no more memory than one chunk (review of #43: 64 MiB at once).
    decoder = codecs.getincrementaldecoder("utf-8")()
    keep = max(len(m) for m in SKIP_MARKERS)
    tail = ""
    with subprocess.Popen(["git", "-C", str(repo), "cat-file", "blob", f"{commit}:{path}"], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL) as p:
        assert p.stdout is not None
        try:
            while chunk := p.stdout.read(BLOB_CHUNK):
                if b"\0" in chunk:
                    return True
                try:
                    text = tail + decoder.decode(chunk)
                except UnicodeDecodeError:
                    return True
                if any(m in text for m in SKIP_MARKERS):
                    return False
                tail = text[-keep:]
            try:
                decoder.decode(b"", final=True)
            except UnicodeDecodeError:
                return True
        finally:
            if p.poll() is None:
                p.kill()
    return p.returncode == 0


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


def _merge_base_folders(repo: Path, merge_base: str) -> set[str] | None:
    """Every folder that held a file at the merge-base, each ancestor included, as _folder_key spells it; None when
    the tree cannot be listed."""
    out = _git(repo, "ls-tree", "-r", "--name-only", "-z", merge_base, check=False)
    if out.returncode != 0:
        return None
    folders: set[str] = set()
    for p in out.stdout.split("\0"):
        parent = PurePosixPath(p).parent
        while p and str(parent) != "." and (key := _folder_key(str(parent))) not in folders:
            folders.add(key)
            parent = parent.parent
    return folders


def _folder_key(folder: str) -> str:
    """A folder name as a case-insensitive file system (macOS, Windows) compares it: one Unicode normalization (APFS
    takes NFC and NFD spellings for one name) and no case."""
    return unicodedata.normalize("NFC", folder).casefold()


def _new_directory(folders: set[str] | None, path: str) -> bool:
    """Whether the folder of path held no file at the merge-base (folders: _merge_base_folders), its subfolders
    included, so no test that existed then sits below it. The repository root is never new."""
    folder = str(PurePosixPath(path).parent)
    return folders is not None and folder != "." and _folder_key(folder) not in folders


def _new_dir_conftest(repo: Path, commit: str, path: str) -> bool:
    """Whether a new conftest.py in a new folder (_new_directory) counts as tests added. pytest applies a conftest's
    fixtures, autouse ones included, only to the tests in its folder and below, all of them new; its top-level code
    runs at collection like a new test module's, which is added too. Its hooks reach every test, so it must not be
    able to bind one when pytest imports it: it parses (a symlink does not), has no * import, and the code that runs
    at import binds no pytest_ name (_binds_pytest_name). Function bodies run later, when pytest has registered the
    module's hooks, so what they do is a fixture's business, like a new test's."""
    tree = _parsed_at(repo, commit, path)
    if tree is None:
        return False
    if any(isinstance(n, ast.alias) and n.name == "*" for n in ast.walk(tree)):
        return False
    return not _binds_pytest_name(tree)


def _binds_pytest_name(tree: ast.Module) -> bool:
    """Whether importing the module can bind a pytest_ name in it (pytest registers a hook by its name). Looked at:
    the code that runs at import, which is everything but function and lambda bodies (decorators, defaults, class
    bodies and the bodies of if, try, with and for statements included), for a def or class named pytest_..., an
    import binding or naming a pytest_ module (`import pytest_asyncio`, no hook, included: one rule, not a list), an
    assignment target, or a string starting with pytest_ (`globals()["pytest_..."]`); and anywhere, `global
    pytest_...`, which lets a function bind the module name. A string inside a fixture (`tmp_path / "pytest_cache"`)
    is not looked at."""
    def names(node: ast.AST) -> list[str]:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return [node.name]
        if isinstance(node, ast.alias):
            return [*node.name.split("."), *([node.asname] if node.asname else [])]
        if isinstance(node, ast.ImportFrom):
            return (node.module or "").split(".")
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            return [node.id]
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        return []

    if any(isinstance(n, ast.Global) and any(x.startswith("pytest_") for x in n.names) for n in ast.walk(tree)):
        return True
    todo: list[ast.AST] = [tree]
    while todo:
        node = todo.pop()
        if any(n.startswith("pytest_") for n in names(node)):
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # what a def statement evaluates: decorators, defaults, annotations; not the body
            a = node.args
            todo.extend([*node.decorator_list, *a.defaults, *(d for d in a.kw_defaults if d is not None)])
            todo.extend(x.annotation for x in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg]
                        if x is not None and x.annotation is not None)
            if node.returns is not None:
                todo.append(node.returns)
        elif isinstance(node, ast.Lambda):
            todo.extend([*node.args.defaults, *(d for d in node.args.kw_defaults if d is not None)])
        else:
            todo.extend(ast.iter_child_nodes(node))
    return False


def _imports_only_conftest(repo: Path, merge_base: str, commit: str, path: str) -> bool:
    """Whether a new conftest.py at commit, in a folder that had files at the merge-base, cannot change an existing
    test. Every top-level statement (a module
    docstring aside) is an import; none is a * import or binds a pytest_ name (pytest registers a hook by name). Each
    repository module it imports, and every repository module those import in turn, is inert (_inert: imports and
    plainly decorated defs only, so importing it runs nothing). Each name of `from M import ...` with M in the
    repository is a def bound once in M that is not an autouse fixture or a hook, and a fixture among them registers
    a name the repository did not use at the merge-base (_names_in_repo: it would replace that fixture). An
    `import M` of a module outside the repository (pytest, the standard library) only binds a name, while the
    module of `from M import ...` must be in the repository; `from __future__` is no module. Anything else is
    weakened: pytest_plugins, a name M imports from elsewhere, a symlink."""
    tree = _parsed_at(repo, commit, path)
    if tree is None:
        return False
    seen: set[str] = set()
    fixtures: set[str] = set()
    defined: dict[str, set[int]] = {}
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
            plain = _plain_defs(repo, commit, found, list(node.names))
            if plain is None:
                return False
            fixtures |= plain[0]
            defined.setdefault(found, set()).update(plain[1])
    return not fixtures or not _names_in_repo(repo, merge_base, fixtures, defined)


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
    """The repository files an import statement runs: each module, the __init__.py of the packages above it, and for
    `from M import n` the submodule M.n when it is a file."""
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
    if isinstance(node, ast.ImportFrom):  # `from pkg import name` also loads pkg/name.py when there is one
        for a in node.names:
            if a.name != "*" and (found := _resolve(repo, commit, importer, node.level,
                                                    f"{node.module}.{a.name}" if node.module else a.name)):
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
    imports and defs that evaluate nothing (_def_runs_nothing) but pytest's own decorators with literal arguments
    (_pytest_decorator). This is an allow-list of what an import and a def statement evaluate: anything else, a
    class body or an assignment included, is not inert."""
    if path in seen:
        return True
    if len(seen) >= MAX_IMPORT_DEPTH:
        return False
    seen.add(path)
    tree = _parsed_at(repo, commit, path)
    if tree is None:
        return False
    bound = _bindings(tree)
    lazy = any(isinstance(n, ast.ImportFrom) and n.module == "__future__"
               and any(a.name == "annotations" for a in n.names) for n in tree.body)
    for node in _body(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                continue
            if not all(_inert(repo, commit, m, seen) for m in _imported_modules(repo, commit, path, node)):
                return False
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(_pytest_decorator(d, tree, bound) is None for d in node.decorator_list):
                return False
            if not _def_runs_nothing(node, lazy):
                return False
        else:
            return False
    return True


def _def_runs_nothing(fn: ast.FunctionDef | ast.AsyncFunctionDef, lazy_annotations: bool) -> bool:
    """Whether a def statement evaluates nothing but its decorators: what Python evaluates when it runs a def is its
    decorators, its default values, its annotations (unless `from __future__ import annotations`) and its type
    parameters. Defaults must be literals and annotations plain names (`int`, `list[str]`, `pathlib.Path | None`)."""
    if getattr(fn, "type_params", None):
        return False
    a = fn.args
    for default in [*a.defaults, *(d for d in a.kw_defaults if d is not None)]:
        try:
            ast.literal_eval(default)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            return False
    if lazy_annotations:
        return True
    notes = [x.annotation for x in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg] if x is not None]
    return all(_plain_annotation(n) for n in [*notes, fn.returns] if n is not None)


def _plain_annotation(n: ast.expr) -> bool:
    if isinstance(n, ast.Constant):
        return True
    if isinstance(n, ast.Name):
        return True
    if isinstance(n, ast.Attribute):
        return _plain_annotation(n.value) and not isinstance(n.value, ast.Constant)
    if isinstance(n, ast.Subscript):
        return _plain_annotation(n.value) and _plain_annotation(n.slice)
    if isinstance(n, ast.Tuple):
        return all(_plain_annotation(e) for e in n.elts)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
        return _plain_annotation(n.left) and _plain_annotation(n.right)
    return False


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


def _plain_defs(repo: Path, commit: str, module: str,
                aliases: list[ast.alias]) -> tuple[set[str], set[int]] | None:
    """(the fixture names the imported defs register, the lines of those defs and their decorators in module):
    each imported name must be a def bound once at the top of module with plain fixture decorators only; None when
    one is not (another binding, a class, an autouse fixture, a hookimpl or any other decorator). A fixture is
    registered under the name it is bound to in the conftest (its alias) or its name=; both are counted, and its
    def name too."""
    tree = _parsed_at(repo, commit, module)
    if tree is None:
        return None
    bound = _bindings(tree)
    defs = {d.name: d for d in tree.body if isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef))}
    names: set[str] = set()
    lines: set[int] = set()
    for alias in aliases:
        n = alias.name
        if n not in defs or bound.get(n) != 1:
            return None
        fn = defs[n]
        for d in fn.decorator_list:
            found = _pytest_decorator(d, tree, bound)
            if found is None or found[0] != "fixture":
                return None
            kwargs = found[1]
            if set(kwargs) - FIXTURE_KEYWORDS - {"autouse"} or kwargs.get("autouse", False) is not False:
                return None
            if not isinstance(kwargs.get("name", n), str):
                return None
            names.update({n, alias.asname or n, kwargs.get("name", n)})
        if fn.decorator_list:
            lines.update(range(min(d.lineno for d in fn.decorator_list), fn.lineno + 1))
    return names, lines


def _names_in_repo(repo: Path, merge_base: str, names: set[str], defined: dict[str, set[int]]) -> bool:
    """Whether any of names appears as a word in a text file of the repository at the merge-base, outside the lines
    that define the imported fixtures (defined: path -> lines). Only a fixture with a new name cannot replace one an
    existing test, an existing fixture (in a conftest above, a module a conftest imports) or an ini file's
    usefixtures requests: requests reach a fixture through any of them, so the whole repository is searched. A
    fixture requested only inside an installed plugin is not seen."""
    args = [x for n in sorted(names) for x in ("-e", n)]
    out = _git(repo, "grep", "-I", "-n", "-w", "-F", "-z", *args, merge_base, "--", check=False).stdout
    for line in out.splitlines():
        parts = line.split("\0")
        if len(parts) < 3:
            return True  # unreadable output: count it as a use
        path = parts[0].removeprefix(f"{merge_base}:")
        if not (parts[1].isdigit() and int(parts[1]) in defined.get(path, set())):
            return True
    return False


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
