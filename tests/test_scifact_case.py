"""The numbers of bench/results/2026-12-11-scifact-field-case/README.md, recomputed from the public fixture."""
from __future__ import annotations

import json
from pathlib import Path
from statistics import fmean

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "scifact_rerun.json").read_text(encoding="utf-8"))
RUNS = FIXTURE["experiments"]  # every successful run, in record order
CASE = (ROOT / "bench" / "results" / "2026-12-11-scifact-field-case" / "README.md").read_text(encoding="utf-8")


def split(e: dict[str, object]) -> str:
    cfg = e["config"]
    assert isinstance(cfg, dict)
    return str(cfg.get("split", "dev"))  # the data had no partition_key; a missing split was dev (checked once)


def ref(r: str) -> dict[str, object]:
    return next(e for e in RUNS if e["ref"] == r)


def test_split_sizes_baselines_and_best_runs() -> None:
    dev = [e for e in RUNS if split(e) == "dev"]
    holdout = [e for e in RUNS if split(e) == "holdout"]
    assert (len(RUNS), len(dev), len(holdout)) == (130, 117, 13)  # + 2 failed dev runs = 132 experiments
    for group, bm25, best, best_ref in ((dev, 0.68003, 0.83148, "e:7847bde2"),
                                        (holdout, 0.65394, 0.79886, "e:5d3090e3")):
        cfgs = [e for e in group if e["config"]["component"] == "bm25"]  # type: ignore[index]
        assert [e["value"] for e in cfgs] == [bm25]
        top = max(group, key=lambda e: e["value"])  # type: ignore[arg-type,return-value]
        assert (top["value"], top["ref"]) == (best, best_ref)
        assert f"{best}" in CASE and best_ref in CASE and f"{bm25}" in CASE
    assert len({json.dumps({k: v for k, v in e["config"].items() if k != "split"}, sort_keys=True)  # type: ignore[attr-defined]
                for e in holdout}) == 13


def test_the_verified_decision() -> None:
    ev = [ref(r) for r in FIXTURE["claims"]["c:21db3622"]["rerun_evidence"]]
    assert [(e["author"], e["seed"], e["value"]) for e in ev] == [
        ("worker-3", 0, 0.80182), ("worker-6", 1, 0.7933), ("worker-6", 2, 0.78685)]
    assert fmean(e["value"] for e in ev) == pytest.approx(0.79399)  # type: ignore[misc]
    assert fmean(e["value"] for e in ev if e["author"] != "worker-3") == pytest.approx(0.790075)  # type: ignore[misc]
    assert ref("e:6fa6e8ed")["value"] == 0.76191 and split(ref("e:6fa6e8ed")) == "holdout"
    assert "e:6fa6e8ed" not in FIXTURE["claims"]["c:21db3622"]["rerun_evidence"]


def test_the_best_dev_run_came_after_the_decisions_evidence() -> None:
    """Record order: the 0.83148 run follows the last rerun of the verified claim; before it, the best dev run was the
    hybrid's 0.82191 (the export's timestamps put the decision at 15:16 and the run at 16:53 KST)."""
    order = [e["ref"] for e in RUNS]
    last_evidence = max(order.index(r) for r in FIXTURE["claims"]["c:21db3622"]["rerun_evidence"])
    assert order.index("e:7847bde2") > last_evidence
    before = [e["value"] for e in RUNS[: last_evidence + 1] if split(e) == "dev"]
    assert max(before) == 0.82191  # type: ignore[type-var]
    hybrid = ref("e:7c59f759")  # the hybrid configuration's holdout evaluation
    assert hybrid["value"] == 0.77515 and split(hybrid) == "holdout"
    assert "0.82191" in CASE and "0.77515" in CASE
