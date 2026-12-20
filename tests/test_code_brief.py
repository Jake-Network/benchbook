"""The code pack's brief, discarded-approach claims and the "reads that changed a plan" count (PR 2-P0c,
docs/code-verify.md "Discarded approaches"; docs/code-brief.md "The brief", "Reads that changed a plan")."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest

from benchbook import Ledger
from benchbook.checks import gitrepo
from benchbook.checks import verify as checks
from benchbook.checks.attempts import build
from benchbook.checks.failures import DISCARDED_DOMAIN, discarded_hash
from benchbook.code import pieces
from benchbook.core.brief import compile_brief
from benchbook.core.ids import short
from benchbook.core.tokens import estimate_tokens
from benchbook.errors import ValidationFailed
from benchbook.hooks import boundary
from benchbook.packs import load_pack
from benchbook.packs.code.brief import FOOTER, UNCHANGED, rerun_reason, validity
from tests.conftest import make_project
from tests.writer import token_ledger

DOC = Path(__file__).resolve().parent.parent / "docs" / "code-brief.md"
SCRIPT = str(Path(sys.executable).parent / "benchbook")
FILES = ["src/app/modules/media/upload.py", "src/app/modules/media/store.py", "src/app/modules/auth/login.py",
         "tests/test_media.py"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git(root, "config", k, v)
    for f in FILES:
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text(f"# {f}\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "files")
    return root


@pytest.fixture
def code(db_url: str) -> str:
    d = load_pack("code").project_defaults
    return make_project(db_url, metric=d["metric"], direction=d["direction"], pack="code",
                        settings=dict(d["settings"]))


def agent(db_url: str, project: str, name: str, role: str = "worker") -> Ledger:
    return Ledger.open(project=project, agent=name, role=role, database_url=db_url)


def attempt(lg: Ledger, piece: str, *, status: str = "fail", approach: str | None = None, line: str = "a" * 16,
            failed: list[list[str]] | None = None, dirty: bool = False, sha: str = "c" * 40) -> checks.Recorded:
    """One check-run attempt recorded the way the spool processor records it (attempts.build, checks._record)."""
    data: dict[str, Any] = {"piece": piece, "check": "unit", "status": status, "exit_code": 0 if status == "ok" else 1,
                            "duration_ms": 5, "sha": sha, "repo": "/nonexistent/checkout", "dirty": dirty,
                            "changed": 1 if dirty else 0, "failed_tests": failed or [],
                            "last_line_hash": None if status == "ok" else line}
    if approach:
        data["approach"] = approach
    return checks._record(lg, build("check-run", data), None, None)


def claims(lg: Ledger, tag: str = "discarded") -> list[dict[str, Any]]:
    return lg.sql_internal("SELECT c.*, s.status, s.n_support FROM benchbook.claims c JOIN benchbook.v_claim_status s"
                           " ON s.id = c.id WHERE c.project_id = %s AND %s = ANY(c.tags) ORDER BY c.created_at",
                           (lg.project_id, tag))


# ------------------------------------------------------------------------------------------- discarded approaches

def test_one_discarded_claim_per_piece_signature_and_approach(db_url: str, code: str) -> None:
    impl = agent(db_url, code, "impl-a")
    first = attempt(impl, "media-upload", approach="hash-before-put")
    again = attempt(agent(db_url, code, "impl-b"), "media-upload", approach="hash-before-put")  # anyone's
    assert first.discarded_new and not again.discarded_new and again.discarded_id == first.discarded_id
    attempt(impl, "media-upload", approach="retry-loop")  # another approach
    attempt(impl, "media-upload", approach="hash-before-put", line="b" * 16)  # another failure
    attempt(impl, "media-upload")  # no approach named
    attempt(impl, "auth-refresh", approach="hash-before-put")  # another piece
    rows = claims(impl)
    assert len(rows) == 5
    c = rows[0]
    sig = "unit:exit 1:" + "a" * 16
    assert c["kind"] == "observation" and c["tags"] == ["discarded", "piece:media-upload", "approach:hash-before-put"]
    assert c["statement"] == f"Approach hash-before-put on piece media-upload failed: {sig}"
    assert c["n_support"] == 2 and c["status"] == "proposed" and c["author"] == "impl-a"
    assert c["payload"] == {"piece": "media-upload", "signature": sig, "approach": "hash-before-put",
                            "first_attempt": str(first.experiment_id), "commit": "c" * 40}
    assert c["statement_hash"] == discarded_hash("media-upload", sig, "hash-before-put")
    assert DISCARDED_DOMAIN == b"benchbook:discarded\0"  # fixed: changing it splits claims across releases
    links = impl.sql_internal("SELECT src_id, relation FROM benchbook.links WHERE dst_id = %s ORDER BY created_at",
                              (c["id"],))
    assert links == [{"src_id": first.experiment_id, "relation": "supports"},
                     {"src_id": again.experiment_id, "relation": "supports"}]
    unnamed = next(r for r in rows if "approach" not in r["payload"])
    assert unnamed["tags"] == ["discarded", "piece:media-upload"]
    assert unnamed["statement"].startswith("An attempt without a named approach on piece media-upload failed: ")


def test_one_failure_on_many_pieces_is_one_line(db_url: str, code: str) -> None:
    """Field report 2026-12-19 §1.1: 14 pieces' re-runs failed with one signature (the object storage was down) and
    each left a line in "Discarded approaches, do not repeat"."""
    from benchbook.checks import failures

    impl = agent(db_url, code, "impl-a")
    for name in ("n1", "n2", "n3"):  # a person's reason is never grouped
        failures.record_noted(impl, name, "regex-split", "drops the acronym")
    for name, approach in (("r1", "a1"), ("r1", "a2"), ("r2", None)):  # three claims, two pieces
        attempt(impl, name, approach=approach, failed=[["tests/test_r.py::test_r", "KeyError"]])
    for name in ("q1", "q2"):  # two pieces: shown as before
        attempt(impl, name, failed=[["tests/test_q.py::test_q", "AssertionError"]])
    storage = [["tests/test_media_manager.py::test_add_is_idempotent", "ClientError"]]
    for name in ("p1", "p2", "p3", "p4"):
        attempt(impl, name, failed=storage)
    out = compile_brief(impl, None, 4000, log=False)
    section = out.split("## Discarded approaches, do not repeat ", 1)[1].split("\n## ", 1)[0].splitlines()
    assert section[0] == "(8 of 9)"  # 1 line for p1-p4, 2 for q, 3 for r, 3 noted
    assert re.fullmatch(r"- c:[0-9a-f]{8} same failure on 4 pieces, environment suspected: unit:tests/"
                        r"test_media_manager\.py::test_add_is_idempotent:ClientError · p\d, p\d, p\d \(\+1\) · "
                        r"4 claims, ×4, last just now → benchbook check reverify", section[1]), section[1]
    assert sum("same failure" in x for x in section) == 1
    assert sum(" on q" in x for x in section) == 2 and sum(" on r" in x for x in section) == 3
    assert sum("noted: drops the acronym" in x for x in section) == 2
    assert section[-1] == "(+1 more: benchbook search --tags discarded)"


def test_a_failure_on_many_pieces_comes_first_however_old(db_url: str, code: str) -> None:
    """Usage check 2026-12-19 §1.4: a group of 15 pieces (the object storage's 403) failed last before eight newer
    single failures and was left in "+4 more"."""
    impl = agent(db_url, code, "impl-a")
    for name in ("p1", "p2", "p3"):
        attempt(impl, name, failed=[["tests/test_media.py::test_put", "ClientError"]])
    for i in range(9):
        attempt(impl, f"s{i}", failed=[[f"tests/test_s.py::test_{i}", "AssertionError"]])
    out = compile_brief(impl, None, 4000, log=False)
    section = out.split("## Failed re-runs by signature ", 1)[1].split("\n## ", 1)[0].splitlines()
    assert section[0] == "(8 of 10)" and "same failure on 3 pieces" in section[1]
    assert " on s8: " in section[2]  # then the others, newest first
    # usage check §1.7: with no approach named on any shown line it lists failures; one named line restores the title
    attempt(impl, "s9", approach="cache-first", failed=[["tests/test_s.py::test_x", "AssertionError"]])
    assert "## Discarded approaches, do not repeat (8 of 11)" in compile_brief(impl, None, 4000, log=False)


def test_the_title_follows_the_lines_shown(db_url: str, code: str) -> None:
    """Review of PR #75 (P3): three named failures grouped into one "same failure on 3 pieces" line, which names no
    approach, kept the title "Discarded approaches, do not repeat"; so did a named line the budget left out."""
    impl = agent(db_url, code, "impl-a")
    for name in ("g1", "g2", "g3"):
        attempt(impl, name, approach=f"try-{name}", failed=[["tests/test_media.py::test_put", "ClientError"]])
    out = compile_brief(impl, None, 4000, log=False)
    assert "## Failed re-runs by signature (1 of 1)" in out and "same failure on 3 pieces" in out
    named = attempt(impl, "n1", approach="cache-first", failed=[["tests/test_n.py::test_n", "KeyError"]]).discarded_id
    for i in range(3):  # newer, unnamed: listed before the named one
        attempt(impl, f"u{i}", failed=[[f"tests/test_u.py::test_{i}", "KeyError"]])
    full = compile_brief(impl, None, 4000, log=False)
    assert "## Discarded approaches, do not repeat (5 of 5)" in full
    for chars in range(len(full), 0, -10):
        out = compile_brief(impl, None, 4000, log=False, max_chars=chars)
        if short("claim", named) not in out:
            break
    assert "## Failed re-runs by signature (4 of 5)" in out, out


def test_many_failures_of_one_error_group_across_counts(db_url: str, code: str) -> None:
    """Usage check 2026-12-19 §1.3: a shared temporary database dropped under each run failed a different number of
    tests with OperationalError (`+63 more`, `+39 more`, `+40 more`), so every run had its own signature and line."""
    impl = agent(db_url, code, "impl-a")
    for name, n in (("p1", 64), ("p2", 40), ("p3", 41)):
        attempt(impl, name, failed=[[f"tests/test_db.py::test_{i:02d}", "OperationalError"] for i in range(n)])
    for name, n in (("f1", 5), ("f2", 6), ("f3", 7)):  # few failures: their exact signatures still decide
        attempt(impl, name, failed=[[f"tests/test_x.py::test_{i}", "OperationalError"] for i in range(n)])
    attempt(impl, "k1", failed=[[f"tests/test_db.py::test_{i:02d}", "KeyError"] for i in range(30)])  # another type
    out = compile_brief(impl, None, 4000, log=False)
    section = out.split("## Failed re-runs by signature ", 1)[1].split("\n## ", 1)[0].splitlines()
    assert section[0] == "(5 of 5)"
    [line] = [x for x in section if "same failure" in x]
    assert "same failure on 3 pieces, environment suspected: unit:tests/test_db.py::test_00:OperationalError +" in line
    assert " (+2 signatures of the same error) · " in line and "3 claims" in line
    assert line.endswith(" → benchbook check reverify")  # work order 6, W4: what to run once the service is back
    assert sum(" on f" in x for x in section) == 3 and sum(" on k1: " in x for x in section) == 1


@pytest.mark.parametrize("kind", ["AssertionError", "failed", "AssertionFailedError"])
def test_many_assertion_failures_keep_their_exact_signatures(db_url: str, code: str, kind: str) -> None:
    """Review of usage-check-2: three pieces breaking 12 or more tests each with real AssertionErrors in different
    modules were grouped as "environment suspected" and left the red mismatch count. An assertion is the test's own
    verdict, not the environment's, so only other exception types are grouped by type."""
    impl = agent(db_url, code, "impl-a")
    for name, n in (("a1", 12), ("a2", 15), ("a3", 20)):
        attempt(impl, name, failed=[[f"tests/test_{name}.py::test_{i:02d}", kind] for i in range(n)])
    out = compile_brief(impl, None, 4000, log=False)
    assert "same failure on" not in out and sum(f" on a{i}: " in out for i in (1, 2, 3)) == 3


def test_many_failures_of_mixed_types_keep_their_exact_signatures(db_url: str, code: str) -> None:
    """Review of PR #75 (P2): the first failing test in sorted order failed with OperationalError and the 11 others
    with each piece's own assertion failures; grouping by the first test's type made three regressions one
    "environment suspected" line. Only a part whose every test failed with one type (`, all <type>`) is grouped by
    type, and a part recorded before the signature said so keeps its exact text."""
    from benchbook.packs.code.brief import environment_suspected, group_key

    impl = agent(db_url, code, "impl-a")
    for name in ("m1", "m2", "m3"):
        attempt(impl, name, failed=[["tests/test_a.py::test_00", "OperationalError"]]
                + [[f"tests/test_{name}.py::test_{i:02d}", "AssertionError"] for i in range(11)])
    out = compile_brief(impl, None, 4000, log=False)
    assert "same failure on" not in out and sum(f" on m{i}: " in out for i in (1, 2, 3)) == 3
    old = "unit:tests/test_db.py::test_00:OperationalError +40 more #0123abcd"  # recorded before `, all`
    assert group_key(old) == old and not environment_suspected(old)
    new = "unit:tests/test_db.py::test_00:OperationalError +40 more, all OperationalError #0123abcd"
    assert group_key(new) == "unit:* OperationalError, many" and environment_suspected(group_key(new))


def test_a_failure_whose_types_the_signature_lacks_is_not_environment_suspected() -> None:
    """Review of PR #75: a check without junit = true leaves `exit 1:<hash>`, which says nothing of the failure's type,
    so three pieces failing one assertion in it read "environment suspected". Only a timeout or known, non-assertion
    JUnit types are evidence of the environment."""
    from benchbook.packs.code.brief import environment_suspected, group_key

    assert not environment_suspected("unit:exit 1:ab12cd34ef56ab12")
    assert not environment_suspected("tsc:tsc TS2322 src/a.ts")
    assert not environment_suspected("unit:tests.t::test_a:ClientError; lint:exit 1:ab12cd34ef56ab12")
    assert environment_suspected("unit:tests.t::test_a:ClientError") and environment_suspected("unit:timeout")
    assert environment_suspected("unit:tests.t::test_a:ClientError +3 more, all ClientError #0123abcd")
    assert environment_suspected(group_key("unit:tests.t::test_a:OperationalError +40 more, all OperationalError #01"))


def test_a_failure_recorded_before_the_type_marker_is_the_same_failure(db_url: str, code: str) -> None:
    """Review of PR #75: the same 41 OperationalErrors recorded by 0.3.0 (`+40 more #h`) and again after the upgrade
    (`+40 more, all OperationalError #h`) must still be seen before and add to the one discarded claim."""
    from benchbook.checks import failures

    impl = agent(db_url, code, "impl-a")
    failed = [[f"tests/test_db.py::test_{i:02d}", "OperationalError"] for i in range(41)]
    new = attempt(impl, "p0", failed=failed, sha="d" * 40)  # what this version records, to read its signature
    [row] = impl.sql_internal("SELECT metrics FROM benchbook.experiments WHERE id = %s", (new.experiment_id,))
    sig = row["metrics"]["failure_signature"]
    assert ", all OperationalError #" in sig
    old_sig = sig.replace(", all OperationalError #", " #")
    old = impl.record_experiment({"piece": "p1", "checks": ["unit"]}, {
        "checks": {"unit": "fail"}, "checks_total": 1, "checks_passed": 0, "failure_signature": old_sig},
        code_ref="e" * 40)
    claim = failures.record_discarded(impl, old.id, "p1", old_sig, None, "e" * 40)
    assert [p.id for p in failures.earlier(impl, "p1", sig)] == [old.id]
    again = attempt(impl, "p1", failed=failed, sha="f" * 40)
    assert again.discarded_id == claim.id


def test_one_assertion_failing_on_many_pieces_is_not_environment_suspected(db_url: str, code: str) -> None:
    """Review of PR #75 (P2): three pieces failing one test with the same AssertionError were one line "environment
    suspected" and `status` counted them apart from mismatches. They stay grouped, without the suspicion."""
    impl = agent(db_url, code, "impl-a")
    for name in ("a1", "a2", "a3"):
        attempt(impl, name, failed=[["tests/test_shared.py::test_total", "AssertionError"]])
    out = compile_brief(impl, None, 4000, log=False)
    line = _line(out, "same failure on 3 pieces")
    assert "environment suspected" not in line and "same failure on 3 pieces: unit:tests/test_shared.py" in line


@pytest.mark.parametrize("stale", ["one", "all"])
def test_a_grouped_failure_is_marked_by_each_of_its_claims(db_url: str, code: str, repo: Path, stale: str) -> None:
    """External review of PR #74: two pieces failed on the current test file and one on an earlier version; the last
    recorded, the earlier one, gave the whole group "test changed since" and moved it to the end."""
    base = git(repo, "rev-parse", "HEAD")
    _commit(repo, "tests/test_media.py", "v2\n")
    head = git(repo, "rev-parse", "HEAD")
    impl = agent(db_url, code, "impl-a")
    attempt(impl, "q1", sha=head, failed=[["tests/test_q.py::test_q", "AssertionError"]])
    failed = [["tests/test_media.py::test_reupload", "AssertionError"]]
    for name, sha in (("p1", head if stale == "one" else base), ("p2", head if stale == "one" else base),
                      ("p3", base)):
        attempt(impl, name, sha=sha, failed=failed)
    out = compile_brief(impl, None, 4000, log=False, repo=repo)
    section = out.split("## Failed re-runs by signature ", 1)[1].split("\n## ", 1)[0].splitlines()
    assert section[0] == "(2 of 2)"
    if stale == "one":  # still current for two of them: in its place, and the mark says for how many it changed
        assert "same failure on 3 pieces" in section[1] and section[1].endswith(
            " · test changed since for 1 of 3 claims")
        assert " on q1: " in section[2] and "changed since" not in section[2]
    else:  # changed for all: marked as one claim is, and after the current line
        assert " on q1: " in section[1]
        assert "same failure on 3 pieces" in section[2] and section[2].endswith(" · test changed since")


def test_passing_dirty_and_interrupted_runs_leave_no_claim(db_url: str, code: str) -> None:
    impl = agent(db_url, code, "impl-a")
    assert attempt(impl, "media-upload", status="ok").discarded_id is None
    assert attempt(impl, "media-upload", dirty=True).discarded_id is None
    assert attempt(impl, "media-upload", status="interrupted").discarded_id is None
    assert claims(impl) == []


def test_the_pieces_module_tags_are_copied(db_url: str, code: str, repo: Path) -> None:
    impl = agent(db_url, code, "impl-a")
    pieces.start(impl, "media-upload", ["src/app/modules/media/*"], repo, tags=["mod:media"])
    attempt(impl, "media-upload", approach="x")
    [c] = claims(impl)
    assert c["tags"] == ["discarded", "piece:media-upload", "approach:x", "mod:media"]


def test_under_a_token_the_claim_is_the_tokens_agent(db_url: str, code: str) -> None:
    tok = token_ledger(db_url, code, "impl-tok")
    r = attempt(tok, "media-upload", approach="x")
    assert r.discarded_id is not None and r.discarded_error is None
    [c] = claims(agent(db_url, code, "reader"))
    assert c["author"] == "impl-tok"
    [link] = tok.sql_internal("SELECT author FROM benchbook.links WHERE dst_id = %s", (c["id"],))
    assert link["author"] == "impl-tok"


def test_a_claim_that_cannot_be_written_never_loses_the_attempt(db_url: str, code: str,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    from benchbook.checks import failures

    def broken(*a: Any, **k: Any) -> Any:
        raise RuntimeError("database went away")

    monkeypatch.setattr(failures, "record_discarded", broken)
    impl = agent(db_url, code, "impl-a")
    r = attempt(impl, "media-upload")
    assert r.discarded_id is None and r.discarded_error == "RuntimeError: database went away"
    assert impl.sql_internal("SELECT id FROM benchbook.experiments WHERE id = %s", (r.experiment_id,))


# ------------------------------------------------------------------------------------------- the brief

def _verify(db_url: str, code: str, piece: str, sha: str) -> Any:
    """A verified completion of piece at sha: the implementer's claim, a passing re-run by another agent, and a
    person's decision (oracle human, which needs no rerun rule)."""
    impl = agent(db_url, code, "impl-a")
    c = impl.propose_claim("completion", f"{piece} is complete at {sha[:12]}", payload={"piece": piece, "commit": sha},
                           tags=[f"piece:{piece}", f"commit:{sha}"])
    rerun = attempt(agent(db_url, code, "verifier", "harness"), piece, status="ok", sha=sha)
    human = agent(db_url, code, "human", "human")
    human.decide(c.id, "supported", "human", "re-run passed", [rerun.experiment_id])
    human.decide(c.id, "verified", "human", "re-run passed", [rerun.experiment_id])
    return c.id


def _finding(lg: Ledger, text: str, tags: list[str]) -> Any:
    return lg.propose_claim("observation", text, tags=["out-of-scope", *tags]).id


@pytest.fixture
def ledger(db_url: str, code: str, repo: Path) -> dict[str, Any]:
    """Two modules: media (piece media-upload, impl-a) and auth (piece auth-refresh, impl-b)."""
    a, b = agent(db_url, code, "impl-a"), agent(db_url, code, "impl-b")
    ids: dict[str, Any] = {}
    ids["piece_media"] = pieces.start(a, "media-upload", ["src/app/modules/media/upload.py"], repo,
                                      tags=["mod:media"]).task.id
    ids["piece_auth"] = pieces.start(b, "auth-refresh", ["src/app/modules/auth/*"], repo, tags=["mod:auth"]).task.id
    r1 = attempt(a, "media-upload", approach="hash-before-put",
                 failed=[["tests.test_media::test_reupload", "AssertionError"]])
    attempt(b, "media-upload", approach="hash-before-put",
            failed=[["tests.test_media::test_reupload", "AssertionError"]])
    r2 = attempt(a, "media-upload", approach="retry-loop", line="d" * 16)
    r3 = attempt(b, "auth-refresh", approach="lock-free")
    ids.update(d_hash=r1.discarded_id, e_hash=r1.experiment_id, d_retry=r2.discarded_id, e_retry=r2.experiment_id,
               d_auth=r3.discarded_id)
    ids["f_media"] = _finding(a, "The retry loop ignores the timeout. mod:media",
                              ["mod:media", "file:src/app/modules/media/upload.py"])
    ids["f_file"] = _finding(b, "store.py leaks a file handle", ["file:src/app/modules/media/store.py"])
    ids["f_auth"] = _finding(b, "Logout races with token refresh. mod:auth", ["mod:auth"])
    done = _finding(a, "Uploads lack a size limit. mod:media", ["mod:media"])
    agent(db_url, code, "human", "human").decide(done, "refuted", "human", "by design")
    ids["c_media"] = _verify(db_url, code, "media-upload", "e" * 40)
    ids["c_auth"] = _verify(db_url, code, "auth-refresh", "f" * 40)
    return ids


def _now(lg: Ledger) -> datetime:
    t = lg.sql_internal("SELECT now() AS t")[0]["t"]
    assert isinstance(t, datetime)
    return t


def test_the_brief_for_one_module(db_url: str, code: str, ledger: dict[str, Any]) -> None:
    """Pinned on the fixture ledger: the four sections for mod:media and nothing of mod:auth."""
    lg = agent(db_url, code, "impl-c")
    now = _now(lg)
    out = compile_brief(lg, None, 2000, now=now, log=False, tags=["mod:media"])
    s = {k: short("claim" if k[0] in "dfc" else "experiment" if k[0] == "e" else "task", v) for k, v in ledger.items()}
    expected = f"""# benchbook brief · {code} · {now.astimezone(UTC):%Y-%m-%d %H:%MZ}
Goal: Maximise score.
Scope: mod:media

## Last verified commit per piece (1 of 1)
- media-upload at eeeeeeeeeeee ({s['c_media']}, verified just now, checked: person)

## Reported done, not re-run (0 of 0)
- none recorded

## Discarded approaches, do not repeat (2 of 2)
- {s['d_retry']} retry-loop on media-upload: unit:exit 1:{'d' * 16} · first {s['e_retry']} · ×1, last just now
- {s['d_hash']} hash-before-put on media-upload: unit:tests.test_media::test_reupload:AssertionError · first \
{s['e_hash']} · ×2, last just now

## Open out-of-scope findings (1 of 1 in scope, 3 in project)
- {s['f_media']} [no piece] "The retry loop ignores the timeout. mod:media" (src/app/modules/media/upload.py) · just now

## Occupied paths (1 of 1 live pieces)
- {s['piece_media']} media-upload by impl-a, Nm left [mod:media]: src/app/modules/media/upload.py

Details: benchbook get <id> (one record, at most 400 tokens). Name your approach when you run a check (benchbook \
check run <check> --approach NAME, or BENCHBOOK_APPROACH): a failure seen before is named in the run's output.
"""
    assert re.sub(r"\d+m left", "Nm left", out) == expected
    assert estimate_tokens(out) <= 2000
    # a file: prefix adds what lies under it: the finding that names only a file, and the piece holding paths there
    wider = compile_brief(lg, None, 2000, now=now, log=False, tags=["mod:media", "file:src/app/modules/media/"])
    assert "Scope: mod:media, file:src/app/modules/media/" in wider and s["f_file"] in wider
    assert "## Open out-of-scope findings (2 of 2 in scope, 3 in project)" in wider
    auth = compile_brief(lg, None, 2000, now=now, log=False, tags=["mod:auth"])
    assert s["d_auth"] in auth and s["f_auth"] in auth and "auth-refresh at ffffffffffff" in auth
    assert s["d_hash"] not in auth and "media-upload" not in auth


def test_a_scoped_brief_counts_the_projects_open_findings(db_url: str, code: str, ledger: dict[str, Any]) -> None:
    """Field report 2026-12-19 §1.6: `benchbook status` said "findings 78 open out-of-scope" and the brief "Open
    out-of-scope findings (2 of 41)", and neither said what it left out."""
    from benchbook.code.status import counts

    lg = agent(db_url, code, "reader")
    assert counts(lg)["open_findings"] == 3
    scoped = compile_brief(lg, None, 2000, log=False, tags=["mod:auth"])
    assert "## Open out-of-scope findings (1 of 1 in scope, 3 in project)" in scoped
    # the budget cuts the lines, not the counts
    _finding(lg, "Another auth finding. mod:auth", ["mod:auth"])
    full = compile_brief(lg, None, 2000, log=False, tags=["mod:auth"])
    assert "## Open out-of-scope findings (2 of 2 in scope, 4 in project)" in full
    small = next(s for n in range(len(full), 0, -10)
                 if "## Open out-of-scope findings (1 of" in (s := compile_brief(lg, None, 2000, log=False,
                                                                                 tags=["mod:auth"], max_chars=n)))
    assert "## Open out-of-scope findings (1 of 2 in scope, 4 in project)" in small
    # the same counts, or no scope: the title says nothing more
    assert "## Open out-of-scope findings (4 of 4)" in compile_brief(lg, None, 2000, log=False)
    assert "## Open out-of-scope findings (4 of 4)" in compile_brief(
        lg, None, 2000, log=False, tags=["mod:auth", "mod:media", "file:src/app/modules/media/"])


def test_a_finding_line_names_where_it_came_from(db_url: str, code: str) -> None:
    """The piece that reported it, the lead's `finding add`, or neither: a lead reading the brief tells this
    project's work from a report the hook took without a piece."""
    from benchbook.code import findings

    lg = agent(db_url, code, "lead", "orchestrator")
    report = "## Out of scope\n- The export writes dates in local time.\n"
    long_piece = "w5-review-fix-" + "x" * 60
    findings.capture(lg, report, "Out of scope", source={"agent_type": "implementer"}, piece=long_piece)
    findings.record_noted(lg, "The retry loop ignores the timeout.", ["src/app/upload.py"])
    findings.record_noted(lg, "The cache keeps stale entries.", [], piece="pb")
    _finding(lg, "Logout races with token refresh.", [])
    out = compile_brief(lg, None, 2000, log=False)
    lines = out.split("## Open out-of-scope findings", 1)[1].split("\n## ", 1)[0].splitlines()[1:]
    by_text = {line.split('"')[1]: line.split(" ", 2)[2].split(' "')[0] for line in lines}
    assert by_text == {"The export writes dates in local time.": f"[{long_piece[:59]}…]",
                       "The retry loop ignores the timeout.": "[lead]",
                       "The cache keeps stale entries.": "[pb]",  # a piece given to finding add wins
                       "Logout races with token refresh.": "[no piece]"}


def test_without_tags_the_whole_project_and_an_unknown_tag_shows_none(db_url: str, code: str,
                                                                      ledger: dict[str, Any]) -> None:
    lg = agent(db_url, code, "impl-c")
    out = compile_brief(lg, None, 2000, log=False)
    assert "Scope: the whole project (no --tags)" in out
    assert "## Discarded approaches, do not repeat (3 of 3)" in out and "## Open out-of-scope findings (3 of 3)" in out
    assert "## Occupied paths (2 of 2 live pieces)" in out and "## Last verified commit per piece (2 of 2)" in out
    none = compile_brief(lg, None, 2000, log=False, tags=["mod:billing"])
    assert none.count("- none recorded") == 5


def test_a_discarded_approach_stays_when_the_piece_is_verified(db_url: str, code: str, ledger: dict[str, Any]) -> None:
    """docs/code-verify.md: the claim records that the approach failed; a verified commit does not undo that."""
    lg = agent(db_url, code, "reader")
    [row] = lg.sql_internal("SELECT status FROM benchbook.v_claim_status WHERE id = %s", (ledger["d_hash"],))
    assert row["status"] == "proposed"
    out = compile_brief(lg, None, 2000, log=False, tags=["mod:media"])
    assert short("claim", ledger["d_hash"]) in out and "media-upload at eeeeeeeeeeee" in out


def test_the_budget_trims_bottom_up_and_says_what_it_left_out(db_url: str, code: str, repo: Path) -> None:
    impl = agent(db_url, code, "impl-a")
    pieces.start(impl, "media-upload", ["src/app/modules/media/*"], repo, tags=["mod:media"])
    for i in range(30):
        attempt(impl, "media-upload", approach=f"approach-{i}", line=f"{i:016x}")
        _finding(impl, f"finding number {i} about something fairly specific in the media module mod:media",
                 ["mod:media"])
    full = compile_brief(impl, None, 20000, log=False, tags=["mod:media"])
    assert "## Discarded approaches, do not repeat (8 of 30)" in full and "(+22 more: benchbook search" in full
    small = compile_brief(impl, None, 400, log=False, tags=["mod:media"])
    assert estimate_tokens(small) <= 400 * 1.05
    assert small.startswith("# benchbook brief") and "Scope: mod:media" in small and "Details: benchbook get" in small
    assert "## Discarded approaches" in small and "more: benchbook search --tags discarded" in small
    assert "## Occupied paths" not in small  # the last section goes first
    default = compile_brief(impl, None, 2000, log=False, tags=["mod:media"])
    assert estimate_tokens(default) <= 2000 * 1.05
    with pytest.raises(ValidationFailed, match="too small"):
        compile_brief(impl, None, 15, log=False, tags=["mod:media"])
    chars = compile_brief(impl, None, 20000, log=False, tags=["mod:media"], max_chars=1500)
    assert len(chars) <= 1500 and chars.endswith(FOOTER) and "## Last verified commit" in chars
    with pytest.raises(ValidationFailed, match="too small"):  # whichever limit is reached first
        compile_brief(impl, None, 20000, log=False, tags=["mod:media"], max_chars=50)


def test_the_brief_is_logged_and_reachable_from_the_cli_and_mcp(db_url: str, code: str, ledger: dict[str, Any],
                                                                tmp_path: Path) -> None:
    from benchbook.mcp_server import build
    from tests.test_mcp import call

    lg = agent(db_url, code, "impl-c")
    out = lg.brief(tags=["mod:media"])
    assert "Scope: mod:media" in out
    [log] = lg.sql_internal("SELECT agent_id, tokens_est FROM benchbook.brief_log WHERE project_id = %s", (code,))
    assert log == {"agent_id": "impl-c", "tokens_est": estimate_tokens(out)}
    env = {"BENCHBOOK_DATABASE_URL": db_url, "XDG_STATE_HOME": str(tmp_path / "state"), "PATH": "/usr/bin:/bin"}
    p = subprocess.run([SCRIPT, "--project", code, "--agent", "impl-c", "brief", "--tags", "mod:auth"],
                       capture_output=True, text=True, env=env, cwd=tmp_path, timeout=120)
    assert p.returncode == 0, p.stderr
    assert "Scope: mod:auth" in p.stdout and "auth-refresh" in p.stdout and "media-upload" not in p.stdout
    b = call(build(code, "worker"), "benchbook_brief", agent="impl-c", tags=["mod:media"])
    assert "Scope: mod:media" in b and "auth-refresh" not in b


def test_other_packs_refuse_tags_and_keep_their_brief(db_url: str, lead: Ledger) -> None:
    before = lead.brief()
    assert before.startswith(f"# benchbook brief · {lead.project_id} · ") and "benchbook_check_tried" in before
    with pytest.raises(ValidationFailed, match="does not read tags"):
        lead.brief(tags=["mod:media"])
    ml = Ledger.open(project=make_project(db_url, metric="val_bpb", direction="min", pack="ml-research"),
                     agent="gpu-1", database_url=db_url)
    with pytest.raises(ValidationFailed, match="ml-research pack's brief does not read tags"):
        ml.brief(tags=["mod:media"])


# ------------------------------------------------------------------------------------------- reads that changed a plan

def _plan_query() -> str:
    section = DOC.read_text(encoding="utf-8").split("## Reads that changed a plan", 1)[1].split("\n## ", 1)[0]
    [query] = re.findall(r"```sql\n(.*?)```", section, re.S)
    return query


def test_reads_that_changed_a_plan(db_url: str, code: str, ledger: dict[str, Any]) -> None:
    lead = agent(db_url, code, "lead", "orchestrator")
    written = _now(lead)
    late = _finding(lead, "Found after the plan was written. mod:media", ["mod:media"])
    note = lead.propose_claim("note", "an unrelated note").id
    plan = f"""# Plan for media
- Do not repeat {short('claim', ledger['d_hash'])} (hash-before-put failed); try streaming instead.
- Fix {short('claim', ledger['f_media'])} first. Builds on {short('claim', ledger['c_media'])}.
- See also {short('claim', late)}, {short('claim', note)} and c:00000000, and {short('claim', ledger['d_hash'])} again.
"""
    ids = sorted(set(re.findall(r"\bc:[0-9a-f]{8}\b", plan)))  # the doc's grep
    values = ", ".join(f"('{i}')" for i in ids)
    query = re.sub(r"VALUES \(.*?\)\)", f"VALUES {values})", _plan_query(), count=1)
    query = query.replace("<plan written>", written.isoformat())
    [row] = lead.sql(query)["rows"]
    assert row == {"cited": 6, "in_ledger": 5, "discarded_approaches": 1, "findings": 2, "verified_commits": 1,
                   "reads_that_changed_the_plan": 3}


# ------------------------------------------------------------------------------------- scope by changed paths (T06)

@pytest.mark.parametrize(("paths", "limit", "want"), [
    (["media/a.py", "media/sub/b.py", "x.py"], 20, ["media/", "x.py"]),
    (["a/b/c.py", "a/d/e.py"], 1, ["a/"]),
    ([f"d{i}/f.py" for i in range(25)], 20, [""]),
    ([], 20, []),
])
def test_path_prefixes(paths: list[str], limit: int, want: list[str]) -> None:
    assert gitrepo.path_prefixes(paths, limit) == want


def test_here_scope_uses_dirty_paths_on_a_new_branch_at_the_base_tip(tmp_path: Path) -> None:
    from benchbook.packs.code.brief import changed_scope
    from tests.conftest import make_repo

    repo = make_repo(tmp_path / "repo")
    git(repo, "branch", "-m", "release/main")
    git(repo, "update-ref", "refs/remotes/origin/release/main", "HEAD")
    (repo / "tests" / "test_new.py").touch()
    assert changed_scope(repo, "origin/release/main") == []

    git(repo, "switch", "-qc", "main")
    assert changed_scope(repo, "origin/release/main") == ["file:tests/", "piece:main"]


def test_here_scope_keeps_both_sides_of_a_non_ascii_rename(tmp_path: Path) -> None:
    from benchbook.packs.code.brief import changed_scope
    from tests.conftest import make_repo

    repo = make_repo(tmp_path / "repo")
    git(repo, "config", "core.quotePath", "true")
    (repo / "이전").mkdir()
    (repo / "이전" / "파일.py").touch()
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "add previous path")
    git(repo, "switch", "-qc", "feature")

    (repo / "미디어").mkdir()
    git(repo, "mv", "이전/파일.py", "미디어/편집.py")
    (repo / "새파일.py").touch()
    want = ["file:미디어/", "file:새파일.py", "file:이전/", "piece:feature"]
    assert changed_scope(repo) == want

    git(repo, "commit", "-qm", "rename path")
    assert changed_scope(repo) == want


def test_here_scope_finds_a_discarded_approach_without_piece_start(tmp_path: Path, db_url: str, code: str) -> None:
    from benchbook.packs.code.brief import changed_scope
    from tests.conftest import make_repo
    from tests.conftest import piece as commit_piece

    r = make_repo(tmp_path / "r", 'project = "x"\n[checks.value]\ncmd = "test ! -e media/broken && test ! -e '
                  'other/broken"\n[guard]\nbase = "main"\n')
    lead = agent(db_url, code, "lead", "orchestrator")
    media = commit_piece(r, "feature", {"media/broken": "x\n"})
    other = commit_piece(r, "elsewhere", {"other/broken": "x\n"})
    checks.verify(lead, "pm-1", media, repo=r, reported_by="impl")  # no piece start: no task, no mod: tag
    checks.verify(lead, "pm-2", other, repo=r, reported_by="impl")
    assert changed_scope(r) == []  # on main
    git(r, "checkout", "-q", "feature")
    scope = changed_scope(r)
    assert scope == ["file:media/", "piece:feature"]
    out = compile_brief(lead, None, 2000, tags=scope)
    assert "pm-1" in out and "pm-2" not in out
    [claim] = lead.sql_internal("SELECT tags, payload FROM benchbook.claims WHERE project_id = %s"
                                " AND 'discarded' = ANY(tags) AND payload ->> 'piece' = 'pm-1'", (code,))
    assert "file:media/" in claim["tags"] and claim["payload"]["paths"] == ["media/"]
    (r / "other").mkdir()
    (r / "other" / "new.py").write_text("x\n")  # an untracked file joins the scope
    assert changed_scope(r)[:2] == ["file:media/", "file:other/"]


def test_here_scope_leaves_out_untracked_root_files_of_kinds_nothing_tracks(tmp_path: Path) -> None:
    """Field report 2026-12-19 §2.4: the Scope line held TWEE_..._20261216.docx and assetization-install.zip, files a
    person had dropped in the repository's root."""
    from benchbook.packs.code.brief import changed_scope
    from tests.conftest import make_repo

    repo = make_repo(tmp_path / "repo")
    git(repo, "switch", "-qc", "feature")
    (repo / "media").mkdir()
    (repo / "media" / "upload.py").write_text("x\n")
    git(repo, "add", "media/upload.py")
    git(repo, "commit", "-qm", "media")
    for name in ("TWEE_마스터DB_용량산정_확인요청_20261216.docx", "assetization-install.zip", "notes"):
        (repo / name).write_text("x\n")
    assert changed_scope(repo) == ["file:media/", "piece:feature"]
    # new work not added yet still counts: in a directory, or at the root when the repository tracks its kind
    (repo / "other").mkdir()
    (repo / "other" / "report.docx").write_text("x\n")
    (repo / "tool.py").write_text("x\n")
    tracked = git(repo, "ls-files")
    assert ".py" in tracked and ".docx" not in tracked
    assert changed_scope(repo) == ["file:media/", "file:other/", "file:tool.py", "piece:feature"]


# ------------------------------------------------------------------------------------ the brief's five properties (T10)

def test_brief_excludes_a_verification_whose_evidence_was_invalidated(db_url: str, code: str) -> None:
    old_commit, new_commit = "a" * 40, "b" * 40
    old = _verify(db_url, code, "media", old_commit)
    newest = _verify(db_url, code, "media", new_commit)
    human = agent(db_url, code, "human", "human")
    assert short("claim", newest) in compile_brief(human, None)

    [rerun] = human.sql_internal("SELECT id FROM benchbook.experiments_valid WHERE project_id = %s AND code_ref = %s",
                                 (code, new_commit))
    human.decide(rerun["id"], "invalidated", "human", "re-run used an incomplete fixture")

    out = compile_brief(human, None)
    assert short("claim", newest) not in out
    assert short("claim", old) in out


def _commit(repo: Path, path: str, text: str) -> None:
    (repo / path).write_text(text)
    git(repo, "commit", "-qam", f"change {path}")


@pytest.fixture
def changed(db_url: str, code: str, repo: Path) -> dict[str, Any]:
    """Three pieces verified at the repo's first commit (one at a commit the checkout lacks), two discarded approaches
    recorded there; then media's path changes in two commits and the test one approach failed on in a third."""
    base = git(repo, "rev-parse", "HEAD")
    a, b = agent(db_url, code, "impl-a"), agent(db_url, code, "impl-b")
    pieces.start(a, "media-upload", ["src/app/modules/media/upload.py"], repo, tags=["mod:media"])
    pieces.start(b, "auth-refresh", ["src/app/modules/auth/*"], repo, tags=["mod:auth"])
    pieces.start(agent(db_url, code, "impl-c"), "old-import", ["src/app/modules/media/store.py"], repo)
    ids = {"c_media": _verify(db_url, code, "media-upload", base),
           "c_auth": _verify(db_url, code, "auth-refresh", base),
           "c_old": _verify(db_url, code, "old-import", "9" * 40)}
    ids["d_keep"] = attempt(a, "media-upload", approach="retry-loop", sha=base,
                            failed=[["tests/test_store.py::test_put", "AssertionError"]]).discarded_id
    ids["d_stale"] = attempt(a, "media-upload", approach="hash-before-put", sha=base,
                             failed=[["tests.test_media::test_reupload", "AssertionError"]]).discarded_id
    _commit(repo, "src/app/modules/media/upload.py", "v2\n")
    _commit(repo, "src/app/modules/media/upload.py", "v3\n")
    _commit(repo, "tests/test_media.py", "v2\n")
    return {**ids, "base": base}


def _line(out: str, needle: str) -> str:
    [line] = [x for x in out.splitlines() if needle in x]
    return line


def test_only_the_piece_changed_since_its_check_is_marked(db_url: str, code: str, repo: Path,
                                                          changed: dict[str, Any]) -> None:
    lg = agent(db_url, code, "reader")
    plain = compile_brief(lg, None, 2000, log=False)
    assert "changed since" not in plain and "not in this checkout" not in plain  # no repo: no marks
    out = compile_brief(lg, None, 2000, log=False, repo=repo)
    base = changed["base"][:12]
    assert _line(out, f"media-upload at {base}").endswith("checked: person) · changed since (2 commits)")
    # unchanged: said so, since the third boundary pilot's lead read no mark as "HEAD moved, so it no longer applies"
    assert _line(out, f"auth-refresh at {base}").endswith("checked: person) · applies at HEAD")
    assert _line(out, "old-import at 999999999999").endswith(" · commit not in this checkout")
    discarded = out.split("## Discarded approaches", 1)[1].split("\n## ", 1)[0].splitlines()[1:3]
    assert short("claim", changed["d_keep"]) in discarded[0] and not discarded[0].endswith("since")
    assert short("claim", changed["d_stale"]) in discarded[1] and discarded[1].endswith(" · test changed since")
    git(repo, "checkout", "-q", changed["base"])  # the same ledger at the checked commit: nothing changed
    assert "changed since" not in compile_brief(lg, None, 2000, log=False, repo=repo)


def test_the_same_ledger_and_head_give_the_same_text(db_url: str, code: str, repo: Path,
                                                     changed: dict[str, Any]) -> None:
    lg = agent(db_url, code, "reader")
    now = _now(lg)
    first = compile_brief(lg, None, 1500, now=now, log=False, repo=repo, max_chars=6000)
    assert first == compile_brief(lg, None, 1500, now=now, log=False, repo=repo, max_chars=6000)
    assert "changed since (2 commits)" in first


def test_a_piece_not_merged_into_head_is_not_changed_since(db_url: str, code: str, repo: Path) -> None:
    """PR #4 issue 2: read from the base (or the lead's branch before the merge), a piece's commit is not in HEAD's
    history, so its paths differ though no commit changed them after it (rev-list counts 0)."""
    base = git(repo, "rev-parse", "HEAD")
    a = agent(db_url, code, "impl-a")
    pieces.start(a, "media-upload", ["src/app/modules/media/upload.py"], repo, tags=["mod:media"])
    git(repo, "checkout", "-qb", "media-upload")
    (repo / "src/app/modules/media/upload.py").write_text("v2\n")
    (repo / "tests/test_media.py").write_text("v2\n")
    git(repo, "commit", "-qam", "media")
    tip = git(repo, "rev-parse", "HEAD")
    _verify(db_url, code, "media-upload", tip)
    attempt(a, "media-upload", approach="retry-loop", sha=base,
            failed=[["tests/test_store.py::test_put", "AssertionError"]])
    attempt(a, "media-upload", approach="hash-before-put", sha=tip,
            failed=[["tests/test_media.py::test_reupload", "AssertionError"]])
    git(repo, "checkout", "-q", "main")
    lg = agent(db_url, code, "reader")
    now = _now(lg)

    def discarded(out: str) -> list[str]:
        return out.split("## Discarded approaches", 1)[1].split("\n## ", 1)[0].splitlines()[1:]

    out = compile_brief(lg, None, 2000, now=now, log=False, repo=repo)
    assert _line(out, f"media-upload at {tip[:12]}").endswith(" · not merged into this branch")
    assert "changed since" not in out
    assert discarded(out) == discarded(compile_brief(lg, None, 2000, now=now, log=False))  # no mark, same order
    git(repo, "merge", "-q", "--ff-only", "media-upload")
    _commit(repo, "src/app/modules/media/upload.py", "v3\n")
    out = compile_brief(lg, None, 2000, now=now, log=False, repo=repo)
    assert _line(out, f"media-upload at {tip[:12]}").endswith(" · changed since (1 commit)")


def _cherry_picked(db_url: str, code: str, repo: Path) -> tuple[Ledger, str, str, str]:
    """media-upload verified on its branch and cherry-picked onto main, then changed there once; auth-refresh verified
    and never merged; undecided completions at the picked commit (picked), the unmerged one (unmerged) and main's
    first commit (ancestor). The reader's ledger, the picked, unmerged and first commit."""
    base = git(repo, "rev-parse", "HEAD")
    a = agent(db_url, code, "impl-a")
    pieces.start(a, "media-upload", ["src/app/modules/media/upload.py"], repo, tags=["mod:media"])
    pieces.start(a, "auth-refresh", ["src/app/modules/auth/login.py"], repo, tags=["mod:auth"])
    git(repo, "checkout", "-qb", "media-upload")
    _commit(repo, "src/app/modules/media/upload.py", "v2\n")
    _commit(repo, "tests/test_media.py", "v2\n")
    tip = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-qb", "auth-refresh", "main")
    _commit(repo, "src/app/modules/auth/login.py", "v2\n")
    other = git(repo, "rev-parse", "HEAD")  # never merged
    git(repo, "checkout", "-q", "main")
    _commit(repo, "src/app/modules/media/store.py", "v2\n")  # main moved, so the picks are new commits
    git(repo, "cherry-pick", f"{base}..{tip}")
    _commit(repo, "src/app/modules/media/upload.py", "v3\n")
    _verify(db_url, code, "media-upload", tip)
    _verify(db_url, code, "auth-refresh", other)
    for piece, sha in (("picked", tip), ("unmerged", other), ("ancestor", base)):
        a.propose_claim("completion", f"{piece} is complete", payload={"piece": piece, "commit": sha},
                        tags=[f"piece:{piece}"])
    return agent(db_url, code, "reader"), tip, other, base


def test_a_cherry_picked_piece_reads_merged(db_url: str, code: str, repo: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """Field report 2026-12-19 §1.5: five of seven verified pieces, cherry-picked onto the integration branch, read
    `not merged into this branch` (`git cherry HEAD <sha>` answered "-" for them), and so did nothing on the lines of
    undecided completions merged that way."""
    from benchbook.packs.code import brief as code_brief

    lg, tip, other, base = _cherry_picked(db_url, code, repo)
    now = _now(lg)
    out = compile_brief(lg, None, 2000, now=now, log=False, repo=repo)
    assert _line(out, f"media-upload at {tip[:12]}").endswith(" · merged (cherry-pick), changed since (1 commit)")
    assert _line(out, f"auth-refresh at {other[:12]}").endswith(" · not merged into this branch")
    # a completion never re-run stays listed, merged or not (review of usage-check-2: a stuck spool reads so)
    assert _line(out, f"picked at {tip[:12]}").endswith("checked: none) · merged (cherry-pick)")
    assert _line(out, f"unmerged at {other[:12]}").endswith("checked: none)")
    assert _line(out, f"ancestor at {base[:12]}").endswith("checked: none) · merged into HEAD")
    assert "merged without a decision" not in out
    # the patch comparisons share one time limit: past it a verified line keeps what HEAD's history says
    monkeypatch.setattr(code_brief, "PATCH_TIMEOUT", 0.0)
    out = compile_brief(lg, None, 2000, now=now, log=False, repo=repo)
    assert _line(out, f"media-upload at {tip[:12]}").endswith(" · not merged into this branch")
    assert _line(out, f"auth-refresh at {other[:12]}").endswith(" · not merged into this branch")
    assert _line(out, f"picked at {tip[:12]}").endswith("checked: none)")


def test_a_patch_that_differs_only_in_whitespace_is_not_a_cherry_pick(db_url: str, code: str, repo: Path) -> None:
    """External review of PR #74: from one base a piece changed `value = "a b"` and main `value = "ab"`; git's patch
    ids ignore whitespace, so both the verified and the undecided completion read `merged (cherry-pick)`."""
    a = agent(db_url, code, "impl-a")
    pieces.start(a, "media-upload", ["src/app/modules/media/upload.py"], repo, tags=["mod:media"])
    git(repo, "checkout", "-qb", "media-upload")
    _commit(repo, "src/app/modules/media/upload.py", 'value = "a b"\n')
    tip = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    _commit(repo, "src/app/modules/media/upload.py", 'value = "ab"\n')
    assert git(repo, "cherry", "HEAD", tip).startswith("- ")  # git itself calls it the same patch
    _verify(db_url, code, "media-upload", tip)
    a.propose_claim("completion", "spaced is complete", payload={"piece": "spaced", "commit": tip},
                    tags=["piece:spaced"])
    out = compile_brief(agent(db_url, code, "reader"), None, 2000, log=False, repo=repo)
    assert _line(out, f"media-upload at {tip[:12]}").endswith(" · not merged into this branch")
    assert _line(out, f"spaced at {tip[:12]}").endswith("checked: none)")


def test_slow_git_calls_before_a_patch_comparison_leave_it_its_time(db_url: str, code: str, repo: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of the cherry-pick marks: the patch comparisons' 2 s ran from the start of the brief's git calls, so on a
    slow checkout (/mnt/c) the validity calls before them used it up and a cherry-picked piece got no mark."""
    from types import SimpleNamespace

    from benchbook.packs.code import brief as code_brief

    lg, tip, _, _ = _cherry_picked(db_url, code, repo)
    clock = [0.0]
    monkeypatch.setattr(code_brief, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    git_ok = code_brief._git_ok

    def slow(*args: str) -> int | None:  # each of the other git calls takes a second
        clock[0] += 1.0
        return git_ok(*args)

    monkeypatch.setattr(code_brief, "_git_ok", slow)
    out = compile_brief(lg, None, 2000, log=False, repo=repo)
    assert _line(out, f"media-upload at {tip[:12]}").endswith(" · merged (cherry-pick), changed since (1 commit)")
    assert _line(out, f"picked at {tip[:12]}").endswith("checked: none) · merged (cherry-pick)")


def _merge_no_ff(repo: Path, branch: str, path: str) -> str:
    """A commit on a new branch from main, merged into main with a merge commit; the branch's commit."""
    git(repo, "checkout", "-qb", branch, "main")
    _commit(repo, path, f"{branch}\n")
    sha = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", f"merge {branch}", branch)
    return sha


def _rerun(db_url: str, code: str, piece: str, sha: str, *, status: str = "ok", weakened: bool = False) -> UUID:
    """A completion of piece at sha with one re-run linked to it (a refuting one when it failed)."""
    claim = agent(db_url, code, "impl-a").propose_claim(
        "completion", f"{piece} is complete", payload={"piece": piece, "commit": sha}, tags=[f"piece:{piece}"]).id
    verifier = agent(db_url, code, "verifier", "harness")
    if weakened:  # a pass whose commit weakened a test: a person decides it
        run = verifier.record_experiment({"piece": piece, "checks": ["unit"]}, {
            "checks": {"unit": "ok"}, "checks_total": 1, "checks_passed": 1, "guard_weakened": True,
            "guard_weakened_files": ["tests/test_media.py"]}, code_ref=sha).id
    else:
        run = attempt(verifier, piece, status=status, sha=sha).experiment_id
    verifier.link(run, "supports" if status == "ok" else "refutes", claim)
    return claim


def test_merged_undecided_completions_are_counted_not_listed(db_url: str, code: str, repo: Path) -> None:
    """Usage check 2026-12-19 §1.1: all eight lines of a field brief's "Re-run, not decided" were merged pieces
    nobody would decide. Only a pass that decided nothing, merged into HEAD, is a count; reviews of usage-check-2: a
    failed or weakened commit merged without a decision still needs a person, and a commit on HEAD's own line is the
    branch's work (workers committing on the lead's branch, the piece's worktree), not a merge."""
    merged = _merge_no_ff(repo, "merged-piece", "src/app/modules/media/upload.py")
    weak = _merge_no_ff(repo, "weak-piece", "src/app/modules/media/store.py")
    git(repo, "checkout", "-qb", "side", "main")
    _commit(repo, "src/app/modules/auth/login.py", "v2\n")
    unmerged = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    _commit(repo, "src/app/modules/auth/login.py", "on main\n")
    own = git(repo, "rev-parse", "HEAD")
    _commit(repo, "src/app/modules/auth/login.py", "later on main\n")  # own is HEAD's own line, not HEAD itself
    ids = {"merged": _rerun(db_url, code, "merged-piece", merged),
           "failed": _rerun(db_url, code, "failed-piece", merged, status="fail"),
           "weak": _rerun(db_url, code, "weak-piece", weak, weakened=True),
           "open": _rerun(db_url, code, "open-piece", unmerged),
           "own": _rerun(db_url, code, "own-piece", own)}
    lg = agent(db_url, code, "reader")
    out = compile_brief(lg, None, 2000, log=False, repo=repo)
    rerun = out.split("\n## Re-run, not decided ")[1].split("\n## ")[0]
    assert rerun.startswith("(4 of 4)\n") and rerun.endswith("\n(1 merged without a decision)\n")
    assert short("claim", ids["merged"]) not in out
    assert _line(out, short("claim", ids["failed"])).endswith(": failed (unit)) · merged into HEAD")
    assert _line(out, short("claim", ids["weak"])).endswith(
        ": passed, needs review (tests weakened: tests/test_media.py)) · merged into HEAD")
    assert _line(out, short("claim", ids["own"])).endswith(" · merged into HEAD")
    assert _line(out, short("claim", ids["open"])).endswith(")")
    out = compile_brief(lg, None, 2000, log=False)
    assert "## Re-run, not decided (5 of 5)" in out and "merged without a decision" not in out
    # benchbook status counts by the same rule (MergedPasses), so the two cannot disagree
    from benchbook.code.status import merged_undecided

    assert merged_undecided(lg, repo) == {"rerun_undecided": 1}


def test_a_merged_completion_with_a_refuting_rerun_stays_listed(db_url: str, code: str, repo: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of PR #75 (P2): the automatic re-run refuted a completion, then the worker's own check run at the same
    commit passed, linked to nothing; the newest run read as a pass and the merged completion was folded although its
    claim had one refutation and no support. And when git gave HEAD's history but not its first-parent line, HEAD
    itself was folded."""
    from benchbook.code.status import merged_undecided
    from benchbook.packs.code import brief as brief_mod

    merged = _merge_no_ff(repo, "merged-piece", "src/app/modules/media/upload.py")
    refuted = _rerun(db_url, code, "refuted-piece", merged, status="fail")
    attempt(agent(db_url, code, "impl-a"), "refuted-piece", status="ok", sha=merged)  # the worker's pass, unlinked
    lg = agent(db_url, code, "reader")
    out = compile_brief(lg, None, 2000, log=False, repo=repo)
    assert "merged without a decision" not in out
    assert _line(out, short("claim", refuted)).endswith(" · merged into HEAD")
    head = git(repo, "rev-parse", "HEAD")
    passed = _rerun(db_url, code, "head-piece", head)
    monkeypatch.setattr(brief_mod, "first_parents", lambda repo: None)  # the first-parent call timed out
    out = compile_brief(lg, None, 2000, log=False, repo=repo)
    assert "merged without a decision" not in out and short("claim", passed) in out
    assert merged_undecided(lg, repo) == {"rerun_undecided": 0}
def test_a_findings_file_change_is_counted_whatever_the_commit_order(repo: Path) -> None:
    """Review of PR #75 (P3): `rev-list --since` stops at the first commit dated before the cutoff, so a commit that
    changed the finding's file after it, under a child committed with an earlier date (a rebase, a clock step), was
    not counted."""
    from benchbook.packs.code.brief import changed_after

    cutoff = datetime.now(UTC) + timedelta(days=1)  # after the fixture's own commits

    def commit_at(path: str, text: str, at: datetime) -> None:
        (repo / path).write_text(text)
        subprocess.run(["git", "commit", "-qam", f"change {path}"], cwd=repo, check=True,
                       env={**os.environ, "GIT_COMMITTER_DATE": at.isoformat(), "GIT_AUTHOR_DATE": at.isoformat()})

    commit_at("src/app/modules/media/upload.py", "after the finding\n", cutoff + timedelta(hours=2))
    commit_at("src/app/modules/auth/login.py", "dated earlier\n", cutoff - timedelta(hours=1))
    assert changed_after(repo, cutoff, ["src/app/modules/media/upload.py"]) == "1"
    assert changed_after(repo, cutoff, ["src/app/modules/auth/login.py"]) == "0"


def test_a_reported_completion_comes_second_checked_none(db_url: str, code: str, ledger: dict[str, Any]) -> None:
    impl = agent(db_url, code, "impl-a")
    c = impl.propose_claim("completion", "media-upload is complete at 111111111111",
                           payload={"piece": "media-upload", "commit": "1" * 40}, tags=["piece:media-upload"])
    out = compile_brief(agent(db_url, code, "reader"), None, 2000, log=False, tags=["mod:media"])
    sections = out.split("\n## ")
    assert sections[1].startswith("Last verified commit per piece (1 of 1)")
    assert sections[2] == (f"Reported done, not re-run (1 of 1)\n- media-upload at 111111111111 "
                           f"({short('claim', c.id)}, reported just now, checked: none)\n")
    assert short("claim", ledger["c_media"]) not in sections[2]  # verified, so not merely reported


def test_a_rerun_that_could_not_judge_says_why(tmp_path: Path, db_url: str, code: str) -> None:
    """A field case: [verify] copy named a file the checkout lacks, and the brief read as if no re-run had happened."""
    from tests.conftest import make_repo, piece

    repo = make_repo(tmp_path / "pieces", 'project = "x"\n\n[checks.unit]\ncmd = "true"\n\n[guard]\nbase = "main"\n\n'
                                          '[verify]\ncopy = ["missing.env"]\n')
    sha = piece(repo, "p", {"impl.txt": "fixed\n"})
    lead = agent(db_url, code, "lead", "orchestrator")
    v, rec = checks.verify(lead, "media-upload", sha, repo=repo, reported_by="impl-a")
    assert v.run_status == "error" and rec.relation is None
    other = agent(db_url, code, "impl-a").propose_claim(
        "completion", "auth-login is complete", payload={"piece": "auth-login", "commit": "2" * 40})
    lead.record_experiment({"piece": "auth-login", "checks": ["unit"]}, {"checks": {"unit": "not_run"}},
                           run_status="error", code_ref="2" * 40, notes="interrupted (SIGTERM) after 0 of 1 checks")
    out = compile_brief(lead, None, 2000, log=False)
    assert (f"- media-upload at {sha[:12]} ({short('claim', rec.claim_id)}, reported just now, re-run error just now: "  # type: ignore[arg-type]
            f"[verify] copy: missing.env is not a regular file in") in out
    assert f"- auth-login at {'2' * 12} ({short('claim', other.id)}, reported just now, checked: none)" in out


def _stamp(db_url: str, experiment: UUID | None, at: datetime) -> None:
    """Set when an attempt was recorded: what a later run clears goes by created_at, and the test machine's clock may
    step. The ledger is append-only, so the triggers are off for this one update."""
    with psycopg.connect(db_url) as conn:
        conn.execute("SET LOCAL session_replication_role = replica")
        assert conn.execute("UPDATE benchbook.experiments SET created_at = %s WHERE id = %s",
                            (at, experiment)).rowcount == 1


def test_an_old_report_shows_todays_rerun_error_until_a_run_gets_past_it(db_url: str, code: str) -> None:
    lead = agent(db_url, code, "lead", "orchestrator")
    now = datetime.now(UTC)
    why = f"[verify] prepare (uv sync {'--extra something-long ' * 8}) timed out"
    with lead._conn() as conn:
        for name, commit, days in (("p", "1" * 40, 8), ("q", "2" * 40, 8), ("q", "3" * 40, 1)):
            conn.execute("INSERT INTO benchbook.claims (project_id, kind, statement, statement_hash, payload, author,"
                         " created_at) VALUES (%s, 'completion', %s, %s, jsonb_build_object('piece', %s::text,"
                         " 'commit', %s::text), 'lead', now() - make_interval(days => %s))",
                         (code, name + commit, name + commit, name, commit, days))
    ran = {"checks_declared": ["unit", "lint"], "check_definitions": {"unit": "d", "lint": "e"}}
    r = lead.record_experiment({"piece": "p", "checks": ["unit", "lint"]},  # lint passed: only unit is to run again
                               {**ran, "checks": {"unit": "fail", "lint": "ok"}, "environment": True},
                               run_status="error", code_ref="1" * 40,
                               notes=f"x; environment: {why}; not counted against the piece")
    _stamp(db_url, r.id, now - timedelta(hours=2))
    out = compile_brief(lead, None, 2000, now=now, log=False)
    [line] = [x for x in out.splitlines() if x.startswith("- p at")]
    assert "re-run error 2h ago: [verify] prepare (uv sync" in line and "timed out)" in line
    r = lead.record_experiment({"piece": "p", "checks": ["unit"]},  # partial, so it links nothing
                               {**ran, "checks": {"unit": "ok"}, "checks_passed": 1, "checks_total": 1},
                               code_ref="1" * 40)
    _stamp(db_url, r.id, now - timedelta(hours=1))
    out = compile_brief(lead, None, 2000, now=now, log=False)
    assert "re-run error" not in out and "- q at 333333333333" in out
    assert "(2 older than 3 days: benchbook search --kind completion --status proposed --limit 200)" in out


def test_a_rerun_error_stays_until_its_checks_run_again(tmp_path: Path, db_url: str, code: str) -> None:
    """PR #52 review: after unit ended in an environment error, a pass of lint alone or any experiment recorded for the
    piece at that commit took the error out of the brief."""
    from tests.conftest import make_repo, piece

    repo = make_repo(tmp_path / "pieces", 'project = "x"\n\n[checks.unit]\ncmd = "true"\n\n[checks.lint]\ncmd = "true"'
                                          '\n\n[checks.types]\ncmd = "true"\n\n[guard]\nbase = "main"\n\n'
                                          '[verify]\ncopy = ["service.env"]\n')
    sha = piece(repo, "p", {"impl.txt": "fixed\n"})
    lead = agent(db_url, code, "lead", "orchestrator")
    now = datetime.now(UTC)
    times = (now - timedelta(hours=h) for h in range(9, 0, -1))  # of the attempts, in the order recorded

    def run(*only: str) -> checks.Verification:
        v, rec = checks.verify(lead, "p", sha, repo=repo, reported_by="impl-a", only=only)
        assert rec.relation is None  # an error or a partial pass: the completion stays reported, not re-run
        _stamp(db_url, rec.experiment_id, next(times))
        return v

    def state() -> str:
        return _line(compile_brief(lead, None, 2000, now=now, log=False), f"- p at {sha[:12]}").split(", ", 2)[2]

    failed = run("unit", "lint")  # the preparation failed, so neither ran: both are to run again
    assert failed.metrics()["checks"] == {"unit": "not_run", "lint": "not_run"}
    assert state().startswith("re-run error 9h ago: [verify] copy: service.env")
    (repo / "service.env").write_text("X=1\n")
    r = lead.record_experiment({"piece": "p", "checks": ["latency"]},
                               {"checks_passed": 1, "checks_total": 1, "p95_ms": 12.5}, code_ref=sha)
    _stamp(db_url, r.id, next(times))
    assert state().startswith("re-run error")
    assert run("types").all_passed and state().startswith("re-run error")
    assert run("lint").all_passed and state().startswith("re-run error")
    passed = {**failed.metrics(), "checks": {"unit": "ok", "lint": "ok"}, "checks_passed": 2,
              "check_definitions": {"unit": "another command", "lint": "another command"}}
    del passed["environment"]
    r = lead.record_experiment(failed.config(), passed, code_ref=sha)  # other commands under the same names
    _stamp(db_url, r.id, next(times))
    assert state().startswith("re-run error")
    assert run("unit").all_passed and state() == "checked: none)"


@pytest.mark.parametrize("old", [{"unit": "timeout 5", "lint": "l"}, None], ids=["changed", "not-recorded"])
def test_a_run_of_every_declared_check_clears_a_rerun_error(db_url: str, code: str, old: dict[str, str] | None) -> None:
    """Review of the PR #52 fix: after the definition that caused the error was changed (a longer timeout, another
    command or name), no later run had it, so a clean check verify without --reported-by left the error standing."""
    lead = agent(db_url, code, "lead", "orchestrator")
    lead.propose_claim("completion", "p is complete", payload={"piece": "p", "commit": "1" * 40})
    now = datetime.now(UTC)

    def state(hours: int, declared: list[str], ran: dict[str, str], definitions: dict[str, str] | None) -> str:
        """The line after one more check verify attempt, recorded that many hours ago."""
        error = "not_run" in ran.values()
        r = lead.record_experiment(
            {"piece": "p", "checks": list(ran)},
            {"checks": ran, "checks_declared": declared, "checks_total": len(ran),
             "checks_passed": 0 if error else len(ran), **({"check_definitions": definitions} if definitions else {}),
             **({"environment": True} if error else {})},
            run_status="error" if error else "ok", code_ref="1" * 40)
        _stamp(db_url, r.id, now - timedelta(hours=hours))
        return _line(compile_brief(lead, None, 2000, now=now, log=False), "- p at").split(", ", 2)[2]

    new = {"unit-tests": "timeout 60", "unit": "timeout 60", "lint": "l"}
    assert state(5, ["unit", "lint"], {"unit": "not_run", "lint": "not_run"}, old) == "re-run error 5h ago)"
    assert state(4, ["unit", "lint"], {"unit": "ok"}, new) == "re-run error 5h ago)"  # partial, another definition
    assert state(3, ["unit-tests", "lint"], {"unit-tests": "ok", "lint": "ok"}, new) == "checked: none)"
    assert state(2, ["unit-tests", "lint"], {"lint": "not_run"}, new) == "re-run error 2h ago)"  # only earlier errors


@pytest.mark.parametrize(("linked", "title"), [(False, "Reported done, not re-run"), (True, "Re-run, not decided")])
def test_undecided_completions_older_than_three_days_are_counted(db_url: str, code: str, linked: bool,
                                                                 title: str) -> None:
    """Field: eleven completions merged by cherry-pick stayed in every session's brief, since nobody decides them."""
    lg = agent(db_url, code, "impl-a")
    run = attempt(agent(db_url, code, "verifier", "harness"), "p", status="ok")
    now = datetime.now(UTC)
    # days since the report and, when linked, since the re-run
    for name, reported, rerun in (("new", 1, 1), ("old", 4, 4), ("older", 8, 8), ("again", 8, 1)):
        with lg._conn() as conn:
            [c] = conn.execute(
                "INSERT INTO benchbook.claims (project_id, kind, statement, statement_hash, payload, author,"
                " created_at) VALUES (%s, 'completion', %s, %s, jsonb_build_object('piece', %s::text, 'commit',"
                " %s::text), 'impl-a', %s) RETURNING id",
                (code, name, name, name, "1" * 40, now - timedelta(days=reported))).fetchall()
            if linked:
                conn.execute("INSERT INTO benchbook.links (project_id, src_type, src_id, relation, dst_type, dst_id,"
                             " author, created_at) VALUES (%s, 'experiment', %s, 'supports', 'claim', %s, 'verifier',"
                             " %s)", (code, run.experiment_id, c["id"], now - timedelta(days=rerun)))

    def lines(at: datetime) -> list[str]:
        out = compile_brief(lg, None, 2000, now=at, log=False)
        [section] = [s for s in out.split("\n## ") if s.startswith(title)]
        return [x for x in section.split("\n\n")[0].splitlines() if x]

    assert {r["line"].split()[2] for r in lg.search(kind="completion", status="proposed,inconclusive")} == {
        "new", "old", "older", "again"}
    shown = ["again", "new"] if linked else ["new"]
    hint = f"benchbook search --kind completion --status proposed{',inconclusive' if linked else ''} --limit 200"
    got = lines(now)
    assert got[0] == f"{title} ({len(shown)} of {len(shown)})"
    assert sorted(x.split()[1] for x in got[1:-1]) == shown
    assert got[-1] == f"({4 - len(shown)} older than 3 days: {hint})"
    assert lines(now + timedelta(days=30)) == [f"{title} (0 of 0)", f"(4 older than 3 days: {hint})"]
    # a session start shows a brief that only counts
    assert not boundary.is_empty(compile_brief(lg, None, 2000, now=now + timedelta(days=30), log=False))


def test_the_completion_shown_for_a_piece_is_a_recent_one(db_url: str, code: str) -> None:
    """PR #52 review: A, reported 9 days ago, was re-run yesterday; the piece counted as recent and the line showed B,
    reported and re-run 8 days ago."""
    from benchbook.code.status import counts

    lg = agent(db_url, code, "impl-a")
    run = attempt(agent(db_url, code, "verifier", "harness"), "p", status="ok")
    now = datetime.now(UTC)
    # piece, commit, days since the report and the re-run; both recent: the newest report, not the newest re-run
    for name, commit, reported, rerun in (("p", "a" * 40, 9, 1), ("p", "b" * 40, 8, 8),
                                          ("q", "c" * 40, 2, 0), ("q", "d" * 40, 1, 1),
                                          ("r", "e" * 40, 9, 5), ("r", "f" * 40, 8, 8)):
        with lg._conn() as conn:
            [c] = conn.execute(
                "INSERT INTO benchbook.claims (project_id, kind, statement, statement_hash, payload, author,"
                " created_at) VALUES (%s, 'completion', %s, %s, jsonb_build_object('piece', %s::text, 'commit',"
                " %s::text), 'impl-a', %s) RETURNING id",
                (code, commit, commit, name, commit, now - timedelta(days=reported))).fetchall()
            conn.execute("INSERT INTO benchbook.links (project_id, src_type, src_id, relation, dst_type, dst_id,"
                         " author, created_at) VALUES (%s, 'experiment', %s, 'supports', 'claim', %s, 'verifier',"
                         " %s)", (code, run.experiment_id, c["id"], now - timedelta(days=rerun)))
    out = compile_brief(lg, None, 2000, now=now, log=False)
    [section] = [s for s in out.split("\n## ") if s.startswith("Re-run, not decided (2 of 2)")]
    assert "re-run 1d ago" in _line(section, f"- p at {'a' * 12}") and "b" * 12 not in section
    assert "re-run 1d ago" in _line(section, f"- q at {'d' * 12}") and "c" * 12 not in section
    assert "- r at" not in section and "(1 older than 3 days: " in section
    assert counts(lg)["rerun_undecided"] == 3  # the pieces shown and the older one


def test_an_invalidated_rerun_does_not_make_a_completion_recent(db_url: str, code: str) -> None:
    """Review of the PR #52 fix: yesterday's re-run of A was invalidated, so it counts as no evidence, and its link
    still put A on the line and the piece among the recent ones."""
    lg = agent(db_url, code, "impl-a")
    lead = agent(db_url, code, "lead", "orchestrator")
    verifier = agent(db_url, code, "verifier", "harness")
    good, bad = (attempt(verifier, "p", status="ok", sha=c * 40).experiment_id for c in "12")
    now = datetime.now(UTC)
    # commit, days since the report, the runs linked and the days since
    for commit, reported, runs in (("a" * 40, 9, [(good, 9), (bad, 1)]), ("b" * 40, 8, [(good, 8)])):
        with lg._conn() as conn:
            [c] = conn.execute(
                "INSERT INTO benchbook.claims (project_id, kind, statement, statement_hash, payload, author,"
                " created_at) VALUES (%s, 'completion', %s, %s, jsonb_build_object('piece', 'p', 'commit', %s::text),"
                " 'impl-a', %s) RETURNING id",
                (code, commit, commit, commit, now - timedelta(days=reported))).fetchall()
            for run, days in runs:
                conn.execute("INSERT INTO benchbook.links (project_id, src_type, src_id, relation, dst_type, dst_id,"
                             " author, created_at) VALUES (%s, 'experiment', %s, 'supports', 'claim', %s, 'verifier',"
                             " %s)", (code, run, c["id"], now - timedelta(days=days)))
    assert f"- p at {'a' * 12}" in compile_brief(lg, None, 2000, now=now, log=False)
    lead.decide(bad, "invalidated", "environment", "the machine slept")
    out = compile_brief(lg, None, 2000, now=now, log=False)
    assert "- p at" not in out and "Re-run, not decided (0 of 0)\n(1 older than 3 days: " in out


def test_ten_thousand_records_stay_within_six_thousand_characters(db_url: str, code: str, repo: Path) -> None:
    lg = agent(db_url, code, "impl-a")
    pieces.start(lg, "media-upload", ["src/app/modules/media/*"], repo, tags=["mod:media"])
    long = "repeat('lorem ipsum dolor sit amet ', 12)"
    with lg._conn() as conn:
        conn.execute(f"""
INSERT INTO benchbook.claims (project_id, kind, statement, statement_hash, payload, tags, author)
SELECT %(p)s, CASE i %% 3 WHEN 2 THEN 'completion' ELSE 'observation' END,
       left('record ' || i || ' ' || {long}, 500), md5('t10:' || i),
       CASE i %% 3
         WHEN 0 THEN jsonb_build_object('piece', 'media-upload', 'approach', 'approach-' || i || '-' || {long},
                                        'signature', 'unit:' || {long} || i, 'commit', repeat('c', 40))
         WHEN 1 THEN '{{}}'::jsonb
         ELSE jsonb_build_object('piece', 'media-upload', 'commit', md5(i::text) || 'abcdefgh')
       END,
       CASE i %% 3
         WHEN 0 THEN ARRAY['discarded', 'piece:media-upload', 'mod:media']
         WHEN 1 THEN ARRAY['out-of-scope', 'mod:media', 'file:src/app/modules/media/upload.py']
         ELSE ARRAY['piece:media-upload']
       END, 'impl-a'
FROM generate_series(1, 10000) AS i""", {"p": code})
    [n] = lg.sql_internal("SELECT count(*) AS n FROM benchbook.claims WHERE project_id = %s", (code,))
    assert n["n"] >= 10000
    for tags in (None, ["mod:media"]):
        for budget in (1500, 20000):
            out = compile_brief(lg, None, budget, log=False, tags=tags, repo=repo, max_chars=6000)
            assert len(out) <= 6000 and out.endswith(FOOTER) and out.startswith("# benchbook brief")
            assert "## Last verified commit per piece" in out and "## Reported done, not re-run (" in out


@pytest.mark.parametrize("guard", [True, False], ids=["legacy-guard", "explicit-modern-guard"])
def test_rerun_reason_reads_older_guard_metrics(guard: bool) -> None:
    metrics = {"checks_total": 1, "checks_passed": 1, "guard_touched": True, "guard_files": ["tests/test_api.py"]}
    if guard:
        assert rerun_reason("proposed", [metrics]) == "passed, needs review (tests weakened: tests/test_api.py)"
    else:
        metrics["guard_weakened"] = False
        assert rerun_reason("proposed", [metrics]).startswith("passed, not decided")



def test_a_finding_says_its_age_and_whether_its_file_changed_since(db_url: str, code: str, repo: Path) -> None:
    """Usage check 2026-12-19 §1.6: 79 findings were open, and the brief did not tell a fixed one from a stale one."""
    lg = agent(db_url, code, "impl-a")
    changed = _finding(lg, "upload ignores the timeout", ["file:src/app/modules/media/upload.py"])
    quiet = _finding(lg, "login logs the token", ["file:src/app/modules/auth/login.py"])
    # commit dates set apart from the finding's: this machine's clock steps by about a minute (CLAUDE.local.md)
    later = {**os.environ, "GIT_AUTHOR_DATE": "2099-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2099-01-01T00:00:00Z"}
    (repo / "src/app/modules/media/upload.py").write_text("fixed\n")
    subprocess.run(["git", "-C", str(repo), "commit", "-qam", "fix upload"], check=True, env=later)
    out = compile_brief(lg, None, 4000, log=False, repo=repo)
    assert _line(out, short("claim", changed)).endswith(" · just now · file changed since (1 commit)")
    assert _line(out, short("claim", quiet)).endswith(" · just now")
    assert "file changed since" not in compile_brief(lg, None, 4000, log=False)  # without a checkout: age only


def test_rerun_reason_names_why_each_file_is_weakened() -> None:
    """Usage check 2026-12-19 §1.5: a person deciding `tests weakened` saw only file names."""
    metrics = {"checks_total": 1, "checks_passed": 1, "guard_weakened": True,
               "guard_weakened_files": ["tests/test_a.py", "tests/test_b.py"],
               "guard_weakened_reasons": {"tests/test_a.py": "2 asserts removed"}}
    assert rerun_reason("proposed", [metrics]) == (
        "passed, needs review (tests weakened: tests/test_a.py (2 asserts removed), tests/test_b.py)")


def test_rerun_section_keeps_its_limit_and_the_budget(db_url: str, code: str, repo: Path) -> None:
    """30 pieces whose re-run decided nothing: the section shows the newest 8 and counts all 30 (pack.toml [brief]),
    and the budget and the 6,000-character limit trim it like any other section."""
    lg = agent(db_url, code, "impl-a")
    run = attempt(agent(db_url, code, "verifier", "harness"), "p", status="ok")
    for i in range(30):
        c = lg.propose_claim("completion", f"piece-{i:02} is complete", payload={"piece": f"piece-{i:02}",
                             "commit": f"{i:040x}"}, tags=[f"piece:piece-{i:02}"])
        with lg._conn() as conn:
            conn.execute("INSERT INTO benchbook.links (project_id, src_type, src_id, relation, dst_type, dst_id,"
                         " author) VALUES (%s, 'experiment', %s, 'supports', 'claim', %s, 'verifier')",
                         (code, run.experiment_id, c.id))
    out = compile_brief(lg, None, 2000, log=False)
    [section] = [s for s in out.split("\n## ") if s.startswith("Re-run, not decided")]
    lines = section.splitlines()
    assert lines[0] == "Re-run, not decided (8 of 30)" and len([x for x in lines if x.startswith("- ")]) == 8
    assert lines[1].startswith("- piece-") and "no matching check attempt" in lines[1]
    for budget, chars in ((300, None), (20000, 1200)):
        small = compile_brief(lg, None, budget, log=False, repo=repo, max_chars=chars)
        assert estimate_tokens(small) <= budget * 105 // 100 and (chars is None or len(small) <= chars)
        assert small.endswith(FOOTER)



def _integration(tmp_path: Path, db_url: str, code: str) -> tuple[Path, Ledger, dict[str, str], str]:
    """The second boundary pilot's shape: pieces pa and pb verified on their branches, merged into the integration
    branch work, then a commit there that changes pa's file only; the brief as --here gives it on work."""
    from benchbook.checks import failures
    from benchbook.code import findings
    from benchbook.packs.code.brief import changed_scope
    from tests.conftest import CONFIG, make_repo, piece

    repo = make_repo(tmp_path / "repo", CONFIG)
    shas = {"pa": piece(repo, "pa", {"impl.txt": "fixed\n", "src/a.py": "a = 1\n"}),
            "pb": piece(repo, "pb", {"impl.txt": "fixed\n", "src/b.py": "b = 1\n"})}
    lead = agent(db_url, code, "lead", "orchestrator")
    for name, sha in shas.items():
        _, rec = checks.verify(lead, name, sha, repo=repo, reported_by="impl")
        assert rec.outcome is not None and rec.outcome.decision == "verified", rec.outcome
    git(repo, "checkout", "-q", "-b", "work", "main")
    for name in shas:
        git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
    (repo / "src" / "a.py").write_text("a = 2\n")
    git(repo, "commit", "-q", "-am", "change a")
    failures.record_noted(lead, "pb", "regex-split", "drops the acronym boundary")
    findings.record_noted(agent(db_url, code, "impl"), "the cache keeps stale entries", [], piece="pb")
    return repo, lead, shas, compile_brief(lead, None, 2000, log=False, tags=changed_scope(repo), repo=repo)


def test_validity_compares_and_counts_literal_paths(repo: Path) -> None:
    route = "app/[id]/route.ts"
    sibling = "app/i/route.ts"
    for name in (route, sibling):
        path = repo / name
        path.parent.mkdir(parents=True)
        path.write_text("initial\n")
    git(repo, "add", "--all")
    git(repo, "commit", "-qm", "routes")
    base = git(repo, "rev-parse", "HEAD")

    (repo / sibling).write_text("sibling changed\n")
    git(repo, "commit", "-qam", "change sibling route")
    assert validity(repo, base, [route]) == UNCHANGED
    assert validity(repo, base, ["app/*/route.ts"], literal=False) == "changed since (1 commit)"

    (repo / route).write_text("dynamic route changed\n")
    git(repo, "commit", "-qam", "change dynamic route")
    assert validity(repo, base, [route]) == "changed since (1 commit)"


def test_only_the_piece_whose_files_changed_is_marked_on_an_integration_branch(tmp_path: Path, db_url: str,
                                                                               code: str) -> None:
    """In the pilot both pieces' paths were src/ and tests/, so pb's merge and any later commit marked pa too."""
    _, _, shas, out = _integration(tmp_path, db_url, code)
    assert _line(out, f"pa at {shas['pa'][:12]}").endswith("· changed since (1 commit)")
    assert "changed since" not in _line(out, f"pb at {shas['pb'][:12]}")


def test_records_of_pieces_merged_into_head_are_in_the_here_brief(tmp_path: Path, db_url: str, code: str) -> None:
    """A noted dead end and a worker's finding tagged piece:pb, with no file: tag, were outside the work branch's
    --here scope (piece:work and file: prefixes)."""
    _, _, _, out = _integration(tmp_path, db_url, code)
    assert out.splitlines()[2].endswith("+ 2 pieces merged into HEAD")
    assert "regex-split on pb: noted: drops the acronym boundary" in out
    assert "the cache keeps stale entries" in out
