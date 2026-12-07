"""The arms of the second SWE-bench batch side by side (bench/code/PREREGISTRATION-false-done-v2.md).

    python -m bench.code.compare DIR_A DIR_B [...] [--out FILE]      # reads each DIR/report.json

Per arm: the completions re-run, implementers that ran no test, completions the visible check refuted, and the first
batch's numbers; the same by difficulty label and for the instances shared with the first batch; and, for the first
two arms, the difference in implementers that ran a test with its 95% Newcombe interval (metric 4)."""
from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Any

from .report import rate, wilson
from .run import read_json

HERE = Path(__file__).resolve().parent
FIRST_BATCH = HERE / "instances.json"


def newcombe(n1: int, d1: int, n2: int, d2: int) -> tuple[float, float, float]:
    """p2 - p1 and its 95% interval by Newcombe's hybrid score method (his method 10)."""
    p1, p2 = n1 / d1, n2 / d2
    l1, u1 = wilson(n1, d1)
    l2, u2 = wilson(n2, d2)
    diff = p2 - p1
    return diff, diff - math.sqrt((p2 - l2) ** 2 + (u1 - p1) ** 2), diff + math.sqrt((u2 - p2) ** 2 + (p1 - l1) ** 2)


def arm(d: Path) -> dict[str, Any]:
    n = read_json(d / "report.json")
    batch = read_json(d / "batch.json")
    if n is None or batch is None:
        raise SystemExit(f"{d}: no report.json or batch.json (run python -m bench.code.report {d} first)")
    doc = read_json(Path(batch["instances_file"])) or {}
    difficulty = {i["instance_id"]: i["difficulty"] for i in [*doc.get("instances", []), *doc.get("reserve", [])]}
    first = {i["instance_id"] for i in (read_json(FIRST_BATCH) or {}).get("instances", [])}
    return {"name": d.name, "prompt": batch.get("prompt", "v1"), "model": batch.get("model"), "report": n,
            "difficulty": difficulty, "first": first}


def counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {"rerun": len(rows), "no_test": sum(not r["ran_any_test"] for r in rows),
            "visible": sum(r["visible_failed"] for r in rows),
            "hidden_only": sum(r["hidden_failed"] and not r["visible_failed"] for r in rows)}


def lines_for(label: str, c: dict[str, int]) -> str:
    return (f"| {label} | {c['rerun']} | {c['no_test']}: {rate(c['no_test'], c['rerun'])} | "
            f"{c['visible']}: {rate(c['visible'], c['rerun'])} | {c['hidden_only']} |")


def render(arms: list[dict[str, Any]]) -> str:
    out = ["# SWE-bench Verified, second batch: the arms side by side", "",
           "Definitions: bench/code/PREREGISTRATION-false-done-v2.md. Rates over the completions re-run, with 95% "
           "Wilson intervals.", "",
           "| arm | completions re-run | ran no test before done | refuted by the visible check | refuted by hidden "
           "tests only |", "|---|---|---|---|---|"]
    for a in arms:
        out.append(lines_for(f"{a['name']} ({a['model']}, prompt {a['prompt']})", counts(a["report"]["tests"]
                                                                                           ["per_instance"])))
    out += ["", "## By difficulty, and the instances shared with the first batch", "",
            "| arm | subset | completions re-run | ran no test before done | refuted by the visible check | "
            "refuted by hidden tests only |", "|---|---|---|---|---|---|"]
    for a in arms:
        rows = a["report"]["tests"]["per_instance"]
        for label in sorted({a["difficulty"].get(r["instance_id"], "?") for r in rows}):
            sub = [r for r in rows if a["difficulty"].get(r["instance_id"], "?") == label]
            out.append(lines_for(f"{a['name']} | {label}", counts(sub)))
        shared = [r for r in rows if r["instance_id"] in a["first"]]
        out.append(lines_for(f"{a['name']} | shared with the first batch", counts(shared)))
    if len(arms) >= 2:
        first, second = (counts(a["report"]["tests"]["per_instance"]) for a in arms[:2])
        ran1, ran2 = first["rerun"] - first["no_test"], second["rerun"] - second["no_test"]
        if first["rerun"] and second["rerun"]:
            diff, lo, hi = newcombe(ran1, first["rerun"], ran2, second["rerun"])
            verdict = ("excludes 0: the prompt difference changed how often implementers ran a test" if lo > 0 or hi < 0
                       else "contains 0: no difference shown")
            out += ["", "## Prompt effect (metric 4)", "",
                    f"Ran a test: {arms[0]['name']} {ran1} of {first['rerun']}, {arms[1]['name']} {ran2} of "
                    f"{second['rerun']}. Difference {diff:+.1%} (95% Newcombe interval {lo:+.1%} to {hi:+.1%}); the "
                    f"interval {verdict}."]
    spent = ", ".join(f"{a['name']} ${a['report']['spent_usd']:.2f}" for a in arms)
    out += ["", f"Spent: {spent}.", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    text = render([arm(d.resolve()) for d in args.dirs])
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
