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
    assert "the failure was shared by 3 pieces" in commands[0]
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
                               "base)")
    assert {n: lg.claim_status(c) for n, c in s["claims"].items()} == {
        "p1": "verified", "p2": "verified", "p3": "verified", "bad": "proposed"}
    counts = code_status.counts(lg)
    assert (counts["verified"], counts["rerun_mismatch"], counts["rerun_environment"]) == (3, 1, 0)
    why = lg.sql_internal("SELECT rationale, oracle FROM benchbook.decisions WHERE project_id = %s"
                          " AND target_type = 'experiment'", (lg.project_id,))
    assert [(r["oracle"], r["rationale"]) for r in why] == [
        ("environment", "reverify: passes now; the failure was shared by 3 pieces")] * 3


def test_the_flag_needs_a_lead(setup: dict[str, Any]) -> None:
    s = setup
    Ledger.open(project=s["project"], agent="impl-b", role="worker", database_url=s["db_url"]).propose_claim(
        "note", "registers impl-b as a worker")
    out = cli(s, "impl-b", "check", "reverify", "--invalidate-environment")
    assert out.returncode != 0 and "only orchestrator or human" in out.stderr + out.stdout
    lg = lead(s)
    assert {lg.claim_status(c) for c in s["claims"].values()} == {"proposed"}
    assert code_status.counts(lg)["rerun_environment"] == 3  # nothing ran
