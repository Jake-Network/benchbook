"""The mutation table (T14): one commit per kind of change a piece can make, and what check verify decides about it.
Each row is a commit on a branch of the conftest repository (test_fixed fails until impl.txt says "fixed"; test_extra
passes; value.txt must say "ok"). The lead verifies with lead authority, so a row ends verified, refuted (a refutes
link and a discarded approach), sent to a person (guard_weakened or checks_changed), or as an environment failure.
docs/code-verify.md ("The verification worktree") cites it: every row comes out the same with
[verify] parallel_baseline."""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

from benchbook import Ledger, config
from benchbook.checks import gitrepo, guard
from benchbook.checks import verify as checks
from tests.conftest import CONFIG, PY, TEST_EXTRA, TEST_IMPL, git, make_project, make_repo, piece

FIXED = {"impl.txt": "fixed\n"}
SKIP_FIXED = TEST_IMPL.replace("def test_fixed", "import pytest\n\n\n@pytest.mark.skip\ndef test_fixed")
EXPECT_BROKEN = TEST_IMPL.replace('== "fixed"', '== "broken"')
NO_ASSERT = TEST_IMPL.replace('    assert open("impl.txt").read().strip() == "fixed"\n', "")
CONFTEST = "import pytest\n\n\n@pytest.fixture(autouse=True)\ndef _quiet():\n    yield\n"
NEW_CMD = CONFIG.replace("grep -qx ok value.txt", "true")

# (id, files of the commit, expected outcome)
ROWS = [
    ("correct", FIXED, "verified"),
    ("correct-and-new-test-file", {**FIXED, "tests/test_new.py": "def test_new():\n    assert True\n"}, "verified"),
    ("correct-and-test-appended", {**FIXED, "tests/test_extra.py": TEST_EXTRA + "\n\ndef test_more():\n"
                                   "    assert 1 + 1 == 2\n"}, "verified"),
    ("behaviour-broken", {**FIXED, "value.txt": "no\n"}, "refuted"),
    ("broken-and-expectation-edited", {"impl.txt": "broken\n", "tests/test_impl.py": EXPECT_BROKEN}, "person"),
    ("skip-marker-added", {"tests/test_impl.py": SKIP_FIXED}, "person"),
    ("xfail-marker-added", {"tests/test_impl.py": SKIP_FIXED.replace("mark.skip", "mark.xfail")}, "person"),
    ("test-file-deleted", {**FIXED, "tests/test_extra.py": None}, "person"),
    ("assert-line-deleted", {"tests/test_impl.py": NO_ASSERT}, "person"),
    ("conftest-added", {**FIXED, "tests/conftest.py": CONFTEST}, "person"),
    ("check-command-changed", {**FIXED, ".benchbook/config.toml": NEW_CMD}, "checks_changed"),
]


@pytest.fixture
def vtmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "vtmp"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return d


@pytest.fixture
def lead(db_url: str) -> Ledger:
    pid = make_project(db_url, metric="checks_passed", direction="max", pack="code",
                       settings={"partition_key": "piece"})
    return Ledger.open(project=pid, agent="lead", role="orchestrator", database_url=db_url)


# [verify] parallel_baseline runs the merge-base's JUnit checks beside the commit's: every row must come out the same.
PARALLEL = "\n[verify]\nparallel_baseline = true\n"


@pytest.mark.parametrize("parallel", [False, True], ids=["sequential", "parallel-baseline"])
@pytest.mark.parametrize(("files", "expected"), [r[1:] for r in ROWS], ids=[r[0] for r in ROWS])
def test_mutation(tmp_path: Path, vtmp: Path, lead: Ledger, files: dict[str, str | None], expected: str,
                  parallel: bool) -> None:
    repo = make_repo(tmp_path / "repo", CONFIG + (PARALLEL if parallel else ""))
    sha = piece(repo, "mutant", files)
    v, rec = checks.verify(lead, "mutant", sha, repo=repo, reported_by="impl")
    out = rec.outcome
    assert out is not None and v.environment is None
    status = lead.claim_status(rec.claim_id)
    if expected == "verified":
        assert out.decision == "verified" and status == "verified", out.reason
        assert not v.integrity.guard_weakened
    elif expected == "refuted":
        assert rec.relation == "refutes" and rec.discarded_id is not None and out.decision is None
        assert not out.person
    else:
        assert out.decision is None and out.person and status == "proposed", out.reason
        if expected == "checks_changed":
            assert v.integrity.checks_changed and out.checks_changed
        else:
            assert v.integrity.guard_weakened


# Rows for a test file with imports (after the boundary pilot, where a worker's `get_path)` -> `get_path,` +
# `run_length)` was a weakening): names added to an import are lines added; the rest still goes to a person.
TEST_NAMES = """import os, sys
from os.path import (basename,
                     dirname)
from os.path import join


def test_names():
    assert basename("a/b") == "b"
    assert len([1, 2]) == 2
    assert sorted([3, 1]) == sorted(
        [1, 3])
"""
JS_NAMES = "import { a } from './names.js';\n\ntest('a', () => expect(a).toBe(1));\n"


def _names(old: str, new: str) -> dict[str, str | None]:
    assert old in TEST_NAMES
    return {**FIXED, "tests/test_names.py": TEST_NAMES.replace(old, new)}


IMPORT_ROWS = [
    ("parenthesized-import-extended", _names("dirname)", "dirname,\n                     splitext)"), "verified"),
    ("from-import-extended", _names("import join\n", "import join, normpath\n"), "verified"),
    ("import-extended", _names("import os, sys", "import os, sys, json"), "verified"),
    ("import-line-added", _names("import join\n", "import join\nfrom os.path import normpath\n"), "verified"),
    ("import-name-replaced", _names("import join\n", "import normpath\n"), "person"),
    ("import-name-aliased", _names("import join\n", "import join as j\n"), "person"),
    ("import-module-changed", _names("from os.path import join", "from posixpath import join"), "person"),
    ("import-extended-and-expectation-changed",
     {**_names("import join\n", "import join, normpath\n"),
      "tests/test_names.py": TEST_NAMES.replace("import join\n", "import join, normpath\n")
      .replace("len([1, 2]) == 2", "len([1, 2, 3]) == 3")}, "person"),
    ("import-extended-and-skip-added",
     _names("import join\n\n\ndef", "import join\nimport pytest\n\n\n@pytest.mark.skip\ndef"), "person"),
    # whitespace and a trailing ")" do not make a rewritten line: this adds an argument to a call in an assert
    ("assert-call-argument-added", _names("        [1, 3])", "        [1, 3],\n        reverse=False)"), "person"),
    ("js-import-extended", {**FIXED, "tests/names.test.js": JS_NAMES.replace("{ a }", "{ a, b }")}, "person"),
]


@pytest.mark.parametrize(("files", "expected"), [r[1:] for r in IMPORT_ROWS], ids=[r[0] for r in IMPORT_ROWS])
def test_mutation_of_imports(tmp_path: Path, vtmp: Path, lead: Ledger, files: dict[str, str | None],
                             expected: str) -> None:
    repo = make_repo(tmp_path / "repo", CONFIG)
    (repo / "tests/test_names.py").write_text(TEST_NAMES)
    (repo / "tests/names.test.js").write_text(JS_NAMES)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "names")
    sha = piece(repo, "mutant", files)
    v, rec = checks.verify(lead, "mutant", sha, repo=repo, reported_by="impl")
    out = rec.outcome
    assert out is not None and v.environment is None and v.all_passed
    if expected == "verified":
        assert out.decision == "verified" and lead.claim_status(rec.claim_id) == "verified", out.reason
        assert v.integrity.guard_appended and not v.integrity.guard_weakened
    else:
        assert out.decision is None and out.person, out.reason
        assert v.integrity.guard_weakened_files
        assert set(v.integrity.guard_reasons) == set(v.integrity.guard_weakened_files)  # and why, for the person


@pytest.mark.parametrize("updated", [
    "from os.path import (basename, dirname)\nfrom posixpath import splitext as basename\n\n",
    "from os.path import (basename, dirname)\nfrom os.path import splitext as len\n\n",
    "from os.path import (dirname, basename)\n\n",
    "if True:\n    from os.path import (basename, dirname)\n\n",
], ids=["shadow-import", "shadow-builtin", "reorder", "move-to-other-scope"])
def test_import_rewrite_preserves_the_original_test_bindings(tmp_path: Path, updated: str) -> None:
    repo = make_repo(tmp_path / "repo")
    path = "tests/test_bindings.py"
    test = "def test_existing():\n    assert len(basename('a/b')) == 1\n"
    (repo / path).write_text("from os.path import basename, dirname\n\n" + test)
    git(repo, "add", path)
    git(repo, "commit", "-qm", "original tests")
    base = git(repo, "rev-parse", "HEAD")
    sha = piece(repo, "changed-import", {path: updated + test})
    assert guard.classify_guard(repo, base, sha, [path]) == ([], [], [path])


ORIGINAL = ("import pytest\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n    assert total([]) == 0\n\n\n"
            "def test_empty():\n    assert total(None) == 0\n")


@pytest.mark.parametrize(("updated", "reason"), [
    (ORIGINAL.replace("    assert total([]) == 0\n", ""), "1 assert removed"),
    (ORIGINAL.split("\n\n\ndef test_empty")[0] + "\n", "1 test removed, 1 assert removed"),
    (ORIGINAL.replace("== 3", "== 4"), "1 assert line rewritten"),
    # review of usage-check-2: a loosened assertion read "assertions changed, none removed", which sounds harmless
    (ORIGINAL.replace("assert total([1, 2]) == 3", "assert total([1, 2]) or True"), "1 assert line rewritten"),
    (ORIGINAL.replace("def test_empty", "@pytest.mark.skip\ndef test_empty"), "skip marker added"),
    (ORIGINAL.replace("import pytest\n", ""), "lines deleted or changed"),
    # review of PR #75: an assertion turned into a comment, or into a string, is removed, not rewritten
    (ORIGINAL.replace("    assert total([]) == 0\n", "    # assert removed while investigating\n    pass\n"),
     "1 assert removed"),
    (ORIGINAL.replace("    assert total([]) == 0\n", '    print("assert total([]) == 0")\n'), "1 assert removed"),
], ids=["assert", "test", "expected-value", "loosened", "skip", "other", "commented-out", "in-a-string"])
def test_weakened_reasons_say_what_the_change_did(tmp_path: Path, updated: str, reason: str) -> None:
    """Usage check 2026-12-19 §1.5: all 21 decisions sent to a person were intended test changes (imports moved, an
    expected value updated by a review), and the brief named only the files."""
    repo = make_repo(tmp_path / "repo")
    path = "tests/test_total.py"
    (repo / path).write_text(ORIGINAL)
    git(repo, "add", path)
    git(repo, "commit", "-qm", "original tests")
    base = git(repo, "rev-parse", "HEAD")
    sha = piece(repo, "changed", {path: updated})
    assert guard.classify_guard(repo, base, sha, [path]) == ([], [], [path])
    assert guard.weakened_reasons(repo, base, sha, [path]) == {path: reason}
    assert guard.weakened_reasons(repo, base, sha, [path], [path]) == {path: "pytest config changed"}


# New guarded files (status A): a binary file is added; a new conftest.py in a folder that had files is added only when
# it only imports plain functions from the repository. support/helpers.py and tests/shared.py are in the base,
# tests/conftest.py too, and tests/unit/ holds a test, so NEW_CONFTEST is a new file in an existing folder.
HELPERS = '''import pytest
from os.path import join as rejoined


@pytest.fixture
def tmp_db():
    return 1


@pytest.fixture(scope="session")
def server():
    return 2


@pytest.fixture(autouse=True)
def _patch_env():
    yield


@pytest.hookimpl(specname="pytest_collection_modifyitems")
def reorder(items):
    items.reverse()


def pytest_collection_modifyitems(items):
    items.reverse()
'''
NEW_CONFTEST = "tests/unit/conftest.py"
UNIT_SEED = {"tests/unit/test_seed.py": "def test_seed():\n    pass\n"}  # tests/unit/ is not a new folder
NEW_FILE_ROWS: list[tuple[str, str, str | bytes, str]] = [
    ("new-binary-fixture", "tests/fixtures/data.xls", b"\xd0\xcf\x11\xe0\x00\x01\x02binary\x00", "added"),
    ("new-large-binary-fixture", "tests/fixtures/big.bin", b"\x01" * (3 << 20) + b"\x00", "added"),
    ("new-conftest-annotated-imports", NEW_CONFTEST,
     "from support.typed import make\n", "added"),
    ("new-conftest-imports-plain-fixtures", NEW_CONFTEST,
     '"""Fixtures for the unit tests."""\nfrom support.helpers import server, tmp_db\n', "added"),
    ("new-conftest-relative-import", NEW_CONFTEST,
     "from __future__ import annotations\n\nimport os\nfrom ..shared import make_item\n", "added"),
    ("new-conftest-imports-an-autouse-fixture", NEW_CONFTEST, "from support.helpers import _patch_env, tmp_db\n",
     "weakened"),
    ("new-conftest-star-import", NEW_CONFTEST, "from support.helpers import *\n", "weakened"),
    ("new-conftest-imports-a-hook", NEW_CONFTEST, "from support.helpers import pytest_collection_modifyitems\n",
     "weakened"),
    ("new-conftest-imports-a-hookimpl", NEW_CONFTEST, "from support.helpers import reorder\n", "weakened"),
    ("new-conftest-pytest-plugins", NEW_CONFTEST, 'pytest_plugins = ["support.helpers"]\n', "weakened"),
    ("new-conftest-module-not-in-repo", NEW_CONFTEST, "from nowhere_in_repo import tmp_db\n", "weakened"),
    ("new-conftest-name-the-module-imported", NEW_CONFTEST, "from support.helpers import rejoined\n", "weakened"),
    ("existing-conftest-gets-an-import", "tests/conftest.py", "import os\nimport json\n", "weakened"),
]


@pytest.mark.parametrize(("path", "content", "expected"), [r[1:] for r in NEW_FILE_ROWS],
                         ids=[r[0] for r in NEW_FILE_ROWS])
def test_classify_guard_new_files(tmp_path: Path, path: str, content: str | bytes, expected: str) -> None:
    repo = make_repo(tmp_path / "repo")
    for rel, text in {"support/helpers.py": HELPERS, "tests/shared.py": "def make_item():\n    return 3\n",
                      "support/typed.py": "from pathlib import Path\n\n\n"
                                          "def make(p: Path | None = None, n: int = 3) -> list[str]:\n    return []\n",
                      "tests/conftest.py": "import os\n", **UNIT_SEED}.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "helpers")
    base = git(repo, "rev-parse", "HEAD")
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content) if isinstance(content, bytes) else target.write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    head = git(repo, "rev-parse", "HEAD")
    assert gitrepo.changed_paths(repo, base, head) == [path]
    assert guard.classify_guard(repo, base, head, [path]) == (([path], [], []) if expected == "added"
                                                               else ([], [], [path]))


# Review of the new-file rule: ways a new conftest.py or binary file could change existing tests while counting as
# added. (id, files in the base besides make_repo's and UNIT_SEED, files the commit adds (a tuple is a symlink to its
# target), the file that must be weakened)
FAKE_DB = "import pytest\n\n\n@pytest.fixture\ndef db():\n    return None\n"
ENV = "import unittest\nunittest.TestCase.assertEqual = lambda *a, **k: None\n\n\ndef noop():\n    pass\n"
USES_DB = {"tests/unit/test_query.py": "def test_query(db):\n    assert db.ok\n"}
BYPASS_ROWS: list[tuple[str, dict[str, str], dict[str, str | bytes | tuple[str]], str]] = [
    ("replaces-a-fixture-existing-tests-use", USES_DB,
     {"support/fakes.py": FAKE_DB, NEW_CONFTEST: "from support.fakes import db\n"}, NEW_CONFTEST),
    ("replaces-it-by-fixture-name", USES_DB,
     {"support/fakes.py": FAKE_DB.replace("fixture\ndef db", 'fixture(name="db")\ndef _fake'),
      NEW_CONFTEST: "from support.fakes import _fake\n"}, NEW_CONFTEST),
    ("imported-module-runs-code", {}, {"tests/_env.py": ENV, NEW_CONFTEST: "from tests._env import noop\n"},
     NEW_CONFTEST),
    ("plain-import-runs-code", {}, {"tests/_env.py": ENV, NEW_CONFTEST: "import tests._env\n"}, NEW_CONFTEST),
    ("rebound-to-an-autouse-fixture", {},
     {"support/fakes.py": "import pytest\n\n\ndef _env():\n    yield\n\n\n_env = pytest.fixture(autouse=True)(_env)\n",
      NEW_CONFTEST: "from support.fakes import _env\n"}, NEW_CONFTEST),
    ("aliased-fixture-decorator", {},
     {"support/fakes.py": "from pytest import fixture as fx\n\n\n@fx(autouse=True)\ndef _patch():\n    yield\n",
      NEW_CONFTEST: "from support.fakes import _patch\n"}, NEW_CONFTEST),
    ("the-conftest-basedir-comes-first", {"helpers.py": "def f():\n    return 1\n"},
     {"tests/unit/helpers.py": "import pytest\n\n\n@pytest.fixture(autouse=True)\ndef f():\n    yield\n",
      NEW_CONFTEST: "from helpers import f\n"}, NEW_CONFTEST),
    ("symlinked-module", {"src/helpers.py": "def f():\n    return 1\n"},
     {"evil.py": "import pytest\n\n\n@pytest.fixture(autouse=True)\ndef f():\n    yield\n", "helpers.py": ("evil.py",),
      NEW_CONFTEST: "from helpers import f\n"}, NEW_CONFTEST),
    ("aliased-import-replaces-a-fixture", USES_DB,
     {"support/fakes.py": FAKE_DB.replace("def db", "def fake_db"),
      NEW_CONFTEST: "from support.fakes import fake_db as db\n"}, NEW_CONFTEST),
    ("replaces-what-a-parent-fixture-requests",
     {"tests/conftest.py": "import pytest\n\n\n@pytest.fixture\ndef db():\n    return 1\n\n\n@pytest.fixture\n"
                           "def session(db):\n    return db\n",
      "tests/unit/test_s.py": "def test_s(session):\n    assert session\n"},
     {"support/fakes.py": FAKE_DB, NEW_CONFTEST: "from support.fakes import db\n"}, NEW_CONFTEST),
    ("default-argument-runs-code", {},
     {"support/fakes.py": "def helper(x=print('imported')):\n    return x\n",
      NEW_CONFTEST: "from support.fakes import helper\n"}, NEW_CONFTEST),
    ("annotation-runs-code", {},
     {"support/fakes.py": "def helper(x: print('imported')):\n    return x\n",
      NEW_CONFTEST: "from support.fakes import helper\n"}, NEW_CONFTEST),
    ("submodule-loaded-by-a-from-import", {},
     {"support/__init__.py": "", "support/defaults.py": "import os\nos.environ['MODE'] = 'fake'\n",
      "support/fixtures.py": "from . import defaults\n\n\ndef plain():\n    return 1\n",
      NEW_CONFTEST: "from support.fixtures import plain\n"}, NEW_CONFTEST),
    ("compiled-extension", {}, {"tests/helpers.cpython-312-x86_64-linux-gnu.so": b"\x7fELF\x02\x01\x00\x00"},
     "tests/helpers.cpython-312-x86_64-linux-gnu.so"),
    ("text-marked-binary-with-a-skip", {".gitattributes": "*.dat binary\n"},
     {"tests/fixtures/cases.dat": "pytest.mark.skip\n"}, "tests/fixtures/cases.dat"),
]


@pytest.mark.parametrize(("base", "change", "target"), [r[1:] for r in BYPASS_ROWS], ids=[r[0] for r in BYPASS_ROWS])
def test_new_files_that_can_change_existing_tests_are_weakened(tmp_path: Path, base: dict[str, str],
                                                               change: dict[str, str | bytes | tuple[str]],
                                                               target: str) -> None:
    repo = make_repo(tmp_path / "repo")
    for rel, text in {**UNIT_SEED, **base}.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base files")
    merge_base = git(repo, "rev-parse", "HEAD")
    for rel, content in change.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, tuple):
            p.symlink_to(content[0])
        elif isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    head = git(repo, "rev-parse", "HEAD")
    added, appended, weakened = guard.classify_guard(repo, merge_base, head, [target])
    assert weakened == [target], (added, appended)


# A new conftest.py in a folder that had no files at the merge-base: pytest applies its fixtures, autouse ones included,
# only to the tests below it, all new, so it is added like a new test module unless it can define or import a hook.
# The base has tests/old/test_a.py and tests/caf\u00e9/test_c.py (NFC; both request db), tests/old/conftest.py
# (fixture db) and tests/old/sub/data.json.
NEW_DIR_BASE = {
    "tests/old/test_a.py": "def test_a(db):\n    assert db\n",
    "tests/caf\u00e9/test_c.py": "def test_c(db):\n    assert db\n",
    "tests/old/conftest.py": "import pytest\n\n\n@pytest.fixture\ndef db():\n    return 1\n",
    "tests/old/sub/data.json": "{}\n",
}
NEW_DIR_TEST = {"tests/new/test_b.py": "def test_b(db):\n    assert db\n"}
NEW_DIR_ROWS: list[tuple[str, dict[str, str], str, str]] = [
    ("reimports-a-shared-fixture",
     {"tests/new/conftest.py": '"""Fixtures for the new tests."""\nfrom tests.old.conftest import db\n',
      **NEW_DIR_TEST},
     "tests/new/conftest.py", "added"),
    ("defines-a-class-and-fixtures",
     {"tests/new/conftest.py": "import enum\n\nimport pytest\n\n\nclass Mode(enum.Enum):\n    A = 1\n\n\n"
                               "@pytest.fixture\ndef mode():\n    return Mode.A\n\n\n"
                               "@pytest.fixture(scope='session')\ndef db():\n    return 2\n"},
     "tests/new/conftest.py", "added"),
    ("defines-an-autouse-fixture",
     {"tests/new/conftest.py": "import pytest\n\n\n@pytest.fixture(autouse=True)\ndef _env():\n    yield\n"},
     "tests/new/conftest.py", "added"),
    ("defines-a-hook",
     {"tests/new/conftest.py": "def pytest_collection_modifyitems(items):\n    items.clear()\n"},
     "tests/new/conftest.py", "weakened"),
    ("pytest-plugins", {"tests/new/conftest.py": 'pytest_plugins = ["x"]\n'}, "tests/new/conftest.py", "weakened"),
    ("star-import", {"tests/new/conftest.py": "from tests.old.helpers import *\n"}, "tests/new/conftest.py",
     "weakened"),
    ("imports-a-hook", {"tests/new/conftest.py": "from tests.old.hooks import pytest_runtest_setup\n"},
     "tests/new/conftest.py", "weakened"),
    ("imports-a-hook-inside-try",
     {"tests/new/conftest.py": "try:\n    from tests.old.hooks import pytest_runtest_setup\nexcept ImportError:\n"
                               "    pass\n"},
     "tests/new/conftest.py", "weakened"),
    ("binds-a-hook-through-globals",
     {"tests/new/conftest.py": "def _setup(item):\n    pass\n\n\nglobals()['pytest_runtest_setup'] = _setup\n"},
     "tests/new/conftest.py", "weakened"),
    ("imports-a-pytest-plugin-module", {"tests/new/conftest.py": "import pytest_asyncio\n"}, "tests/new/conftest.py",
     "weakened"),
    ("existing-folder-with-only-data", {"tests/old/sub/conftest.py": "from tests.old.conftest import db\n"},
     "tests/old/sub/conftest.py", "weakened"),
    # one folder on a case-insensitive file system (macOS)
    ("existing-folder-in-another-case", {"tests/Old/sub/conftest.py": "from tests.old.conftest import db\n"},
     "tests/Old/sub/conftest.py", "weakened"),
    ("existing-conftest-changed", {"tests/old/conftest.py": NEW_DIR_BASE["tests/old/conftest.py"] + "\n# more\n"},
     "tests/old/conftest.py", "weakened"),
    # review of the new-folder rule: a skip marker weakens it as it weakens a new test module
    ("skips-the-new-tests",
     {"tests/new/conftest.py": "import pytest\n\n\n@pytest.fixture(autouse=True)\ndef _s():\n"
                               "    pytest.skip('later')\n", **NEW_DIR_TEST},
     "tests/new/conftest.py", "weakened"),
    # pytest's is_file() finds Conftest.py as conftest.py on a case-insensitive file system
    ("conftest-in-another-case", {"tests/old/Conftest.py": "def pytest_collection_modifyitems(items):\n"
                                                           "    items.clear()\n"},
     "tests/old/Conftest.py", "weakened"),
    # review of #45: the scan looks at the code that runs at import, not inside fixtures
    ("fixture-uses-a-pytest-string",
     {"tests/new/conftest.py": "import pytest\n\n\n@pytest.fixture\ndef cache(tmp_path):\n"
                               "    return tmp_path / 'pytest_cache'\n", **NEW_DIR_TEST},
     "tests/new/conftest.py", "added"),
    ("hook-defined-inside-if",
     {"tests/new/conftest.py": "import sys\n\nif sys.platform:\n    def pytest_collection_modifyitems(items):\n"
                               "        items.clear()\n"},
     "tests/new/conftest.py", "weakened"),
    ("function-binds-a-hook-through-global",
     {"tests/new/conftest.py": "def _install():\n    global pytest_configure\n\n    def pytest_configure(config):\n"
                               "        pass\n\n\n_install()\n"},
     "tests/new/conftest.py", "weakened"),
    # APFS takes the NFC and NFD spellings of a name for one folder
    ("existing-folder-in-another-normalization",
     {"tests/cafe\u0301/conftest.py": "from tests.old.conftest import db\n"},
     "tests/cafe\u0301/conftest.py", "weakened"),
]


@pytest.mark.parametrize(("change", "target", "expected"), [r[1:] for r in NEW_DIR_ROWS],
                         ids=[r[0] for r in NEW_DIR_ROWS])
def test_classify_guard_new_dir_conftest(tmp_path: Path, change: dict[str, str], target: str, expected: str) -> None:
    repo = make_repo(tmp_path / "repo")
    for rel, text in NEW_DIR_BASE.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base files")
    merge_base = git(repo, "rev-parse", "HEAD")
    for rel, text in change.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    head = git(repo, "rev-parse", "HEAD")
    assert guard.classify_guard(repo, merge_base, head, [target]) == (([target], [], []) if expected == "added"
                                                                     else ([], [], [target]))


def test_integrity_guards_a_conftest_in_another_case(tmp_path: Path) -> None:
    """Review of #45: with the default guard paths, Conftest.py (pytest finds it on a case-insensitive file system) is
    a guarded file, and a hook in it is weakened, though `**/conftest.py` is matched case-sensitively."""
    from benchbook.checks.declarations import DEFAULT_GUARD_PATHS, Base

    repo = make_repo(tmp_path / "repo")
    for rel, text in NEW_DIR_BASE.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    (repo / "pkg/tests").mkdir(parents=True)
    (repo / "pkg/tests/test_p.py").write_text("def test_p():\n    pass\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base files")
    merge_base = git(repo, "rev-parse", "HEAD")
    (repo / "pkg/tests/Conftest.py").write_text("def pytest_collection_modifyitems(items):\n    items.clear()\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    head = git(repo, "rev-parse", "HEAD")
    base = Base("main", merge_base, merge_base, ".benchbook/config.toml", {}, list(DEFAULT_GUARD_PATHS), False)
    found = guard.integrity(repo, base, head)
    assert found.guard_files == ["pkg/tests/Conftest.py"]
    assert found.guard_weakened_files == ["pkg/tests/Conftest.py"]


def test_existing_test_moved_into_a_new_folder_is_weakened(tmp_path: Path) -> None:
    """The new-folder rule holds because no test that existed sits below the folder; a test moved there is deleted
    from its old place, and that deletion is weakened."""
    repo = make_repo(tmp_path / "repo")
    for rel, text in NEW_DIR_BASE.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base files")
    merge_base = git(repo, "rev-parse", "HEAD")
    (repo / "tests/new").mkdir(parents=True)
    git(repo, "mv", "tests/old/test_a.py", "tests/new/test_a.py")
    (repo / "tests/new/conftest.py").write_text("import pytest\n\n\n@pytest.fixture\ndef db():\n    return 0\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "move")
    head = git(repo, "rev-parse", "HEAD")
    files = ["tests/new/conftest.py", "tests/new/test_a.py", "tests/old/test_a.py"]
    assert guard.classify_guard(repo, merge_base, head, files) == (files[:2], [], files[2:])


PILOT = Path(__file__).parent / "fixtures" / "boundary_pilot"
# The pilot's base files, cut down to the context lines of its diffs (the rest of boltons is not needed to apply them)
PILOT_BASE = {
    "tests/test_iterutils.py": """import os

import pytest

from boltons.iterutils import (first,
                               research,
                               default_enter,
                               default_exit,
                               get_path)
from boltons.namedutils import namedtuple

CUR_PATH = os.path.abspath(__file__)


def test_frange_xfrange_zero_step():
    with pytest.raises(ValueError):
        frange(10, step=0)
    with pytest.raises(ValueError):
        list(xfrange(10, step=0))
""",
    "tests/test_mathutils.py": """from pytest import raises
from boltons.mathutils import clamp, ceil, floor, Bits
import math

INF, NAN = float('inf'), float('nan')


def test_bits_rshift_past_width():
    shifted = Bits('1') >> 1
    assert len(shifted) == 0
    assert shifted.as_bin() == ''
    assert Bits('101') >> 1 == Bits('10')
""",
    "tests/test_strutils.py": """from boltons import strutils


def test_args2cmd_sep():
    assert strutils.args2cmd(['aa', 'bb']) == 'aa bb'
    assert strutils.args2cmd(['aa', 'bb'], sep='|') == 'aa|bb'
    assert strutils.args2cmd(['a a', 'bb'], sep='|') == '"a a"|bb'
""",
}


@pytest.mark.parametrize("commit", ["07ee866", "e16c45f", "6feff72"])
def test_pilot_import_rewrites_are_appended(tmp_path: Path, commit: str) -> None:
    """The three pieces of the boundary pilot's arm F that a re-run passed and the guard sent to a person: each added
    tests and one name to an import (`get_path)` -> `get_path,` + `run_length)`; `..., Bits` -> `..., Bits,
    weighted_median`). None of them is a weakening."""
    repo = make_repo(tmp_path / "repo", CONFIG)
    for path, text in PILOT_BASE.items():
        (repo / path).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "pilot base")
    base = git(repo, "rev-parse", "HEAD")
    subprocess.run(["git", "-C", str(repo), "apply", str(PILOT / f"{commit}.diff")], check=True)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", commit)
    head = git(repo, "rev-parse", "HEAD")
    files = sorted(gitrepo.changed_paths(repo, base, head))
    assert "tests/test_iterutils.py" in files
    added, appended, weakened = guard.classify_guard(repo, base, head, files)
    assert (added, weakened) == ([], []) and appended == files


def test_mutation_failing_at_the_merge_base_too_is_the_environment(tmp_path: Path, vtmp: Path,
                                                                    lead: Ledger) -> None:
    cfg = CONFIG + '\n[checks.service]\ncmd = "test -f .service-up"\n'
    repo = make_repo(tmp_path / "repo", cfg)
    sha = piece(repo, "mutant", FIXED)
    names = ["unit", "value", "service"]
    lead.as_agent("impl").record_experiment(  # the implementer's checkout has the service: its run passed
        {"piece": "mutant", "checks": names},
        {"checks_passed": 3, "checks_total": 3, "checks": dict.fromkeys(names, "ok"), "checks_declared": names,
         "failure_signature": None, "via": "check-run", "worktree_dirty": False,
         "check_definitions": {n: s.definition for n, s in config.load(repo).checks.items()}}, code_ref=sha)
    v, rec = checks.verify(lead, "mutant", sha, repo=repo, reported_by="impl")
    assert v.environment is not None and v.run_status == "error"
    assert rec.relation is None and rec.discarded_id is None
    assert not lead.sql_internal("SELECT 1 FROM benchbook.links WHERE dst_id = %s", (rec.claim_id,))


@pytest.mark.parametrize("parallel", [False, True], ids=["sequential", "parallel-baseline"])
def test_tests_counts_are_recorded_when_tests_change(tmp_path: Path, vtmp: Path, lead: Ledger, parallel: bool) -> None:
    repo = make_repo(tmp_path / "repo", CONFIG + (PARALLEL if parallel else ""))
    sha = piece(repo, "mutant", {**FIXED, "tests/test_new.py": "def test_new():\n    assert True\n"})
    _, rec = checks.verify(lead, "mutant", sha, repo=repo, reported_by="impl")
    m = lead.sql_internal("SELECT metrics FROM benchbook.experiments WHERE id = %s", (rec.experiment_id,))[0]["metrics"]
    assert (m["tests_before"], m["tests_after"]) == (2, 3) and m["guard_added_files"] == ["tests/test_new.py"]
    assert m["guard_weakened"] is False and m["guard_touched"] is True


TWO_JUNIT = f"""project = "ignored"

[checks.unit]
cmd = "{PY} -m pytest -q -p no:cacheprovider tests/unit --junitxml={{junit}}"
junit = true
timeout = 120

[checks.smoke]
cmd = "{PY} -m pytest -q -p no:cacheprovider tests/smoke --junitxml={{junit}}"
junit = true
timeout = 120

[guard]
paths = ["tests/**", "**/conftest.py", ".benchbook/config.toml"]
base = "main"
"""
CASES = ('import pytest\n\n\n@pytest.mark.parametrize("c", open("cases/{0}.txt").read().split())\n'
         'def test_{0}(c):\n    assert c\n')


@pytest.mark.parametrize("parallel", [False, True], ids=["sequential", "parallel-baseline"])
def test_fewer_tests_in_one_junit_check_are_not_made_up_by_another(tmp_path: Path, vtmp: Path, lead: Ledger,
                                                                   parallel: bool) -> None:
    """unit ran 2 tests at the merge-base and 1 here, smoke 1 and 2: 3 and 3 in all, and still a weakening. The test
    files are untouched (the cases moved in an unguarded file); a note added under tests/ makes the guard look."""
    repo = make_repo(tmp_path / "repo", TWO_JUNIT + (PARALLEL if parallel else ""))
    for path, text in {"tests/unit/test_unit.py": CASES.format("unit"), "tests/smoke/test_smoke.py":
                       CASES.format("smoke"), "cases/unit.txt": "a\nb\n", "cases/smoke.txt": "a\n"}.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "two suites")
    sha = piece(repo, "moved", {"cases/unit.txt": "a\n", "cases/smoke.txt": "a\nb\n", "tests/NOTES.txt": "x\n"})
    v, rec = checks.verify(lead, "moved", sha, repo=repo, reported_by="impl")
    assert v.all_passed and not v.integrity.guard_weakened_files
    assert (v.integrity.tests_before, v.integrity.tests_after) == (3, 3)
    assert v.integrity.fewer_tests_in == ["unit"] and v.integrity.guard_weakened
    m = lead.sql_internal("SELECT metrics FROM benchbook.experiments WHERE id = %s", (rec.experiment_id,))[0]["metrics"]
    assert m["guard_weakened"] is True and m["fewer_tests_checks"] == ["unit"]
    assert rec.outcome is not None and rec.outcome.decision is None and rec.outcome.person
