"""Work order 6, W3: `benchbook check reverify` re-runs the pieces whose re-run failed once the environment is back,
and with a lead's --invalidate-environment finishes the ones whose shared failure is gone in one command."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

from benchbook import Ledger
from benchbook.checks import failures
from benchbook.code import status as code_status
from tests.conftest import git, make_project, make_repo, piece

CLI = [sys.executable, "-m", "benchbook"]
TEST_C = 'def test_c():\n    assert open("c.txt").read().strip() == "ok"\n'
OUTAGE = "unit:tests/test_media.py::test_put:ClientError +6 more #0123abcd"  # as 0.3.0 recorded it, on 3 pieces


@pytest.fixture
def setup(tmp_path: Path, db_url: str, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Three pieces refuted by one outage (environment suspected) that pass now, and one refuted by its own
    assertion that still fails: it broke test_c."""
    (tmp_path / "vtmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "vtmp"))
    repo = make_repo(tmp_path / "repo")
    for path, text in (("impl.txt", "fixed\n"), ("c.txt", "ok\n"), ("tests/test_c.py", TEST_C)):
        (repo / path).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "clean main")
    project = make_project(db_url, metric="checks_passed", direction="max", pack="code",
                           settings={"partition_key": "piece"})
    impl = Ledger.open(project=project, agent="impl", role="worker", database_url=db_url)
    rerun = Ledger.open(project=project, agent="rerun@host", role="orchestrator", database_url=db_url)
    claims = {}
    for name, sig, files in (("p1", OUTAGE, {"p1.txt": "x\n"}), ("p2", OUTAGE, {"p2.txt": "x\n"}),
                             ("p3", OUTAGE, {"p3.txt": "x\n"}),
                             ("bad", "unit:tests.test_c::test_c:AssertionError", {"c.txt": "broken\n"})):
        sha = piece(repo, name, files)
        c = impl.propose_claim("completion", f"{name} done", payload={"piece": name, "commit": sha},
                               tags=[f"piece:{name}", f"commit:{sha}"])
        run = rerun.record_experiment({"piece": name, "checks": ["unit", "value"]}, {
            "checks": {"unit": "fail", "value": "ok"}, "checks_total": 2, "checks_passed": 1,
            "checks_declared": ["unit", "value"], "failure_signature": sig}, code_ref=sha)
        rerun.link(run.id, "refutes", c.id)
        failures.record_discarded(rerun, run.id, name, sig, None, sha)
        claims[name] = c.id
    env = {"BENCHBOOK_DATABASE_URL": db_url, "BENCHBOOK_PROJECT": project, "XDG_STATE_HOME": str(tmp_path / "st"),
           "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    return {"repo": repo, "project": project, "claims": claims, "env": env, "db_url": db_url}


def cli(s: dict[str, Any], agent: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*CLI, "--agent", agent, *args], cwd=s["repo"], env=s["env"], capture_output=True,
                          text=True, timeout=300)


def lead(s: dict[str, Any], name: str = "lead") -> Ledger:
    return Ledger.open(project=s["project"], agent=name, role="orchestrator", database_url=s["db_url"])


def test_without_the_flag_nothing_is_decided_and_the_commands_are_printed(setup: dict[str, Any]) -> None:
    s = setup
    lg = lead(s)
    assert code_status.counts(lg)["rerun_environment"] == 3
    out = cli(s, "lead", "check", "reverify")
    assert out.returncode == 0, out.stderr
    commands = [x for x in out.stdout.splitlines() if x.startswith("  benchbook decide ")]
    assert len(commands) == 3 and all("invalidated --oracle environment" in x for x in commands)
    assert "'reverify: passes now; the failure is environment suspected'" in commands[0]
    assert out.stdout.splitlines()[-1].startswith("reverify: 3 pieces: 3 pass now, 0 still fail; 3 may be decided")
    assert {lg.claim_status(c) for c in s["claims"].values()} == {"proposed"}


def test_the_flag_invalidates_the_shared_failure_and_decides(setup: dict[str, Any]) -> None:
    s = setup
    lg = lead(s)
    lg.propose_claim("note", "registers the lead as orchestrator")
    out = cli(s, "lead", "--json", "check", "reverify", "--state", "rerun_environment,rerun_mismatch",
              "--invalidate-environment")
    assert out.returncode == 1, out.stderr  # one still fails
    data = json.loads(out.stdout)
    by = {p["piece"]: p for p in data["pieces"]}
    assert {k: v["result"] for k, v in by.items()} == {"p1": "pass", "p2": "pass", "p3": "pass", "bad": "fail"}
    assert by["bad"]["base_attribution"]["checks"] == {"unit": "passes_at_base"}
    assert data["summary"] == ("reverify: 4 pieces: 3 pass now, 1 still fails (1 with a test that passes at its "
                               "base); 3 decided")
    assert {n: lg.claim_status(c) for n, c in s["claims"].items()} == {
        "p1": "verified", "p2": "verified", "p3": "verified", "bad": "proposed"}
    counts = code_status.counts(lg)
    assert (counts["verified"], counts["rerun_mismatch"], counts["rerun_environment"]) == (3, 1, 0)
    why = lg.sql_internal("SELECT rationale, oracle FROM benchbook.decisions WHERE project_id = %s"
                          " AND target_type = 'experiment'", (lg.project_id,))
    assert [(r["oracle"], r["rationale"]) for r in why] == [
        ("environment", "reverify: passes now; the failure is environment suspected")] * 3


def _refute(s: dict[str, Any], name: str, sig: str) -> Any:
    """Another failed re-run of NAME's reported commit, recorded by the hook's re-runner."""
    rerun = Ledger.open(project=s["project"], agent="rerun@host", role="orchestrator", database_url=s["db_url"])
    sha = git(s["repo"], "rev-parse", name)
    run = rerun.record_experiment({"piece": name, "checks": ["unit", "value"]}, {
        "checks": {"unit": "fail", "value": "ok"}, "checks_total": 2, "checks_passed": 1,
        "checks_declared": ["unit", "value"], "failure_signature": sig}, code_ref=sha)
    rerun.link(run.id, "refutes", s["claims"][name])
    return run.id


def test_the_command_the_summary_names_finds_the_pieces_again(setup: dict[str, Any]) -> None:
    """Review of work order 6 (1): a reverify without the flag records passing runs, which move the pieces from
    environment suspected to mismatch (runs disagree); the summary's "again with --invalidate-environment" then found
    no piece in the default state and decided nothing."""
    s = setup
    lg = lead(s)
    assert "again with --invalidate-environment" in cli(s, "lead", "check", "reverify").stdout
    assert code_status.counts(lg)["rerun_environment"] == 0  # the runs disagree now
    out = cli(s, "lead", "check", "reverify", "--invalidate-environment")
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.splitlines()[-1].startswith("reverify: 3 pieces: 3 pass now"), out.stdout
    assert {n: lg.claim_status(c) for n, c in s["claims"].items() if n != "bad"} == {
        "p1": "verified", "p2": "verified", "p3": "verified"}


def test_only_the_runs_that_failed_the_shared_way_are_invalidated(setup: dict[str, Any]) -> None:
    """Review of work order 6 (2): every refuting run of the report was invalidated as the environment's, an earlier
    assertion of this piece alone included. A piece with such a run is now left whole to a person: invalidating only
    some of its runs would decide nothing either."""
    s = setup
    own = _refute(s, "p1", "unit:tests.test_x::test_flaky:AssertionError")
    newest = _refute(s, "p1", OUTAGE)  # the newest refutation is the outage's
    lg = lead(s)
    out = cli(s, "lead", "--json", "check", "reverify", "--invalidate-environment")
    by = {p["piece"]: p for p in json.loads(out.stdout)["pieces"]}
    assert by["p1"]["result"] == "pass" and len(by["p1"]["evidence"]) == 2 and len(by["p1"]["left"]) == 1
    assert by["p1"]["invalidated"] == [] and by["p1"]["decision"] is None
    invalidated = {r["target_id"] for r in lg.sql_internal(
        "SELECT target_id FROM benchbook.decisions WHERE project_id = %s AND new_status = 'invalidated'",
        (lg.project_id,))}
    assert newest not in invalidated and own not in invalidated
    assert lg.claim_status(s["claims"]["p1"]) != "verified"  # its own failure goes to a person
    assert {lg.claim_status(s["claims"][n]) for n in ("p2", "p3")} == {"verified"}


def test_a_piece_that_cannot_be_reverified_does_not_stop_the_others(setup: dict[str, Any]) -> None:
    """Review of work order 6 (3): verify refusing one piece (here the lead re-running its own report) raised out of
    the loop: the pieces after it never ran, and --json printed nothing although earlier ones were decided."""
    s = setup
    lg = lead(s)
    sha = piece(s["repo"], "own", {"own.txt": "x\n"})
    c = lg.propose_claim("completion", "own done", payload={"piece": "own", "commit": sha},
                         tags=["piece:own", f"commit:{sha}"])
    s["claims"]["own"] = c.id
    _refute(s, "own", OUTAGE)
    out = cli(s, "lead", "--json", "check", "reverify", "--invalidate-environment")
    assert out.returncode == 1
    data = json.loads(out.stdout)
    by = {p["piece"]: p for p in data["pieces"]}
    assert by["own"]["result"] == "error" and "cannot verify its own report" in by["own"]["error"]
    assert {n: by[n]["result"] for n in ("p1", "p2", "p3")} == {"p1": "pass", "p2": "pass", "p3": "pass"}
    assert "1 error (above)" in data["summary"]


def test_the_flag_needs_a_lead(setup: dict[str, Any]) -> None:
    s = setup
    Ledger.open(project=s["project"], agent="impl-b", role="worker", database_url=s["db_url"]).propose_claim(
        "note", "registers impl-b as a worker")
    out = cli(s, "impl-b", "check", "reverify", "--invalidate-environment")
    assert out.returncode != 0 and "only orchestrator or human" in out.stderr + out.stdout
    lg = lead(s)
    assert {lg.claim_status(c) for c in s["claims"].values()} == {"proposed"}
    assert code_status.counts(lg)["rerun_environment"] == 3  # nothing ran


# ------------------------------------------------------------------------------------- external review of PR #78

def db_outage(tmp_path: Path, db_url: str, monkeypatch: pytest.MonkeyPatch,
              pieces: list[tuple[str, int, bool]]) -> dict[str, Any]:
    """Pieces refuted by a database dropped under each run as 0.3.0 recorded it: OperationalError, each with its own
    count and hash, so no signature is shared and none is environment suspected. (name, count, breaks): a piece that
    breaks test_c still fails now."""
    (tmp_path / "vtmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "vtmp"))
    repo = make_repo(tmp_path / "repo")
    for path, text in (("impl.txt", "fixed\n"), ("c.txt", "ok\n"), ("tests/test_c.py", TEST_C)):
        (repo / path).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "clean main")
    project = make_project(db_url, metric="checks_passed", direction="max", pack="code",
                           settings={"partition_key": "piece"})
    impl = Ledger.open(project=project, agent="impl", role="worker", database_url=db_url)
    s = {"repo": repo, "project": project, "claims": {}, "db_url": db_url,
         "env": {"BENCHBOOK_DATABASE_URL": db_url, "BENCHBOOK_PROJECT": project,
                 "XDG_STATE_HOME": str(tmp_path / "st"), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}}
    for i, (name, n, breaks) in enumerate(pieces):
        sha = piece(repo, name, {"c.txt": "broken\n"} if breaks else {f"{name}.txt": "x\n"})
        c = impl.propose_claim("completion", f"{name} done", payload={"piece": name, "commit": sha},
                               tags=[f"piece:{name}", f"commit:{sha}"])
        s["claims"][name] = c.id
        _refute(s, name, f"unit:tests/test_db.py::test_00:OperationalError +{n} more #{i:08x}")
    lead(s).propose_claim("note", "registers the lead as orchestrator")
    return s


def statuses(s: dict[str, Any]) -> dict[str, str]:
    lg = lead(s)
    return {n: lg.claim_status(c) for n, c in s["claims"].items()}


def test_a_shared_failure_counts_the_pieces_that_pass_in_this_reverify(tmp_path: Path, db_url: str,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """External review of PR #78 (P1): with failures of one kind on other pieces in the ledger, `--piece p1` alone
    invalidated p1's failure and verified it, though p2 and p3 never ran. The evidence is now the pieces that pass in
    the same reverify."""
    s = db_outage(tmp_path, db_url, monkeypatch, [("d1", 63, False), ("d2", 40, False), ("d3", 41, False),
                                                  ("d4", 45, False)])
    out = cli(s, "lead", "--json", "check", "reverify", "--state", "rerun_mismatch", "--piece", "d1",
              "--invalidate-environment")
    assert "--piece and --state" in out.stdout + out.stderr
    out = cli(s, "lead", "--json", "check", "reverify", "--piece", "d1", "--invalidate-environment")
    [d1] = json.loads(out.stdout)["pieces"]
    assert d1["result"] == "pass" and d1["evidence"] == {} and d1["decision"] is None and len(d1["left"]) == 1
    assert statuses(s)["d1"] == "proposed"
    out = cli(s, "lead", "--json", "check", "reverify", "--state", "rerun_mismatch", "--invalidate-environment")
    assert out.returncode == 0, out.stdout + out.stderr
    assert set(statuses(s).values()) == {"verified"}  # each passes beside 3 others that failed this way


def test_pieces_that_still_fail_are_no_evidence(tmp_path: Path, db_url: str,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    s = db_outage(tmp_path, db_url, monkeypatch, [("d1", 63, False), ("d2", 40, False), ("d3", 41, True),
                                                  ("d4", 45, True)])
    out = cli(s, "lead", "--json", "check", "reverify", "--state", "rerun_mismatch", "--invalidate-environment")
    by = {p["piece"]: p for p in json.loads(out.stdout)["pieces"]}
    assert {n: p["result"] for n, p in by.items()} == {"d1": "pass", "d2": "pass", "d3": "fail", "d4": "fail"}
    assert set(statuses(s).values()) == {"proposed"}  # one other piece passing is not three


def test_an_earlier_failure_of_the_same_kind_is_not_the_shared_one(tmp_path: Path, db_url: str,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """External review of PR #78 (P1): a failure older than the newest refutation that reduces to the same kind (a
    first OperationalError followed by this piece's own failures) was invalidated with it."""
    s = db_outage(tmp_path, db_url, monkeypatch, [(f"d{i}", 40 + i, False) for i in range(1, 5)])
    lg = lead(s)
    older = _refute(s, "d1", "unit:tests/test_db.py::test_00:OperationalError +20 more #abcd0000")
    newest = _refute(s, "d1", "unit:tests/test_db.py::test_00:OperationalError +41 more #00000000")  # as the first
    out = cli(s, "lead", "--json", "check", "reverify", "--state", "rerun_mismatch", "--invalidate-environment")
    by = {p["piece"]: p for p in json.loads(out.stdout)["pieces"]}
    assert by["d1"]["decision"] is None and len(by["d1"]["evidence"]) == 2 and len(by["d1"]["left"]) == 1
    assert statuses(s) == {"d1": "proposed", "d2": "verified", "d3": "verified", "d4": "verified"}
    invalidated = {r["target_id"] for r in lg.sql_internal(
        "SELECT target_id FROM benchbook.decisions WHERE project_id = %s AND new_status = 'invalidated'",
        (lg.project_id,))}
    assert older not in invalidated and newest not in invalidated


def _invalidate_as_a_cut_off_reverify(s: dict[str, Any], name: str, keep: int = 0) -> None:
    lg = lead(s)
    sha = git(s["repo"], "rev-parse", name)
    runs = lg.sql_internal(
        "SELECT DISTINCT e.id, e.created_at FROM benchbook.links k"
        " JOIN benchbook.experiments_valid e ON e.id = k.src_id"
        " WHERE k.project_id = %s AND k.relation = 'refutes' AND k.dst_id = %s ORDER BY e.created_at",
        (lg.project_id, s["claims"][name]))
    assert sha
    for r in runs[keep:]:
        lg.decide(r["id"], "invalidated", "environment", "reverify: passes now; the failure is environment suspected")


@pytest.mark.parametrize("keep", [0, 1], ids=["after-the-last-invalidation", "after-some"])
def test_a_reverify_cut_off_before_deciding_finishes_on_the_next(setup: dict[str, Any], keep: int) -> None:
    """External review of PR #78 (P1): a reverify stopped after invalidating the last failed run and before deciding
    left a piece `re-run not decided`, out of the default; even named with --piece it exited 0 with nothing decided."""
    s = setup
    if keep:
        _refute(s, "p1", OUTAGE)  # two failed runs, the second still valid after the cut
    assert cli(s, "lead", "check", "reverify").returncode == 0  # the passing runs, recorded
    _invalidate_as_a_cut_off_reverify(s, "p1", keep)
    lg = lead(s)
    states = {r["piece"]: r["state"] for r in code_status.pieces(lg)}
    assert states["p1"] == ("rerun_undecided" if not keep else "rerun_mismatch")
    out = cli(s, "lead", "--json", "check", "reverify", "--invalidate-environment")
    by = {p["piece"]: p for p in json.loads(out.stdout)["pieces"]}
    assert by["p1"]["decision"] == "verified", out.stdout
    assert statuses(s)["p1"] == "verified"


def test_two_leads_finishing_at_once_decide_once(setup: dict[str, Any]) -> None:
    s = setup
    lead(s, "lead-2").propose_claim("note", "registers lead-2 as orchestrator")
    procs = [subprocess.Popen([*CLI, "--agent", name, "--json", "check", "reverify", "--invalidate-environment"],
                              cwd=s["repo"], env=s["env"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for name in ("lead", "lead-2")]
    outs = [p.communicate(timeout=300) for p in procs]
    assert all(p.returncode == 0 for p in procs), outs
    lg = lead(s)
    assert {n: statuses(s)[n] for n in ("p1", "p2", "p3")} == {"p1": "verified", "p2": "verified", "p3": "verified"}
    verified = lg.sql_internal("SELECT target_id, count(*) AS n FROM benchbook.decisions WHERE project_id = %s"
                               " AND new_status = 'verified' GROUP BY target_id", (lg.project_id,))
    assert sorted(r["n"] for r in verified) == [1, 1, 1]


def test_an_explicit_state_takes_the_pieces_status_shows_in_it(setup: dict[str, Any]) -> None:
    """External review of PR #78 (P2): after a reverify without the flag status showed 4 mismatches, and
    `--state rerun_mismatch` re-ran only 1: the other 3 were taken as environment suspected inside."""
    s = setup
    cli(s, "lead", "check", "reverify")
    lg = lead(s)
    assert code_status.counts(lg)["rerun_mismatch"] == 4
    out = cli(s, "lead", "--json", "check", "reverify", "--state", "rerun_mismatch")
    assert len(json.loads(out.stdout)["pieces"]) == 4
