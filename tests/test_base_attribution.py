"""Work order 6, W2: a failed re-run says whether each failing JUnit check fails the same way at the base, so a piece
stacked on a broken one reads as "fails at its base too" and not as its own failure. Shown only: the verdict stays."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from benchbook import Ledger
from benchbook.checks import verify as checks
from benchbook.checks.declarations import record_piece_base
from benchbook.code import status as code_status
from benchbook.packs.code.brief import compile_brief
from tests.conftest import git, make_project, make_repo, piece

TEST_A = 'def test_a():\n    assert open("a.txt").read().strip() == "ok"\n'
TEST_C = 'def test_c():\n    assert open("c.txt").read().strip() == "ok"\n'


@pytest.fixture
def stacked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, str]]:
    """main passes every check; lower breaks test_a; upper (on lower) changes another file; own (on main) breaks
    test_c."""
    (tmp_path / "vtmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "vtmp"))
    repo = make_repo(tmp_path / "repo")
    for path, text in (("impl.txt", "fixed\n"), ("a.txt", "ok\n"), ("c.txt", "ok\n"), ("tests/test_a.py", TEST_A),
                       ("tests/test_c.py", TEST_C)):
        (repo / path).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "clean main")
    shas = {"lower": piece(repo, "lower", {"a.txt": "broken\n"})}
    for name in ("upper", "upper-cli", "upper-retry"):
        shas[name] = piece(repo, name, {f"{name}.txt": "x\n"}, start="lower")
    shas["own"] = piece(repo, "own", {"c.txt": "broken\n"})
    return repo, shas


@pytest.fixture
def lead(db_url: str) -> Ledger:
    name = make_project(db_url, metric="checks_passed", direction="max", pack="code",
                        settings={"partition_key": "piece"})
    return Ledger.open(project=name, agent="lead", role="orchestrator", database_url=db_url)


def test_a_piece_on_a_broken_base_fails_at_its_base_too(stacked: tuple[Path, dict[str, str]], lead: Ledger) -> None:
    repo, shas = stacked
    for name in ("upper", "upper-retry"):
        record_piece_base(lead, name, "lower", shas["lower"])
    record_piece_base(lead, "own", "main", git(repo, "rev-parse", "main"))
    runs = {}
    for name in ("upper", "own"):
        runs[name] = checks.verify(lead, name, shas[name], repo=repo, reported_by="impl")
    # --base names the same commit, but only a base a lead recorded for the piece moves it out of the red count
    runs["upper-cli"] = checks.verify(lead, "upper-cli", shas["upper-cli"], repo=repo, reported_by="impl",
                                      base="lower")
    runs["upper-retry"] = checks.verify(lead, "upper-retry", shas["upper-retry"], repo=repo, reported_by="impl",
                                        retry=True)

    for name, (_v, rec) in runs.items():  # the run refutes the piece's report, whatever its base does
        assert rec.relation == "refutes" and lead.claim_status(rec.claim_id) == "proposed", name
        assert rec.outcome is not None and rec.outcome.decision is None
    upper = runs["upper"][0]
    assert upper.base_attribution == {"merge_base": shas["lower"], "source": "piece",
                                      "checks": {"unit": "fails_at_base"}}
    assert runs["upper-cli"][0].base_attribution == {**upper.base_attribution, "source": "cli"}
    retried = runs["upper-retry"][0]
    assert retried.retry == checks.RETRY_FAILED and retried.base_attribution == upper.base_attribution
    own = runs["own"][0]
    assert own.base_attribution is not None and own.base_attribution["checks"] == {"unit": "passes_at_base"}
    stored = lead.sql_internal("SELECT metrics FROM benchbook.experiments WHERE id = %s",
                               (runs["upper"][1].experiment_id,))[0]["metrics"]
    assert stored["base_attribution"] == upper.base_attribution

    counts = code_status.counts(lead)
    assert (counts["rerun_base"], counts["rerun_mismatch"]) == (2, 2)  # upper, upper-retry; own, upper-cli
    states = {r["piece"]: r["state"] for r in code_status.pieces(lead)}
    assert states == {"upper": "rerun_base", "upper-retry": "rerun_base", "upper-cli": "rerun_mismatch",
                      "own": "rerun_mismatch"}
    lines = compile_brief(lead, None, 4000, log=False).splitlines()
    # the three share one failure; two failed at the base a lead recorded, as status counts them (external review of
    # PR #78: the brief also counted --base, which status does not)
    [grouped] = [x for x in lines if "same failure on 3 pieces" in x]
    assert grouped.endswith(" · 2 of 3 claims fail at their base too") and "environment" not in grouped
    rerun = [x for x in lines if x.startswith("- upper ") or x.startswith("- own ")]
    assert sum(f"fails at its base {shas['lower'][:12]} too" in x for x in rerun) == 1, rerun  # upper; own passes there
    [mine] = [x for x in lines if " on own: " in x]
    assert "fails at its base" not in mine


def test_the_base_runs_of_the_test_count_are_reused(stacked: tuple[Path, dict[str, str]], lead: Ledger,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of work order 6: a failed re-run that changed guarded files ran its failing checks at the merge-base for
    the test count and then again for the base attribution: a whole suite more per red re-run."""
    from benchbook.checks import baseline as base_module

    repo, shas = stacked
    sha = piece(repo, "upper-tests", {"tests/test_new.py": "def test_new():\n    assert True\n"}, start="lower")
    record_piece_base(lead, "upper-tests", "lower", shas["lower"])
    calls: list[list[str]] = []
    real = base_module.baseline

    def counting(repo_: Path, b: object, specs: list[object], env: object = None) -> object:
        calls.append([s.name for s in specs])  # type: ignore[attr-defined]
        return real(repo_, b, specs, env)  # type: ignore[arg-type]

    monkeypatch.setattr(base_module, "baseline", counting)
    v, _ = checks.verify(lead, "upper-tests", sha, repo=repo, reported_by="impl")
    assert v.integrity.guard_files and v.integrity.tests_before is not None  # the count ran at the base
    assert v.base_attribution is not None and v.base_attribution["checks"] == {"unit": "fails_at_base"}
    assert sum("unit" in c for c in calls) == 1, calls


def _stop_at_the_base(monkeypatch: pytest.MonkeyPatch) -> None:
    """SIGTERM while the base comparison runs (and nothing else runs at the base in these pieces)."""
    import signal

    from benchbook.checks import baseline as base_module
    from benchbook.core.runner import Interrupted

    monkeypatch.setattr(base_module, "baseline", lambda *a, **k: ({}, Interrupted(signal.SIGTERM)))


@pytest.mark.parametrize("retry", [False, True], ids=["check-verify", "automatic-retry"])
def test_an_interrupted_base_comparison_keeps_the_finished_run(stacked: tuple[Path, dict[str, str]], lead: Ledger,
                                                               monkeypatch: pytest.MonkeyPatch, retry: bool) -> None:
    """External review of PR #78 (P2): SIGTERM during the base comparison, which is shown only, recorded the finished
    failing run as run_status error with no refutes link; on the retry path the finished retry was not recorded."""
    from benchbook.core.runner import Interrupted

    repo, shas = stacked
    record_piece_base(lead, "upper", "lower", shas["lower"])
    claim = lead.as_agent("impl").propose_claim("completion", "upper done", payload={
        "piece": "upper", "commit": shas["upper"]}, tags=["piece:upper", f"commit:{shas['upper']}"])
    _stop_at_the_base(monkeypatch)
    with pytest.raises(Interrupted) as stopped:
        checks.verify(lead, "upper", shas["upper"], repo=repo, claim=str(claim.id), retry=retry)
    assert "only the comparison with the base was interrupted" in "\n".join(stopped.value.__notes__)
    runs = lead.sql_internal("SELECT e.id, e.run_status, e.metrics FROM benchbook.experiments e WHERE e.project_id = %s"
                             " ORDER BY e.created_at", (lead.project_id,))
    assert [r["run_status"] for r in runs] == ["ok"] * (2 if retry else 1)
    assert "base_attribution" not in runs[-1]["metrics"]
    refutes = lead.sql_internal("SELECT src_id FROM benchbook.links WHERE project_id = %s AND relation = 'refutes'"
                                " AND dst_id = %s", (lead.project_id, claim.id))
    assert runs[-1]["id"] in {r["src_id"] for r in refutes}


def test_t03s_base_run_is_reused(stacked: tuple[Path, dict[str, str]], lead: Ledger,
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """External review of PR #78 (P2): with the implementer's own pass on record, T03 ran the failing check at the
    base, and the base comparison ran it there again."""
    from benchbook.checks import baseline as base_module
    from benchbook.config import load

    repo, shas = stacked
    record_piece_base(lead, "own", "main", git(repo, "rev-parse", "main"))
    lead.as_agent("impl").record_experiment(
        {"piece": "own", "checks": ["unit"]},
        {"checks_passed": 1, "checks_total": 1, "checks": {"unit": "ok"}, "checks_declared": ["unit"],
         "failure_signature": None, "via": "check-run", "worktree_dirty": False,
         "check_definitions": {"unit": load(repo).checks["unit"].definition}}, code_ref=shas["own"])
    calls: list[list[str]] = []
    real = base_module.baseline

    def counting(repo_: Path, b: object, specs: list[object], env: object = None) -> object:
        calls.append([s.name for s in specs])  # type: ignore[attr-defined]
        return real(repo_, b, specs, env)  # type: ignore[arg-type]

    monkeypatch.setattr(base_module, "baseline", counting)
    v, _ = checks.verify(lead, "own", shas["own"], repo=repo, reported_by="impl")
    assert v.environment is None and v.base_attribution is not None
    assert v.base_attribution["checks"] == {"unit": "passes_at_base"}
    assert calls == [["unit"]], calls


def test_a_base_that_cannot_be_prepared_is_tried_once(stacked: tuple[Path, dict[str, str]], lead: Ledger,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    from benchbook.checks.baseline import BaseRuns
    from benchbook.checks.declarations import read_base

    repo, shas = stacked
    calls = []
    monkeypatch.setattr("benchbook.checks.baseline.baseline", lambda *a: calls.append(a) or ({}, None))
    b = read_base(repo, "lower", shas["upper"], lambda: None, "cli", "lower")
    runs = BaseRuns()
    for _ in range(2):
        assert runs.get(repo, b, [b.checks["unit"]], None) == ({}, None)
    assert len(calls) == 1 and runs.unprepared


def test_the_brief_keeps_the_base_note_after_the_implementers_own_run(stacked: tuple[Path, dict[str, str]],
                                                                       lead: Ledger) -> None:
    """External review of PR #78 (P2): the brief read the base note from the newest attempt of the commit, so an
    implementer's own run recorded after the refutation took it away while status still counted the piece."""
    repo, shas = stacked
    record_piece_base(lead, "upper", "lower", shas["lower"])
    checks.verify(lead, "upper", shas["upper"], repo=repo, reported_by="impl")
    lead.as_agent("impl").record_experiment(
        {"piece": "upper", "checks": ["unit", "value"]},
        {"checks_passed": 1, "checks_total": 2, "checks": {"unit": "fail", "value": "ok"},
         "checks_declared": ["unit", "value"], "failure_signature": "unit:tests.test_a::test_a:AssertionError",
         "via": "check-run", "worktree_dirty": False}, code_ref=shas["upper"])
    assert code_status.counts(lead)["rerun_base"] == 1
    [line] = [x for x in compile_brief(lead, None, 4000, log=False).splitlines() if x.startswith("- upper ")]
    assert f"fails at its base {shas['lower'][:12]} too" in line


def test_a_passing_run_runs_nothing_at_the_base(stacked: tuple[Path, dict[str, str]], lead: Ledger,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    repo, shas = stacked
    ran = []
    monkeypatch.setattr(checks, "base_attribution", lambda *a: ran.append(a) or (None, None))
    v, rec = checks.verify(lead, "main-only", git(repo, "rev-parse", "main"), repo=repo, reported_by="impl",
                           base="main")
    assert v.base_attribution is None and v.all_passed
