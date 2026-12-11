"""The baseline a rerun must beat (decide verified by oracle rerun, replication rule), on the SciFact swarm's own runs
(tests/fixtures/scifact_rerun.json, from the owner's results/ledger.jsonl): the lead refused three reproduced claims
because the default baseline was a single lucky run of another configuration."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from benchbook import Ledger
from benchbook.core.ids import short
from benchbook.core.ledger import baseline_text
from benchbook.core.lookup import render
from benchbook.errors import InvalidTransition, ValidationFailed

from .conftest import make_project
from .test_dedup_mode import notify_project  # noqa: F401 - fixture

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "scifact_rerun.json").read_text(encoding="utf-8"))
HYDE = FIXTURE["hyde_first_stage"]  # HyDE concat + bge-base, seeds 0-3, mean 0.79901: the first stage all three beat
REFUSED = ("c:5df8add0", "c:153a3ce0", "c:4a1d242d")


class Swarm:
    """One project holding every successful run of the swarm, recorded in the same order by the same agents with the
    same seeds, and the four claims the lead decided by rerun, each 'supported' with the lead's evidence."""

    def __init__(self, db_url: str):
        p = FIXTURE["project"]
        self.pid = make_project(db_url, metric=p["metric"], direction=p["direction"], epsilon=p["epsilon"])
        self.lead = Ledger.open(project=self.pid, agent="lead", database_url=db_url)
        self.ids: dict[str, Any] = {}
        agents: dict[str, Ledger] = {}
        for e in FIXTURE["experiments"]:
            if e["author"] not in agents:
                agents[e["author"]] = Ledger.open(project=self.pid, agent=e["author"], database_url=db_url)
            r = agents[e["author"]].record_experiment(e["config"], {p["metric"]: e["value"]}, seed=e["seed"])
            assert r.id is not None, e["ref"]
            self.ids[e["ref"]] = r.id
        self.claims: dict[str, Any] = {}
        for ref, c in FIXTURE["claims"].items():
            claim = agents[c["author"]].propose_claim("observation", f"SciFact claim {ref}")
            self.lead.decide(claim.id, "supported", "metric", "first runs", self.e(c["supported_evidence"]))
            self.claims[ref] = claim.id

    def e(self, refs: list[str]) -> list[Any]:
        return [self.ids[r] for r in refs]

    def check(self, claim: str, baseline: list[str] | None = None) -> dict[str, Any]:
        return self.lead.check_rerun(self.claims[claim], self.e(FIXTURE["claims"][claim]["rerun_evidence"]),
                                     baseline_ids=self.e(baseline) if baseline else None)


@pytest.fixture(scope="module")
def swarm(db_url: str) -> Swarm:
    return Swarm(db_url)


def test_the_default_baseline_is_the_best_replicated_config_before_the_original(swarm: Swarm) -> None:
    """The swarm refused all three against single runs (0.82191, 0.82695). The default now compares with the best
    configuration that had rerun_min_seeds seeds before the original: the HyDE first stage (n=4) for two of them,
    and says which better single run it set aside."""
    for claim, single in (("c:5df8add0", "e:3a0c5319"), ("c:4a1d242d", "e:50cc1fff")):
        check = swarm.check(claim)
        assert check["baseline"] == pytest.approx(0.7990075) and check["baseline_n"] == 4
        assert check["baseline_source"] == "best replicated config before the original"
        held = FIXTURE["experiments"][[e["ref"] for e in FIXTURE["experiments"]].index(single)]
        assert check["set_aside"] == {"id": str(swarm.ids[single]), "value": pytest.approx(held["value"])}
        aside = f"set aside {short('experiment', swarm.ids[single])} {held['value']:.6g} (fewer seeds)"
        source = "best replicated config before the original"
        assert baseline_text(check) == f"{check['baseline']:.6g} ({source}, n 4); {aside}"
    # c:153a3ce0's original ran before the HyDE first stage had its third seed: no replicated config yet, so the
    # best single run stays the baseline; baseline_ids is the way to name the comparison (see below)
    with pytest.raises(InvalidTransition, match="the baseline 0.82191 "):
        swarm.check("c:153a3ce0")
    old = swarm.check("c:21db3622")  # verified in the swarm against 0.76098, and still is
    assert old["baseline"] == pytest.approx(0.76098) and old["baseline_n"] == 1 and "set_aside" not in old


def test_without_a_replicated_config_the_best_single_run_is_the_baseline(split: tuple[Ledger, Ledger, Ledger]) -> None:
    """Replicated configs of another partition do not count; single runs behave as before."""
    lead, w1, w2 = split
    for s in range(3):
        w1.record_experiment({"m": "A", "split": "holdout"}, {"score": 0.9}, seed=s)
    single = w2.record_experiment({"m": "S", "split": "dev"}, {"score": 0.52}, seed=0).id
    w2.record_experiment({"m": "S", "split": "dev"}, {"score": 0.51}, seed=1)  # 2 seeds: not yet established
    runs = [w.record_experiment({"m": "B", "split": "dev"}, {"score": 0.6}, seed=s).id
            for w, s in ((w1, 0), (w2, 1), (w2, 2))]
    claim = w1.propose_claim("observation", "B beats S").id
    lead.decide(claim, "supported", "metric", "first run", [runs[0]])
    check = lead.check_rerun(claim, runs)
    assert check["baseline"] == pytest.approx(0.52) and check["baseline_source"] == "best earlier result"
    assert check["baseline_n"] == 1 and check["baseline_id"] == str(single)


@pytest.mark.parametrize(("claim", "mean"), [("c:5df8add0", 0.81581), ("c:153a3ce0", 0.8159825),
                                             ("c:4a1d242d", 0.82558)])
def test_baseline_ids_compare_the_reruns_with_the_configuration_the_claim_beats(swarm: Swarm, claim: str,
                                                                                mean: float) -> None:
    check = swarm.check(claim, HYDE)
    assert check["mean"] == pytest.approx(mean)
    assert check["baseline"] == pytest.approx(0.7990075) and check["baseline_source"] == "decision baseline_ids"
    assert check["baseline_n"] == 4 and check["baseline_ids"] == [str(i) for i in swarm.e(HYDE)]
    paired = check["paired"]  # the same seeds side by side: better on every one (for the reader, not the verdict)
    assert paired["n"] == 4 and paired["positive"] == 4 and paired["mean_diff"] > 0.013


def test_a_verified_decision_shows_what_it_was_compared_with(swarm: Swarm) -> None:
    claim = swarm.claims["c:4a1d242d"]
    evidence = swarm.e(FIXTURE["claims"]["c:4a1d242d"]["rerun_evidence"])
    swarm.lead.decide(claim, "verified", "rerun", "beats the HyDE first stage", evidence, baseline_ids=swarm.e(HYDE))
    got = swarm.lead.get(claim)
    against = got["decisions"][-1]["against"]
    assert against == f"{', '.join(short('experiment', i) for i in swarm.e(HYDE))} (mean {0.7990075:.6g}, n 4)"
    assert f"against {against}" in render(got)
    supported = got["decisions"][0]
    assert supported["status"] == "supported" and "against" not in supported


def test_baseline_ids_must_be_one_other_configuration(swarm: Swarm) -> None:
    other = short("experiment", swarm.ids["e:75932794"])  # HyDE with bge-small instead of bge-base
    with pytest.raises(InvalidTransition, match=f"not one configuration.*: {other} differ"):
        swarm.check("c:5df8add0", [*HYDE, "e:75932794"])
    own = FIXTURE["claims"]["c:5df8add0"]["rerun_evidence"]
    with pytest.raises(InvalidTransition, match="the evidence's own configuration"):
        swarm.check("c:5df8add0", own)


@pytest.fixture
def split(db_url: str) -> tuple[Ledger, Ledger, Ledger]:
    """A small project with partition_key split: lead, w1, w2."""
    pid = make_project(db_url, settings={"partition_key": "split"})
    return tuple(Ledger.open(project=pid, agent=a, database_url=db_url)  # type: ignore[return-value]
                 for a in ("lead", "w1", "w2"))


def _claim(lead: Ledger, w1: Ledger, w2: Ledger) -> tuple[Any, list[Any], list[Any]]:
    base = [w1.record_experiment({"m": "A", "split": "dev"}, {"score": 0.5}, seed=s).id for s in range(3)]
    runs = [w.record_experiment({"m": "B", "split": "dev"}, {"score": 0.6}, seed=s).id
            for w, s in ((w1, 0), (w2, 1), (w2, 2))]
    claim = w1.propose_claim("observation", "B beats A").id
    lead.decide(claim, "supported", "metric", "first run", [runs[0]])
    return claim, runs, base


def test_baseline_ids_stay_in_the_partition_and_must_be_valid_successful_runs(
        split: tuple[Ledger, Ledger, Ledger]) -> None:
    lead, w1, w2 = split
    claim, runs, base = _claim(lead, w1, w2)
    assert lead.check_rerun(claim, runs, baseline_ids=base)["baseline"] == pytest.approx(0.5)
    holdout = w1.record_experiment({"m": "A", "split": "holdout"}, {"score": 0.4}, seed=0).id
    with pytest.raises(InvalidTransition, match="is in partition holdout, the original in dev"):
        lead.check_rerun(claim, runs, baseline_ids=[holdout])
    failed = w1.record_experiment({"m": "C", "split": "dev"}, {}, run_status="error", seed=0).id
    with pytest.raises(InvalidTransition, match=f"{short('experiment', failed)} is not a successful run"):
        lead.check_rerun(claim, runs, baseline_ids=[failed])
    lead.decide(base[2], "invalidated", "human", "evaluator bug")
    with pytest.raises(InvalidTransition, match=f"{short('experiment', base[2])} is invalidated"):
        lead.check_rerun(claim, runs, baseline_ids=base)


def test_baseline_ids_belong_to_a_verified_decision_by_rerun_only(split: tuple[Ledger, Ledger, Ledger],
                                                                  db_url: str) -> None:
    lead, w1, w2 = split
    claim, runs, base = _claim(lead, w1, w2)
    with pytest.raises(ValidationFailed, match="baseline_ids: only for a claim's verified decision by oracle rerun"):
        lead.decide(claim, "verified", "metric", "r", runs, baseline_ids=base)
    with pytest.raises(ValidationFailed, match="baseline_ids: only"):
        lead.decide(claim, "refuted", "rerun", "r", runs, baseline_ids=base)
    with pytest.raises(ValidationFailed, match="baseline_ids: only"):
        lead.decide(base[0], "invalidated", "human", "r", baseline_ids=base)
    code = Ledger.open(project=make_project(db_url, pack="code"), agent="lead", database_url=db_url)
    with pytest.raises(ValidationFailed, match="rule all_pass"):  # completions are verified by all_pass
        code.decide("c:00000000", "verified", "rerun", "r", [], baseline_ids=["e:00000000"])


def test_decide_takes_baseline_from_the_command_line(split: tuple[Ledger, Ledger, Ledger], db_url: str,
                                                     tmp_path: Path) -> None:
    lead, w1, w2 = split
    claim, runs, base = _claim(lead, w1, w2)
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "BENCHBOOK_PROJECT": lead.project_id,
           "BENCHBOOK_AGENT": "lead"}

    def cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "benchbook.cli", *args], capture_output=True, text=True,
                              cwd=tmp_path, env=env, timeout=120)

    ids = ",".join(short("experiment", i) for i in base)
    r = cli("decide", short("claim", claim), "verified", "--oracle", "rerun", "--rationale", "B beats A",
            "--evidence", ",".join(str(i) for i in runs), "--baseline", ids)
    assert r.returncode == 0, r.stderr
    shown = cli("get", short("claim", claim)).stdout
    assert f"against {ids.replace(',', ', ')} (mean 0.5, n 3)" in shown


# refusal messages ----------------------------------------------------------------------------------
def test_a_refusal_names_the_baseline_and_the_way_to_name_the_comparison(swarm: Swarm) -> None:
    """The swarm's message said "Decide refuted or inconclusive instead" for claims that beat what they claimed to."""
    with pytest.raises(InvalidTransition) as e:
        swarm.check("c:153a3ce0")
    single = short("experiment", swarm.ids["e:3a0c5319"])
    assert str(e.value).startswith(f"verified needs the reruns to beat the baseline 0.82191 (best earlier result, "
                                   f"n=1: {single}) by epsilon 0.002; mean 0.81598")
    assert "This does not show the claim wrong" in str(e.value) and "baseline_ids" in str(e.value)
    assert "refuted" not in str(e.value)


def test_a_refusal_shows_the_single_run_it_set_aside(split: tuple[Ledger, Ledger, Ledger]) -> None:
    lead, w1, w2 = split
    strong = w2.record_experiment({"m": "S", "split": "dev"}, {"score": 0.7}, seed=0).id
    claim, runs, base = _claim(lead, w1, w2)  # A (3 seeds, 0.5) before the claim's config B (0.6)
    weak = [w1.record_experiment({"m": "B", "split": "dev"}, {"score": 0.35}, seed=s).id for s in (3, 4, 5)]
    with pytest.raises(InvalidTransition) as e:
        lead.check_rerun(claim, [*runs, *weak])  # mean 0.475 over 6 runs does not beat A's 0.5
    text = str(e.value)
    assert "(best replicated config before the original, n=3)" in text
    assert text.endswith(f"Set aside: {short('experiment', strong)} 0.7, a better single run of a configuration with "
                         "fewer than 3 seeds.")


def test_a_refusal_against_named_runs_says_so(split: tuple[Ledger, Ledger, Ledger]) -> None:
    lead, w1, w2 = split
    claim, runs, base = _claim(lead, w1, w2)
    better = [w2.record_experiment({"m": "C", "split": "dev"}, {"score": 0.9}, seed=s).id for s in range(3)]
    with pytest.raises(InvalidTransition) as e:
        lead.check_rerun(claim, runs, baseline_ids=better)
    names = ", ".join(short("experiment", i) for i in better)
    assert f"(the runs this decision named ({names}, n=3))" in str(e.value)
    assert "does not reproduce against the runs it was compared with" in str(e.value)


def test_bad_evidence_is_listed_by_id_and_cause(split: tuple[Ledger, Ledger, Ledger]) -> None:
    """The swarm's lead put holdout runs in the evidence and got "needs valid successful experiment evidence with the
    same config and code reference", naming no run."""
    lead, w1, w2 = split
    claim, runs, base = _claim(lead, w1, w2)
    holdout = w2.record_experiment({"m": "B", "split": "holdout"}, {"score": 0.6}, seed=0).id
    failed = w2.record_experiment({"m": "B", "split": "dev"}, {}, run_status="error", seed=7).id
    lead.decide(runs[2], "invalidated", "human", "evaluator bug")
    with pytest.raises(InvalidTransition) as e:
        lead.check_rerun(claim, [*runs, holdout, failed])
    text = str(e.value)
    assert f"not successful: {short('experiment', failed)} (error)" in text
    assert f"invalidated: {short('experiment', runs[2])}" in text
    assert f"another config or code_ref than the rest: {short('experiment', holdout)}" in text
    assert text.endswith("Holdout and baseline runs belong in baseline_ids or the rationale, not in the evidence.")


# review findings ------------------------------------------------------------------------------------
def test_get_reads_a_decision_whose_oracle_detail_is_not_an_object(split: tuple[Ledger, Ledger, Ledger]) -> None:
    """Review: decide stores whatever JSON --oracle-detail parses; showing what a decision was compared with must not
    break reading the claim."""
    lead, w1, w2 = split
    claim = w1.propose_claim("observation", "B is fine").id
    lead.decide(claim, "supported", "metric", "measured", oracle_detail=["seed0", "seed1"])  # type: ignore[arg-type]
    got = lead.get(claim)
    assert "against" not in got["decisions"][0] and "supported" in render(got)



@pytest.mark.parametrize("named", [True, False])
def test_invalidating_a_baseline_run_flags_the_verified_claim(split: tuple[Ledger, Ledger, Ledger],
                                                              named: bool) -> None:
    """Review: a claim verified against a run that was later invalidated stayed verified with evidence_invalidated
    false, and in v_partition_best: the baseline ids were only in oracle_detail. rerun_check.baseline_runs lists the
    runs the baseline came from, and v_claim_status reads it."""
    lead, w1, w2 = split
    claim, runs, base = _claim(lead, w1, w2)
    d = lead.decide(claim, "verified", "rerun", "beats A", runs, baseline_ids=base if named else None)
    [row] = lead.sql_internal("SELECT oracle_detail FROM benchbook.decisions WHERE id=%s", (d.id,))
    assert row["oracle_detail"]["rerun_check"]["baseline_runs"] == [str(i) for i in base]
    assert lead.get(claim)["status"]["evidence_invalidated"] is False
    lead.decide(base[1], "invalidated", "human", "evaluator bug")
    assert lead.get(claim)["status"]["evidence_invalidated"] is True


def test_get_skips_a_comparison_it_cannot_read(split: tuple[Ledger, Ledger, Ledger]) -> None:
    """Review: oracle_detail is the caller's JSON for any oracle but a verified rerun; a rerun_check in it with
    baseline_ids 42 or a set_aside value "high" broke get and the viewer (TypeError, ValueError)."""
    lead, w1, w2 = split
    claim = w1.propose_claim("observation", "B is fine").id
    lead.decide(claim, "supported", "metric", "measured",
                oracle_detail={"rerun_check": {"baseline": 0.5, "baseline_ids": 42,
                                               "set_aside": {"id": "e:1", "value": "high"}}})
    got = lead.get(claim)
    assert "against" not in got["decisions"][0] and "supported" in render(got)
    assert baseline_text({"baseline": 0.5, "baseline_ids": 42, "baseline_n": "n"}) == "0.5 (baseline)"
    assert baseline_text({"baseline": 0.5, "baseline_source": "x", "set_aside": {"id": "e:1", "value": "high"}}) \
        == "0.5 (x)"


def test_empty_baseline_ids_are_refused_not_read_as_left_out(split: tuple[Ledger, Ledger, Ledger]) -> None:
    """Review: baseline_ids=[] decided against the default baseline without a word."""
    lead, w1, w2 = split
    claim, runs, base = _claim(lead, w1, w2)
    with pytest.raises(ValidationFailed, match="baseline_ids: empty"):
        lead.check_rerun(claim, runs, baseline_ids=[])
    with pytest.raises(ValidationFailed) as e:
        lead.check_rerun(claim, runs, baseline_ids=["e:0000dead", "e:0000beef"])
    assert "e:0000dead" in str(e.value) and "e:0000beef" in str(e.value)


def test_unknown_evidence_is_listed_with_the_other_causes(split: tuple[Ledger, Ledger, Ledger]) -> None:
    """Review: an evidence id that does not exist stopped at the first NotFound, so the other causes (an invalidated
    run here) were not reported."""
    lead, w1, w2 = split
    claim, runs, base = _claim(lead, w1, w2)
    lead.decide(runs[2], "invalidated", "human", "evaluator bug")
    for call in (lambda ev: lead.check_rerun(claim, ev),
                 lambda ev: lead.decide(claim, "verified", "rerun", "r", ev)):
        with pytest.raises(InvalidTransition) as e:
            call([*runs, "e:0000dead"])
        assert "not experiments of this project: e:0000dead" in str(e.value)
        assert f"invalidated: {short('experiment', runs[2])}" in str(e.value)


def test_huge_finite_scores_are_compared_not_crashed_on() -> None:
    """Review: three scores of 1e308 overflowed the named baseline's mean (an internal error), and a paired difference
    of 2e308 made a passing decision fail when it was stored (JSON has no Infinity). Pure functions: such scores in
    the shared test database overflow v_tried for every project in it, which is not this rule's to fix."""
    from benchbook.core.ledger import _mean, _paired

    assert _mean([1e308, 1e308, 1e308]) == pytest.approx(1e308) and _mean([0.5, 0.7]) == pytest.approx(0.6)
    top = [{"seed": s, "primary_value": 1e308} for s in range(3)]
    low = [{"seed": s, "primary_value": -1e308} for s in range(3)]
    assert _paired(top, low, True) is None
    assert _paired(top, top, True) == {"n": 3, "mean_diff": 0.0, "positive": 0}



def test_a_seed_run_many_times_counts_once_in_the_default_baseline(db_url: str, notify_project: str) -> None:  # noqa: F811
    """Review: in a notify-mode project a seed can run several times; the baseline is the mean of per-seed means, as
    its n counts seeds."""
    lead, w1, w2 = (Ledger.open(project=notify_project, agent=a, database_url=db_url) for a in ("lead", "w1", "w2"))
    for _ in range(4):
        w1.record_experiment({"m": "B"}, {"score": 0.8}, seed=0)
    for s in (1, 2):
        w1.record_experiment({"m": "B"}, {"score": 0.7}, seed=s)
    runs = [w.record_experiment({"m": "C"}, {"score": 0.75}, seed=s).id for w, s in ((w1, 0), (w2, 1), (w2, 2))]
    claim = w1.propose_claim("observation", "C beats B").id
    lead.decide(claim, "supported", "metric", "first run", [runs[0]])
    check = lead.check_rerun(claim, runs)
    assert check["baseline"] == pytest.approx((0.8 + 0.7 + 0.7) / 3) and check["baseline_n"] == 3



def test_a_run_without_a_seed_does_not_move_a_replicated_mean(split: tuple[Ledger, Ledger, Ledger]) -> None:
    """Review: A has three seeds at 0.50 and one run without a seed at 0.00; the default baseline said n=3 but averaged
    all four (0.375), and a claim at 0.45 was verified. The mean is over the same seeded runs its n counts."""
    lead, w1, w2 = split
    for s in range(3):
        w1.record_experiment({"m": "A", "split": "dev"}, {"score": 0.5}, seed=s)
    seedless = w1.record_experiment({"m": "A", "split": "dev"}, {"score": 0.0}).id
    runs = [w.record_experiment({"m": "B", "split": "dev"}, {"score": 0.45}, seed=s).id
            for w, s in ((w1, 0), (w2, 1), (w2, 2))]
    claim = w1.propose_claim("observation", "B beats A").id
    lead.decide(claim, "supported", "metric", "first run", [runs[0]])
    with pytest.raises(InvalidTransition, match=r"baseline 0.5 \(best replicated config before the original, n=3\)"):
        lead.check_rerun(claim, runs)
    more = [w2.record_experiment({"m": "B", "split": "dev"}, {"score": 0.7}, seed=s).id for s in (3, 4, 5)]
    check = lead.check_rerun(claim, [*runs, *more])  # mean 0.575, independent reruns 0.6
    assert check["baseline_n"] == 3 and str(seedless) not in check["baseline_runs"]


def test_runs_without_a_seed_still_count_as_single_runs(split: tuple[Ledger, Ledger, Ledger]) -> None:
    """The fallback path: runs without a seed never make a configuration replicated, but a better one is still the
    best single run when nothing is replicated, and is set aside when something is."""
    lead, w1, w2 = split
    solo = w1.record_experiment({"m": "S", "split": "dev"}, {"score": 0.55}).id
    runs = [w.record_experiment({"m": "B", "split": "dev"}, {"score": 0.6}, seed=s).id
            for w, s in ((w1, 0), (w2, 1), (w2, 2))]
    claim = w1.propose_claim("observation", "B beats S").id
    lead.decide(claim, "supported", "metric", "first run", [runs[0]])
    check = lead.check_rerun(claim, runs)
    assert check["baseline"] == pytest.approx(0.55) and check["baseline_n"] == 1
    assert check["baseline_id"] == str(solo) and check["baseline_runs"] == [str(solo)]
    lead2, v1, v2 = split
    base = [v1.record_experiment({"m": "A", "split": "test"}, {"score": 0.5}, seed=s).id for s in range(3)]
    lucky = v1.record_experiment({"m": "S", "split": "test"}, {"score": 0.9}).id
    more = [w.record_experiment({"m": "B", "split": "test"}, {"score": 0.6}, seed=s).id
            for w, s in ((v1, 0), (v2, 1), (v2, 2))]
    other = v1.propose_claim("observation", "B beats A on test").id
    lead2.decide(other, "supported", "metric", "first run", [more[0]])
    check = lead2.check_rerun(other, more)
    assert check["baseline"] == pytest.approx(0.5) and check["baseline_runs"] == [str(i) for i in base]
    assert check["set_aside"] == {"id": str(lucky), "value": pytest.approx(0.9)}



def test_a_stored_rerun_min_seeds_of_0_does_not_crash_the_default_baseline(db_url: str) -> None:
    """Review: with rerun_min_seeds 0, stored before settings were checked, a configuration with only runs without a
    seed counted as replicated with no mean, and the default baseline failed on it (TypeError when minimizing)."""
    pid = make_project(db_url, metric="loss", direction="min")
    lead, w1, w2 = (Ledger.open(project=pid, agent=a, database_url=db_url) for a in ("lead", "w1", "w2"))
    lead.sql_internal("UPDATE benchbook.projects SET settings = settings || '{\"rerun_min_seeds\": 0}'::jsonb"
                      " WHERE id=%s RETURNING id", (pid,))
    solo = w1.record_experiment({"m": "S"}, {"loss": 0.5}).id
    runs = [w.record_experiment({"m": "B"}, {"loss": 0.4}, seed=s).id for w, s in ((w1, 0), (w2, 1), (w2, 2))]
    claim = w1.propose_claim("observation", "B beats S").id
    lead.decide(claim, "supported", "metric", "first run", [runs[0]])
    check = lead.check_rerun(claim, runs)
    assert check["baseline"] == pytest.approx(0.5) and check["baseline_id"] == str(solo)


def test_an_empty_baseline_ids_is_ignored_where_it_does_not_apply(split: tuple[Ledger, Ledger, Ledger]) -> None:
    """Review: MCP clients send [] for an optional list; refusing [] on every decision blocked a supported decision
    by oracle human. Only a verified rerun, which would compare with it, refuses it."""
    lead, w1, w2 = split
    claim = w1.propose_claim("observation", "B is fine").id
    assert lead.decide(claim, "supported", "human", "read it", baseline_ids=[]).new_status == "supported"



@pytest.mark.parametrize("direction", ["max", "min"])
def test_the_same_score_never_beats_itself(db_url: str, direction: str) -> None:
    """Review: baseline and claim both scored 0.5000000000000001 on three seeds, epsilon 0; the SQL mean (numeric)
    rounded the baseline to 0.5 and the claim was verified. The means are computed in Python on the stored floats."""
    pid = make_project(db_url, metric="score", direction=direction, epsilon=0.0)
    lead, w1, w2 = (Ledger.open(project=pid, agent=a, database_url=db_url) for a in ("lead", "w1", "w2"))
    x = 0.5000000000000001
    base = [w1.record_experiment({"m": "A"}, {"score": x}, seed=s).id for s in range(3)]
    runs = [w.record_experiment({"m": "B"}, {"score": x}, seed=s).id for w, s in ((w1, 0), (w2, 1), (w2, 2))]
    claim = w1.propose_claim("observation", "B beats A").id
    lead.decide(claim, "supported", "metric", "first run", [runs[0]])
    for named in (None, base):
        with pytest.raises(InvalidTransition, match="verified needs the reruns to beat the baseline"):
            lead.check_rerun(claim, runs, baseline_ids=named)


def test_the_mean_holds_at_the_float_limit() -> None:
    """Review: three of sys.float_info.max overflowed _mean's fallback too. Equal values are their own mean exactly."""
    import sys

    from benchbook.core.ledger import _mean

    big = sys.float_info.max
    assert _mean([big, big, big]) == big and _mean([-big, -big]) == -big
    assert _mean([big, -big, 0.0]) == 0.0
    assert _mean([0.1, 0.1, 0.1]) == 0.1 and _mean([0.5000000000000001] * 7) == 0.5000000000000001
    assert _mean([1.0, 2.0, 4.0]) == pytest.approx(7 / 3)



def test_a_flagged_claim_says_so_where_it_is_read(split: tuple[Ledger, Ledger, Ledger]) -> None:
    """Review: a claim whose baseline run was invalidated left v_partition_best and was flagged on /claims, but
    benchbook get and the viewer's record page showed only verified and what it was compared with."""
    from starlette.testclient import TestClient

    from benchbook.web.app import create_app

    lead, w1, w2 = split
    claim, runs, base = _claim(lead, w1, w2)
    lead.decide(claim, "verified", "rerun", "beats A", runs, baseline_ids=base)
    ref = short("claim", claim)
    assert "evidence invalidated" not in render(lead.get(claim))
    lead.decide(base[0], "invalidated", "human", "evaluator bug")
    assert "· verified · evidence invalidated ·" in render(lead.get(claim))
    with TestClient(create_app(lead.project_id, with_mcp=False), base_url="http://127.0.0.1:7466") as client:
        page = client.get(f"/r/{ref}").text
    assert "verified · evidence invalidated" in page
