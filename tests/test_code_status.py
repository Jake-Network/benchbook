"""Code project status, recording warnings and the processor's statusline cache."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from benchbook.code import status as code_status
from benchbook.hooks import spooler
from benchbook.packs import load_pack
from tests.conftest import make_project
from tests.test_boundary_hooks import code_repo, context, fixture, run
from tests.test_code_brief import _verify, agent, attempt

CLI = [sys.executable, "-m", "benchbook"]


def cli(repo: Path, *args: str) -> str:
    result = subprocess.run([*CLI, *args], cwd=repo, capture_output=True, text=True, check=True, timeout=30)
    return result.stdout


@pytest.fixture
def project(db_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    defaults = load_pack("code").project_defaults
    name = make_project(db_url, metric=defaults["metric"], direction=defaults["direction"], pack="code",
                        settings=dict(defaults["settings"]))
    monkeypatch.setenv("BENCHBOOK_DATABASE_URL", db_url)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("BENCHBOOK_AGENT", "human")
    monkeypatch.setenv("BENCHBOOK_PROJECT", name)
    monkeypatch.delenv("BENCHBOOK_TOKEN", raising=False)
    return name


def test_status_counts_current_pieces_and_queue(db_url: str, project: str, tmp_path: Path) -> None:
    repo = code_repo(tmp_path / "repo", project)
    lg = agent(db_url, project, "impl-a")
    _verify(db_url, project, "verified", "1" * 40)
    _verify(db_url, project, "updated", "2" * 40)
    lg.propose_claim("completion", "Second report of the verified commit",
                     payload={"piece": "verified", "commit": "1" * 40})
    lg.propose_claim("completion", "New commit to check", payload={"piece": "updated", "commit": "3" * 40})
    failed = lg.propose_claim("completion", "Reported as passed", payload={"piece": "failed", "commit": "4" * 40})
    rerun = agent(db_url, project, "verifier", "harness")
    result = attempt(rerun, "failed", sha="4" * 40, failed=[["tests/test_piece.py::fails", "AssertionError"]])
    rerun.link(result.experiment_id, "refutes", failed.id)
    undecided = lg.propose_claim("completion", "Passed a re-run nobody decided",
                                 payload={"piece": "undecided", "commit": "5" * 40})
    passed = attempt(rerun, "undecided", status="ok", sha="5" * 40)
    rerun.link(passed.experiment_id, "supports", undecided.id)
    lg.propose_claim("observation", "Another module has a race", tags=["out-of-scope"])
    closed = lg.propose_claim("observation", "Another module has a typo", tags=["out-of-scope"])
    agent(db_url, project, "human", "human").decide(closed.id, "retracted", "human", "Fixed")
    spool = spooler._spool_dir()
    (spool / "dead").mkdir(parents=True)
    (spool / "pending.json").write_text("{}")
    (spool / "dead" / "failed.json").write_text("{}")
    spooler.log(f"hook processing failed for {spool}/pending.json")

    status = json.loads(cli(repo, "--json", "status"))
    assert status["project"] == project and status["pack"] == "code"
    assert status["pieces"] == {"verified": 1, "rerun_undecided": 1, "reported_only": 1, "rerun_mismatch": 1,
                                "rerun_environment": 0, "rerun_base": 0, "rerun_undecided_merged": 0}
    assert status["open_findings"] == 1
    assert status["spool"] == {"pending": 1, "dead": 1, "stuck": 0}
    assert status["hook_failures_24h"] == 1
    text = cli(repo, "status")
    assert "1 verified, 1 re-run not decided, 1 reported only, 1 rerun failed" in text
    assert "base too" not in text and "environment" not in text  # counts of 0 are left out
    assert "1 pending, 1 dead" in text


def test_status_counts_undecided_pieces_merged_into_head_apart(db_url: str, project: str, tmp_path: Path) -> None:
    """Usage check 2026-12-19 §1.1: nobody decides a merged piece, so status says how many undecided ones were merged
    into HEAD (by the brief's rule: a pass that decided nothing, merged off HEAD's first-parent line)."""
    repo = code_repo(tmp_path / "repo", project)

    def git_(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    git_("checkout", "-qb", "feature")
    git_("commit", "-q", "--allow-empty", "-m", "feature work")
    feature = git_("rev-parse", "HEAD")
    git_("checkout", "-q", "-")
    git_("merge", "-q", "--no-ff", "-m", "merge feature", "feature")
    head = git_("rev-parse", "HEAD")
    lg = agent(db_url, project, "impl-a")
    rerun = agent(db_url, project, "verifier", "harness")
    for piece, sha in (("merged", feature), ("own", head), ("open", "6" * 40)):
        c = lg.propose_claim("completion", f"{piece} done", payload={"piece": piece, "commit": sha})
        rerun.link(attempt(rerun, piece, status="ok", sha=sha).experiment_id, "supports", c.id)
    lg.propose_claim("completion", "reported only, merged", payload={"piece": "quiet", "commit": feature})
    status = json.loads(cli(repo, "--json", "status"))["pieces"]
    assert (status["rerun_undecided"], status["rerun_undecided_merged"]) == (3, 1)  # HEAD itself is the work
    assert status["reported_only"] == 1 and "reported_only_merged" not in status  # never re-run: maybe a stuck spool
    assert "3 re-run not decided (1 merged into HEAD), 1 reported only\n" in cli(repo, "status")
def test_status_reads_every_count_from_one_snapshot(db_url: str, project: str, tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of PR #75 (P3): a background re-run recorded between the state counts and the merged count gave
    `rerun_undecided=0, rerun_undecided_merged=1`. Here a re-run of the next merged piece is recorded each time
    status reads its parameters: one snapshot sees none of them."""
    repo = code_repo(tmp_path / "repo", project)

    def git_(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    lg = agent(db_url, project, "impl-a")
    rerun = agent(db_url, project, "verifier", "harness")
    claims = []
    for piece in ("a", "b"):
        git_("checkout", "-qb", piece)
        git_("commit", "-q", "--allow-empty", "-m", f"{piece} work")
        sha = git_("rev-parse", "HEAD")
        git_("checkout", "-q", "-")
        git_("merge", "-q", "--no-ff", "-m", f"merge {piece}", piece)
        claims.append((piece, sha, lg.propose_claim("completion", f"{piece} done", payload={"piece": piece,
                                                                                            "commit": sha})))
    read = code_status.status_params

    def recording(conn: object, project_id: str) -> dict[str, object]:
        out = read(conn, project_id)
        if claims:  # what the background spool processor records meanwhile
            piece, sha, c = claims.pop(0)
            rerun.link(attempt(rerun, piece, status="ok", sha=sha).experiment_id, "supports", c.id)
        return out

    monkeypatch.setattr(code_status, "status_params", recording)
    pieces = code_status.status(lg, repo)["pieces"]
    assert pieces["rerun_undecided_merged"] <= pieces["rerun_undecided"]


def test_a_mismatch_with_a_failure_many_pieces_share_is_counted_apart(db_url: str, project: str,
                                                                      tmp_path: Path) -> None:
    """Usage check 2026-12-19 §1.8: 26 rerun mismatches, many of them failed by an object storage outage that the brief
    already groups as environment suspected, showed as one red count."""
    repo = code_repo(tmp_path / "repo", project)
    lg = agent(db_url, project, "impl-a")
    rerun = agent(db_url, project, "verifier", "harness")
    outage = [["tests/test_media.py::test_put", "ClientError"]]
    for i, (piece, failed) in enumerate((("p1", outage), ("p2", outage), ("p3", outage),
                                          ("own", [["tests/test_own.py::test_x", "AssertionError"]]))):
        sha = str(i + 1) * 40
        c = lg.propose_claim("completion", f"{piece} done", payload={"piece": piece, "commit": sha})
        rerun.link(attempt(rerun, piece, sha=sha, failed=failed).experiment_id, "refutes", c.id)
    status = json.loads(cli(repo, "--json", "status"))["pieces"]
    assert (status["rerun_mismatch"], status["rerun_environment"]) == (1, 3)
    assert "1 rerun failed, 3 environment suspected (benchbook check reverify)" in cli(repo, "status")
    # external review of PR #78 (P3): the statusline counted them in the total only
    spool = spooler._spool_dir()
    spool.mkdir(parents=True, exist_ok=True)
    code_status.refresh_cache(spool, project)
    assert code_status.read_cache(project) == ("benchbook: verified 0/4, 1 rerun failed, 3 environment suspected, "
                                               "open findings 0")
    states = {r["piece"]: r["label"] for r in code_status.pieces(lg)}
    assert states == {"own": "rerun failed", "p1": "environment suspected", "p2": "environment suspected",
                      "p3": "environment suspected"}


def test_a_retry_that_failed_with_another_count_is_still_environment_suspected(db_url: str, project: str,
                                                                              tmp_path: Path) -> None:
    """Review of usage-check-2: the re-run's retry failing with another `+N more` leaves no discarded claim, so its
    exact signature was in no claim and the outage the brief groups showed as a red mismatch."""
    repo = code_repo(tmp_path / "repo", project)
    lg = agent(db_url, project, "impl-a")
    rerun = agent(db_url, project, "verifier", "harness")
    human = agent(db_url, project, "human", "human")
    for i, (piece, n) in enumerate((("p1", 64), ("p2", 41), ("p3", 45), ("p4", 40))):
        sha = str(i + 1) * 40
        c = lg.propose_claim("completion", f"{piece} done", payload={"piece": piece, "commit": sha})
        run = attempt(rerun, piece, sha=sha, failed=[[f"tests/test_db.py::test_{k:02d}", "OperationalError"]
                                                     for k in range(n)])
        rerun.link(run.experiment_id, "refutes", c.id)
        if piece == "p4":  # what a retry that failed differently leaves: no discarded claim with this signature
            human.decide(run.discarded_id, "retracted", "human", "no claim for this signature")
    status = json.loads(cli(repo, "--json", "status"))["pieces"]
    assert (status["rerun_mismatch"], status["rerun_environment"]) == (0, 4)


def _recorded_before_the_type_marker(rerun: Any, piece: str, sha: str, sig: str) -> Any:
    """A failed re-run as 0.3.0 recorded it: a JUnit signature without `, all <type>`, and its discarded claim."""
    from benchbook.checks import failures

    run = rerun.record_experiment({"piece": piece, "checks": ["unit"]}, {
        "checks": {"unit": "fail"}, "checks_total": 1, "checks_passed": 0, "failure_signature": sig}, code_ref=sha)
    failures.record_discarded(rerun, run.id, piece, sig, None, sha)
    return run


@pytest.mark.parametrize(("sigs", "suspected"), [
    # (a) one signature, hash included, on three pieces, of a type that is not an assertion's
    (["unit:tests/test_media.py::test_put:ClientError +6 more #0123abcd"] * 3, True),
    # (b) the same on two pieces: too few to say
    (["unit:tests/test_media.py::test_put:ClientError +6 more #0123abcd"] * 2, False),
    # (c) three pieces, but the first failing test is the test's own verdict
    (["unit:tests/test_media.py::test_put:AssertionError +6 more #0123abcd"] * 3, False),
    # (d) three pieces whose failing test sets differ (the hash): types unknown, as before
    ([f"unit:tests/test_db.py::test_00:OperationalError +{n} more #{h}" for n, h in
      ((63, "0123abcd"), (40, "4567abcd"), (39, "89abcdef"))], False),
    # (e) review of work order 6: several parts, one of them grouped by its type; status missed what the brief saw
    (["unit:a::t:OperationalError +40 more, all OperationalError #4567abcd; "
      "integ:b::u:ConnectionError +3 more #0123abcd"] * 3, True),
    # (f) external review of PR #78: the part without `, all` is the same, but a grouped part's hash differs on each
    # piece: the signatures are not shared, so the first type says nothing of the others
    ([f"unit:a::t:ClientError +6 more #0123abcd; db:x::y:OperationalError +{n} more, all OperationalError #{h}"
      for n, h in ((40, "4567abcd"), (41, "89abcdef"), (42, "fedcba98"))], False),
], ids=["shared-by-3", "shared-by-2", "assertion", "hashes-differ", "several-parts", "one-part-differs"])
def test_one_old_signature_many_pieces_share_is_environment_suspected(db_url: str, project: str, tmp_path: Path,
                                                                      sigs: list[str], suspected: bool) -> None:
    """Work order 6, W1: 15 pieces failed one media test's set with ClientError while the object storage was down, as
    0.3.0 recorded it (no `, all <type>`), and stayed 15 red mismatches. Different pieces failing the same set of
    tests the same way is the environment's mark; signatures that differ in their hash are not."""
    from benchbook.packs.code.brief import compile_brief

    repo = code_repo(tmp_path / "repo", project)
    lg = agent(db_url, project, "impl-a")
    rerun = agent(db_url, project, "verifier", "harness")
    for i, sig in enumerate(sigs):
        sha = str(i + 1) * 40
        c = lg.propose_claim("completion", f"p{i} done", payload={"piece": f"p{i}", "commit": sha})
        rerun.link(_recorded_before_the_type_marker(rerun, f"p{i}", sha, sig).id, "refutes", c.id)
    status = json.loads(cli(repo, "--json", "status"))["pieces"]
    n = len(sigs)
    assert (status["rerun_mismatch"], status["rerun_environment"]) == ((0, n) if suspected else (n, 0))
    assert ("rerun failed" in cli(repo, "status")) == (not suspected)  # a count of 0 is left out (review of PR #78)
    grouped = [x for x in compile_brief(lg, None, 4000, log=False).splitlines() if "same failure on" in x]
    assert any("environment suspected" in x for x in grouped) == suspected


def test_runs_that_disagree_stay_a_mismatch_whatever_the_failure(db_url: str, project: str, tmp_path: Path) -> None:
    """Review of PR #75 (P2): a piece whose re-run failed with the outage's signature and whose retry passed showed
    `rerun failed (environment suspected)` beside a latest run that passed. Runs that disagree go to a person."""
    repo = code_repo(tmp_path / "repo", project)
    lg = agent(db_url, project, "impl-a")
    rerun = agent(db_url, project, "verifier", "harness")
    outage = [["tests/test_media.py::test_put", "ClientError"]]
    for i, piece in enumerate(("p1", "p2", "p3", "retried")):
        sha = str(i + 1) * 40
        c = lg.propose_claim("completion", f"{piece} done", payload={"piece": piece, "commit": sha})
        rerun.link(attempt(rerun, piece, sha=sha, failed=outage).experiment_id, "refutes", c.id)
        if piece == "retried":
            rerun.link(attempt(rerun, piece, status="ok", sha=sha).experiment_id, "supports", c.id)
    status = json.loads(cli(repo, "--json", "status"))["pieces"]
    assert (status["rerun_mismatch"], status["rerun_environment"]) == (1, 3)
    states = {r["piece"]: (r["label"], r["verdict"]) for r in code_status.pieces(lg)}
    assert states["retried"] == ("rerun failed", "pass")


def test_assertion_failures_many_pieces_share_stay_mismatches(db_url: str, project: str, tmp_path: Path) -> None:
    """Review of PR #75 (P2): one AssertionError on three pieces, or a first OperationalError followed by each piece's
    own assertion failures, counted as `rerun failed (environment suspected)` and left the red mismatch count."""
    repo = code_repo(tmp_path / "repo", project)
    lg = agent(db_url, project, "impl-a")
    rerun = agent(db_url, project, "verifier", "harness")
    shared = [["tests/test_shared.py::test_total", "AssertionError"]]
    for i, piece in enumerate(("a1", "a2", "a3", "m1", "m2", "m3")):
        sha = str(i + 1) * 40
        failed = shared if piece.startswith("a") else [["tests/test_a.py::test_00", "OperationalError"]] + [
            [f"tests/test_{piece}.py::test_{k:02d}", "AssertionError"] for k in range(11)]
        c = lg.propose_claim("completion", f"{piece} done", payload={"piece": piece, "commit": sha})
        rerun.link(attempt(rerun, piece, sha=sha, failed=failed).experiment_id, "refutes", c.id)
    status = json.loads(cli(repo, "--json", "status"))["pieces"]
    assert (status["rerun_mismatch"], status["rerun_environment"]) == (6, 0)


def test_dead_queue_is_first_line_of_even_an_empty_brief(project: str, tmp_path: Path,
                                                        capsys: pytest.CaptureFixture[str],
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    repo = code_repo(tmp_path / "repo", project)
    dead = spooler._spool_dir() / "dead"
    dead.mkdir(parents=True)
    (dead / "failed.json").write_text("{}")
    expected = "benchbook: recording stopped: 1 report(s) in dead/. Fix: benchbook hook replay"
    assert cli(repo, "brief").splitlines()[0] == expected
    out = run("session-start", fixture("session_start_startup.json", repo), capsys, monkeypatch)
    assert context(out).splitlines()[0] == expected


def test_pending_and_failure_are_scoped_to_the_active_spool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHBOOK_DATABASE_URL", "postgresql://u@127.0.0.1:1/a")
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    waiting = spool / "waiting.json"
    waiting.write_text("{}")
    spooler.log("bash-result: queued unit fail (exit 1) for piece failed-build at 123abc")
    assert not code_status.recording_warning(tmp_path)
    old = time.time() - 600
    os.utime(waiting, (old, old))
    spooler.log(f"hook processing failed for {spool}/waiting.json")
    warning = code_status.recording_warning(tmp_path)
    assert "1 hook failure line(s) in the last 24h" in warning and "1 overdue report(s)" in warning
    monkeypatch.setenv("BENCHBOOK_DATABASE_URL", "postgresql://u@127.0.0.1:1/b")
    assert not code_status.recording_warning(tmp_path)


def test_statusline_reads_cache_written_by_the_processor(project: str, tmp_path: Path) -> None:
    repo = code_repo(tmp_path / "repo", project)
    assert cli(repo, "statusline") == ""
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    spooler._write_spool(spool, {"event": "subagent-stop", "project": project, "accepted": True, "data": {
        "agent_type": "benchbook-worker", "last_assistant_message": "Found a problem outside this piece."}})
    assert spooler.replay_now(spool).ok
    expected = "benchbook: verified 0/0, open findings 0"
    assert code_status.read_cache(project) == expected
    assert cli(repo, "statusline") == expected + "\n"
    assert cli(repo, "--project", project + "-other", "statusline") == ""
