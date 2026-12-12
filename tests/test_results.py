"""The results summary (core/results.py): best observed, best verified improvement and the next baseline per scope,
read in one snapshot. The A/B project is the work order's fixed example, which `benchbook demo` also runs."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from benchbook import Ledger
from benchbook.core import results
from benchbook.core.ids import short
from benchbook.errors import BenchbookError, InvalidTransition

from .conftest import make_project
from .test_core_ext import cfg, ml_project

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "scifact_rerun.json").read_text(encoding="utf-8"))


class AB:
    """Baseline 0.70; A: 0.95 once, then 0.65 and 0.68 by others; B: 0.80, 0.77 and 0.80. Both claims name the
    baseline run; A is refused (independent mean 0.665 does not beat 0.71) and decided inconclusive, B is verified."""

    def __init__(self, db_url: str, direction: str = "max"):
        sign = 1 if direction == "max" else -1
        self.pid = make_project(db_url, direction=direction, epsilon=0.01, settings={"partition_key": "split"})
        self.lead = Ledger.open(project=self.pid, agent="lead", database_url=db_url)
        w = [self.lead.as_agent(f"w{i}") for i in range(1, 5)]

        def run(agent: Ledger, method: str, seed: int, v: float) -> Any:
            r = agent.record_experiment({"split": "dev", "method": method}, {"score": sign * v}, seed=seed)
            assert r.id is not None
            return r.id

        self.base = run(w[0], "base", 0, 0.70)
        self.a = [run(w[1], "A", 0, 0.95)]
        self.b = [run(w[2], "B", 0, 0.80)]
        self.claim_a = w[1].propose_claim("observation", "A beats base", evidence=[(self.a[0], "supports")]).id
        self.claim_b = w[2].propose_claim("observation", "B beats base", evidence=[(self.b[0], "supports")]).id
        self.lead.decide(self.claim_a, "supported", "metric", "first run", self.a)
        self.lead.decide(self.claim_b, "supported", "metric", "first run", self.b)
        self.a += [run(w[2], "A", 1, 0.65), run(w[3], "A", 2, 0.68)]
        self.b += [run(w[3], "B", 1, 0.77), run(w[0], "B", 2, 0.80)]
        with pytest.raises(InvalidTransition) as refused:
            self.lead.decide(self.claim_a, "verified", "rerun", "three seeds", self.a, baseline_ids=[self.base])
        self.refusal = str(refused.value)
        self.check = refused.value.check
        self.lead.decide(self.claim_a, "inconclusive", "rerun", self.refusal[:1000], self.a,
                         oracle_detail={"rerun_check": self.check})
        self.decision_b = self.lead.decide(self.claim_b, "verified", "rerun", "three seeds", self.b,
                                           baseline_ids=[self.base]).id


@pytest.fixture
def ab(db_url: str) -> AB:
    return AB(db_url)


def test_ab_observed_and_verified_differ(ab: AB) -> None:
    res = results.summarize(ab.lead)
    assert res.partition_key == "split" and res.selectors == ["dev"]
    (s,) = res.scopes
    assert s.label == "split=dev"
    assert (s.runs.total, s.runs.ok, s.runs.failed, s.runs.invalidated) == (7, 7, 0, 0)
    assert s.best_observed is not None and s.best_observed.value == 0.95
    assert s.best_observed.id == short("experiment", ab.a[0])
    st = s.observed_status
    assert st is not None and st.state == "inconclusive" and st.claim == short("claim", ab.claim_a)
    assert "independent reruns 0.665" in st.detail and "0.7" in st.detail
    v = s.best_verified
    assert v is not None and v.claim == short("claim", ab.claim_b) and v.decision == short("decision", ab.decision_b)
    assert v.mean == pytest.approx(0.79) and v.rerun_mean == pytest.approx(0.785)
    assert v.baseline == pytest.approx(0.70) and v.epsilon == pytest.approx(0.01) and v.n == 3 and v.seeds == 3
    assert v.original == short("experiment", ab.b[0]) and v.original_value == 0.80
    assert v.baseline_text is not None and short("experiment", ab.base) in v.baseline_text
    assert [e.original for e in v.evidence].count(True) == 1
    nb = s.next_baseline
    assert nb.value == pytest.approx(0.79) and nb.epsilon == 0.01 and nb.run == short("claim", ab.claim_b)
    assert nb.source == "the best verified improvement (the default)"
    assert [j.status for j in s.judgements] == ["verified", "inconclusive"]  # current status, latest first
    # the refusal's numbers, kept by the lead with its inconclusive decision (InvalidTransition.check)
    ja = s.judgements[1]
    assert ab.check is not None and ab.check["rerun_mean"] == pytest.approx(0.665)
    assert (ja.mean, ja.rerun_mean, ja.baseline, ja.epsilon) == pytest.approx((0.76, 0.665, 0.70, 0.01))
    text = "\n".join(results.text(res))
    for needle in ("0.95", "0.79", "0.785", "0.665", "epsilon 0.01"):
        assert needle in text


def test_new_runs_are_compared_with_the_verified_improvement_by_default(ab: AB, db_url: str) -> None:
    """A run between the verified 0.79 and A's unreproduced 0.95 is an improvement on what was verified. Before the
    default changed it was recorded worse against the lucky single run, and in a core-pack project
    outcome_baseline = verified changed nothing, since only result claims reached v_partition_best."""
    w = ab.lead.as_agent("w5")
    assert ab.lead.baseline("dev") == (pytest.approx(0.79), 0.01)
    r = w.record_experiment({"split": "dev", "method": "C"}, {"score": 0.85}, seed=0)
    assert r.outcome == "improved" and r.is_new_best
    assert w.record_experiment({"split": "dev", "method": "D"}, {"score": 0.795}, seed=0).outcome == "no_change"
    ab.lead.update_settings({"outcome_baseline": "best"})
    assert ab.lead.baseline("dev") == (0.95, 0.01)
    assert w.record_experiment({"split": "dev", "method": "E"}, {"score": 0.85}, seed=0).outcome == "worse"
    (s,) = results.summarize(ab.lead).scopes
    assert s.next_baseline.value == 0.95 and "outcome_baseline = best" in s.next_baseline.source


def test_before_anything_is_verified_the_best_single_run_is_the_baseline(db_url: str) -> None:
    pid = make_project(db_url, epsilon=0.0)
    w = Ledger.open(project=pid, agent="w1", database_url=db_url)
    w.record_experiment({"m": 1}, {"score": 0.6}, seed=0)
    assert w.record_experiment({"m": 2}, {"score": 0.5}, seed=0).outcome == "worse"
    (s,) = results.summarize(w).scopes
    assert s.next_baseline.value == 0.6
    assert s.next_baseline.source == "the best single run: nothing in the scope is verified yet"


def test_outcome_baseline_takes_verified_or_best(db_url: str) -> None:
    from benchbook.core.ledger import settings_problems

    assert settings_problems({"outcome_baseline": "verified"}) == settings_problems({"outcome_baseline": "best"}) == []
    assert settings_problems({"outcome_baseline": "raw"}) == [
        'outcome_baseline: must be "verified" or "best" (got "raw")']


def test_minimize_mirrors_maximize(db_url: str) -> None:
    ab = AB(db_url, direction="min")
    (s,) = results.summarize(ab.lead).scopes
    assert s.best_observed is not None and s.best_observed.value == -0.95
    assert s.best_verified is not None and s.best_verified.mean == pytest.approx(-0.79)
    assert s.next_baseline.value == pytest.approx(-0.79)


def test_a_baseline_run_invalidated_after_the_decision_unranks_the_claim(ab: AB) -> None:
    ab.lead.decide(ab.base, "invalidated", "human", "the baseline run used the wrong data")
    (s,) = results.summarize(ab.lead).scopes
    assert s.best_verified is None and s.verified == []
    assert s.runs.invalidated == 1 and s.runs.total == 7
    # the decision history stays
    assert any(j.claim == short("claim", ab.claim_b) and j.status == "verified" for j in s.judgements)


def test_invalidated_evidence_and_a_higher_invalidated_run(ab: AB) -> None:
    ab.lead.decide(ab.b[1], "invalidated", "human", "crashed node")
    w = ab.lead.as_agent("w9")
    lucky = w.record_experiment({"split": "dev", "method": "C"}, {"score": 0.99}, seed=0).id
    w.record_experiment({"split": "dev", "method": "D"}, {"score": 0.5}, run_status="error")
    ab.lead.decide(lucky, "invalidated", "human", "leaked labels")  # type: ignore[arg-type]
    (s,) = results.summarize(ab.lead).scopes
    assert s.best_verified is None
    assert [e.claim for e in s.excluded] == [short("claim", ab.claim_b)]
    assert "invalidated after the decision" in s.excluded[0].reason
    assert s.best_observed is not None and s.best_observed.value == 0.95
    assert s.higher_invalidated is not None and s.higher_invalidated.value == 0.99
    assert (s.runs.total, s.runs.ok, s.runs.failed, s.runs.invalidated) == (9, 8, 1, 2)


def test_ties_take_the_earliest(db_url: str) -> None:
    pid = make_project(db_url, epsilon=0.0)
    lead = Ledger.open(project=pid, agent="lead", database_url=db_url)
    w1, w2 = lead.as_agent("w1"), lead.as_agent("w2")
    base = w1.record_experiment({"m": "base"}, {"score": 0.5}, seed=0).id
    claims, first = [], {}
    for m in ("X", "Y"):
        ids = [w.record_experiment({"m": m}, {"score": 0.8}, seed=s).id for w, s in ((w1, 0), (w2, 1), (w2, 2))]
        first[m] = ids[0]
        c = w1.propose_claim("observation", f"{m} beats base", evidence=[(ids[0], "supports")]).id
        lead.decide(c, "supported", "metric", "first", ids[:1])
        claims.append((c, ids))
    for c, ids in claims:
        lead.decide(c, "verified", "rerun", "three", ids, baseline_ids=[base])
    (s,) = results.summarize(lead).scopes
    assert s.best_observed is not None and s.best_observed.id == short("experiment", first["X"])
    assert [v.claim for v in s.verified] == [short("claim", c) for c, _ in claims]
    assert s.best_verified is not None and s.best_verified.claim == short("claim", claims[0][0])


def test_other_oracles_and_measurements_are_not_ranked(ab: AB, db_url: str) -> None:
    w = ab.lead.as_agent("w5")
    better = [w.record_experiment({"split": "dev", "method": "H"}, {"score": 0.9}, seed=s).id for s in range(3)]
    human = w.propose_claim("observation", "H is better", evidence=[(better[0], "supports")]).id
    ab.lead.decide(human, "verified", "human", "looked right", better[:1], force=True)  # type: ignore[list-item]
    m = w.propose_claim("observation", "H reproduces at 0.9", payload={"measurement": True, "mean": 0.9},
                        evidence=[(better[0], "supports")]).id
    ab.lead.decide(m, "supported", "metric", "first", better[:1])  # type: ignore[list-item]
    other = ab.lead.as_agent("w6")
    better.append(other.record_experiment({"split": "dev", "method": "H"}, {"score": 0.9}, seed=3).id)
    ab.lead.decide(m, "verified", "rerun", "reproduced", [better[0], better[3], better[1]])  # type: ignore[list-item]
    (s,) = results.summarize(ab.lead).scopes
    assert s.best_verified is not None and s.best_verified.claim == short("claim", ab.claim_b)
    assert s.excluded == []


def test_a_decision_without_a_stored_check_is_left_out_with_a_reason(ab: AB, db_url: str) -> None:
    with psycopg.connect(db_url) as conn:
        conn.execute("INSERT INTO benchbook.decisions(project_id,target_type,target_id,new_status,oracle,rationale,"
                     "evidence_ids,decided_by,oracle_detail) VALUES (%s,'claim',%s,'superseded','human','x',%s,'lead',"
                     "%s)", (ab.pid, ab.claim_b, ab.b, Jsonb({})))
        conn.execute("INSERT INTO benchbook.decisions(project_id,target_type,target_id,new_status,oracle,rationale,"
                     "evidence_ids,decided_by,oracle_detail) VALUES (%s,'claim',%s,'verified','rerun','legacy',%s,"
                     "'lead',%s)", (ab.pid, ab.claim_a, ab.a, Jsonb({"note": "an older release"})))
    (s,) = results.summarize(ab.lead).scopes
    assert s.best_verified is None
    assert [e.claim for e in s.excluded] == [short("claim", ab.claim_a)]
    assert "stored no rerun_check" in s.excluded[0].reason
    assert s.observed_status is not None and s.observed_status.state == "verified_excluded"


def test_empty_project(db_url: str) -> None:
    lead = Ledger.open(project=make_project(db_url), agent="lead", database_url=db_url)
    res = results.summarize(lead)
    (s,) = res.scopes
    assert res.selectors == [None] and s.label == "whole project (no partition_key)"
    assert s.best_observed is None and s.best_verified is None and s.observed_status is None
    assert s.next_baseline.value is None and "none yet" in s.next_baseline.source
    assert s.runs.total == 0
    assert any("none yet" in line for line in results.text(res))
    with pytest.raises(BenchbookError, match="no partition_key"):
        results.summarize(lead, "dev")


def test_scopes_are_kept_apart_and_chosen_explicitly(db_url: str) -> None:
    pid = make_project(db_url, epsilon=0.0, settings={"partition_key": "split"})
    w = Ledger.open(project=pid, agent="w1", database_url=db_url)
    w.record_experiment({"split": "dev", "m": 1}, {"score": 0.6}, seed=0)
    w.record_experiment({"split": "holdout", "m": 1}, {"score": 0.9}, seed=0)
    w.record_experiment({"m": 2}, {"score": 0.99}, seed=0)
    assert w.record_experiment({"split": "dev", "m": 1}, {"score": 0.6}, seed=0).id is None  # refused duplicate
    res = results.summarize(w)
    assert res.selectors == ["dev", "holdout", results.UNCLASSIFIED]
    by = {s.selector: s for s in res.scopes}
    assert by["dev"].best_observed is not None and by["dev"].best_observed.value == 0.6
    assert by["dev"].runs.duplicates_rejected == 1 and by["holdout"].runs.duplicates_rejected == 0
    assert by["holdout"].best_observed is not None and by["holdout"].best_observed.value == 0.9
    assert by[results.UNCLASSIFIED].label == "runs without split"
    assert by["dev"].next_baseline.value == 0.6
    (s,) = results.summarize(w, "holdout").scopes
    assert s.partition == "holdout"
    (s,) = results.summarize(w, results.UNCLASSIFIED).scopes
    assert s.partition is None and s.best_observed is not None and s.best_observed.value == 0.99
    with pytest.raises(BenchbookError, match="no partition 'hold'"):
        results.summarize(w, "hold")


def test_an_unreplicated_best_says_what_the_rule_needs(db_url: str) -> None:
    pid = make_project(db_url, epsilon=0.0)
    w = Ledger.open(project=pid, agent="w1", database_url=db_url)
    w.record_experiment({"m": 1}, {"score": 0.6}, seed=0)
    w.record_experiment({"m": 2}, {"score": 0.7}, seed=0)
    w.record_experiment({"m": 2}, {"score": 0.65}, seed=1)
    (s,) = results.summarize(w).scopes
    st = s.observed_status
    assert st is not None and st.state == "not_claimed" and (st.seeds, st.authors) == (2, 1)
    assert "2 seeds by 1 author; the rerun rule needs 3 seeds and 2 authors" in st.detail


def test_a_result_claim_of_the_ml_research_pack(db_url: str) -> None:
    pid = ml_project(db_url)
    lead = Ledger.open(project=pid, agent="lead", database_url=db_url)
    a, b = lead.as_agent("a"), lead.as_agent("b")
    base = a.record_experiment(cfg("p", "base"), {"val_bpb": 2.91}, code_ref="base").id
    ids = [who.record_experiment(cfg("p"), {"val_bpb": v}, seed=s, code_ref="a").id
           for s, (who, v) in enumerate(((a, 2.80), (b, 2.82), (b, 2.81)))]
    mean = sum((2.80, 2.82, 2.81)) / 3
    claim = a.propose_claim("result", "a beats base", payload={
        "partition": "p", "code_ref": "a", "experiment_ids": list(map(str, ids)), "origin": str(ids[0]),
        "mean": mean, "std": None, "n": 3}, evidence=[(ids[0], "supports")])  # type: ignore[list-item]
    lead.decide(claim.id, "supported", "metric", "first", ids[:1])  # type: ignore[list-item]
    lead.decide(claim.id, "verified", "rerun", "three", ids, baseline_ids=[base])  # type: ignore[list-item]
    (s,) = results.summarize(lead).scopes
    assert s.selector == "p" and s.best_verified is not None
    assert s.best_verified.kind == "result" and s.best_verified.mean == pytest.approx(mean)
    assert s.best_observed is not None and s.best_observed.value == 2.80
    assert s.observed_status is not None and s.observed_status.state == "verified"
    assert "best verified improvement" in s.next_baseline.source and s.next_baseline.value == pytest.approx(mean)


def test_the_scifact_swarm(db_url: str) -> None:
    """The owner's SciFact runs (0.1.2, no partition_key): the best observed run is 0.83148, which came after the
    verified decision on c:21db3622 (evidence mean 0.79399)."""
    from .test_rerun_baseline import Swarm

    sw = Swarm(db_url)
    claim = sw.claims["c:21db3622"]
    sw.lead.decide(claim, "verified", "rerun", "three seeds", sw.e(FIXTURE["claims"]["c:21db3622"]["rerun_evidence"]))
    (s,) = results.summarize(sw.lead).scopes
    assert s.runs.ok == 130 and s.best_observed is not None and s.best_observed.value == 0.83148
    assert s.best_verified is not None and s.best_verified.claim == short("claim", claim)
    assert s.best_verified.mean == pytest.approx(0.79399, abs=5e-6)
    assert s.best_verified.rerun_mean == pytest.approx(0.790075, abs=5e-7)
    assert s.observed_status is not None and s.observed_status.state == "not_claimed"


def test_status_shows_the_results_and_refuses_an_unknown_partition(ab: AB, db_url: str, tmp_path: Path) -> None:
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "BENCHBOOK_PROJECT": ab.pid}

    def cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "benchbook.cli", *args], capture_output=True, text=True,
                              cwd=tmp_path, env=env, timeout=60)

    r = cli("status")
    assert r.returncode == 0, r.stderr
    assert "split=dev: 7 runs" in r.stdout and "best observed           0.95" in r.stdout
    assert "best verified           0.79" in r.stdout and "independent reruns 0.785" in r.stdout
    assert "next run compared with  0.79" in r.stdout
    r = cli("--json", "status", "--partition", "dev")
    assert r.returncode == 0, r.stderr
    (scope,) = json.loads(r.stdout)["results"]["scopes"]
    assert scope["best_verified"]["claim"] == short("claim", ab.claim_b)
    r = cli("status", "--partition", "Dev")
    assert r.returncode == 1 and "no partition 'Dev'" in r.stderr and r.stdout == ""


def test_a_verified_claim_whose_baseline_was_invalidated_is_listed_with_its_reason(ab: AB) -> None:
    """Review of the work order: an evidence_invalidated claim fell out silently, and the best observed run of its
    configuration was reported as verified."""
    ab.lead.decide(ab.a[0], "invalidated", "human", "lucky seed was a bug")  # B's 0.80 becomes the best observed
    ab.lead.decide(ab.base, "invalidated", "human", "wrong data")
    (s,) = results.summarize(ab.lead).scopes
    assert s.best_observed is not None and s.best_observed.value == 0.80
    assert s.best_verified is None
    assert [e.claim for e in s.excluded] == [short("claim", ab.claim_b)]
    assert "invalidated after the decision" in s.excluded[0].reason
    st = s.observed_status
    assert st is not None and st.state == "verified_excluded" and st.claim == short("claim", ab.claim_b)


def test_a_claim_verified_by_another_oracle_is_not_called_the_verified_configuration(db_url: str) -> None:
    pid = make_project(db_url, epsilon=0.0)
    lead = Ledger.open(project=pid, agent="lead", database_url=db_url)
    run = lead.as_agent("w1").record_experiment({"m": 1}, {"score": 0.9}, seed=0).id
    c = lead.as_agent("w1").propose_claim("observation", "m=1 is good", evidence=[(run, "supports")]).id
    lead.decide(c, "verified", "human", "looked at it", [run], force=True)  # type: ignore[list-item]
    (s,) = results.summarize(lead).scopes
    assert s.best_verified is None
    assert s.observed_status is not None and s.observed_status.state == "verified_unranked"
    assert "oracle human" in s.observed_status.detail


def test_selectors_round_trip_even_for_literal_missing_marker(db_url: str) -> None:
    pid = make_project(db_url, settings={"partition_key": "split"})
    w = Ledger.open(project=pid, agent="w1", database_url=db_url)
    for i, split in enumerate(["(none)", r"\(none)", r"\dev", "", None]):
        w.record_experiment({"split": split} if split is not None else {"other": 1}, {"score": i}, seed=0)
    res = results.summarize(w)
    assert len(set(res.selectors)) == len(res.scopes) == 5
    for scope in res.scopes:
        assert results.partition_value(scope.selector) == scope.partition
        assert results.summarize(w, scope.selector).scopes == [scope]


def test_only_current_decision_evidence_identifies_verified_configuration(ab: AB) -> None:
    w = ab.lead.as_agent("w1")
    other = w.record_experiment({"split": "test", "method": "C"}, {"score": 0.99}, seed=0).id
    assert other is not None
    ab.lead.link(ab.a[0], "supports", ab.claim_b)
    ab.lead.link(other, "supports", ab.claim_b)
    # A prior decision explicitly cited A, but the new decision only verifies B.
    ab.lead.decide(ab.claim_b, "supported", "metric", "compare", [other, ab.a[0], ab.b[0]], force=True)
    ab.lead.decide(ab.claim_b, "verified", "rerun", "B only", ab.b, baseline_ids=[ab.base])
    dev, test = results.summarize(ab.lead).scopes
    assert dev.observed_status and dev.observed_status.state == "inconclusive"
    assert dev.best_verified and dev.best_verified.claim == short("claim", ab.claim_b)
    assert test.observed_status and test.observed_status.state == "not_claimed"
    assert not test.judgements and test.best_verified is None


def test_new_unverified_claim_does_not_hide_valid_verification(ab: AB) -> None:
    ab.lead.decide(ab.a[0], "invalidated", "human", "bad data")
    other = ab.lead.propose_claim("observation", "A separate claim about B",
                                  evidence=[(ab.b[0], "supports")]).id
    ab.lead.decide(other, "supported", "metric", "observed", ab.b[:1])
    (s,) = results.summarize(ab.lead).scopes
    assert s.observed_status and s.observed_status.state == "verified"
    assert s.observed_status.claim == short("claim", ab.claim_b)


def test_same_dedup_key_after_repartition_does_not_inherit_verdict(ab: AB) -> None:
    # notes is ignored for deduplication, but can still be used as the scope selector.
    run = ab.lead.as_agent("w2").record_experiment(
        {"split": "dev", "method": "B", "notes": "new"}, {"score": 0.99}, seed=8)
    ab.lead.update_settings({"partition_key": "notes"})
    (s,) = results.summarize(ab.lead, "new").scopes
    assert s.best_observed and run.id and s.best_observed.id == short("experiment", run.id)
    assert s.observed_status and s.observed_status.state == "not_claimed"
    assert not s.judgements and not s.verified


def test_support_fallback_does_not_include_later_links(ab: AB) -> None:
    w = ab.lead.as_agent("w1")
    x = w.record_experiment({"split": "x"}, {"score": 0.9}, seed=0).id
    y = w.record_experiment({"split": "y"}, {"score": 0.8}, seed=0).id
    assert x and y
    c = w.propose_claim("observation", "X", evidence=[(x, "supports")]).id
    ab.lead.decide(c, "supported", "metric", "X supports it")
    ab.lead.link(y, "supports", c)
    _, sx, sy = results.summarize(ab.lead).scopes
    assert sx.observed_status and sx.observed_status.state == "supported"
    assert sy.observed_status and sy.observed_status.state == "not_claimed"


def test_mixed_and_duplicate_evidence_counts_unique_experiments(ab: AB) -> None:
    (before,) = results.summarize(ab.lead).scopes
    ab.lead.decide(ab.claim_b, "verified", "rerun", "B with a supporting claim",
                   [*ab.b, ab.claim_a, ab.b[1]], baseline_ids=[ab.base], force=True)
    (after,) = results.summarize(ab.lead).scopes
    v = after.best_verified
    assert before.best_verified and v and not after.excluded
    assert v.n == len(v.evidence) == 3 and v.evidence == before.best_verified.evidence
    assert v.std == before.best_verified.std and v.mean == before.best_verified.mean


def test_minimize_invalidated_run_uses_direction_neutral_text(db_url: str) -> None:
    ab = AB(db_url, direction="min")
    ab.lead.decide(ab.a[0], "invalidated", "human", "bad data")
    assert "better, invalidated" in "\n".join(results.text(results.summarize(ab.lead)))
