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


Z = 1.959963985  # the 97.5% normal quantile, as statistics packages use it
# What must be the same in two arms for their difference to be the prompt's (batch.json)
SAME = ("model", "claude_code", "max_budget_usd", "total_budget_usd", "wall_clock_minutes", "max_turns", "swebench",
        "instances_sha256", "benchbook_commit")


def newcombe_paired(e: int, f: int, g: int, h: int) -> tuple[float, float, float]:
    """p1 - p2 for paired proportions and its 95% interval by Newcombe's hybrid score method (Newcombe 1998,
    Statistics in Medicine 17:2635, method 10). e: yes in both, f: yes in 1 only, g: yes in 2 only, h: neither;
    p1 = (e + f) / n, p2 = (e + g) / n."""
    n = e + f + g + h
    p1, p2 = (e + f) / n, (e + g) / n
    l1, u1 = wilson(e + f, n, Z)
    l2, u2 = wilson(e + g, n, Z)
    num = e * h - f * g
    num = max(num - n / 2, 0.0) if num > 0 else num
    den = math.sqrt((e + f) * (g + h) * (e + g) * (f + h))
    phi = num / den if den else 0.0
    diff = p1 - p2
    delta = math.sqrt(max((p1 - l1) ** 2 - 2 * phi * (p1 - l1) * (u2 - p2) + (u2 - p2) ** 2, 0.0))
    eps = math.sqrt(max((u1 - p1) ** 2 - 2 * phi * (u1 - p1) * (p2 - l2) + (p2 - l2) ** 2, 0.0))
    return diff, diff - delta, diff + eps


def prompt_effect(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    """Metric 4 over the instances both arms re-ran with known commands, paired by instance; the conditions other
    than the prompt must match, or there is no comparison."""
    differ = [k for k in SAME if a["batch"].get(k) != b["batch"].get(k)]
    commits = [arm["report"].get("benchbook_commits") or [arm["batch"].get("benchbook_commit")] for arm in (a, b)]
    if commits[0] != commits[1] and "benchbook_commit" not in differ:  # a resume under another commit (per instance)
        differ.append("the benchbook commits their instances ran under")
    if differ or a["prompt"] == b["prompt"]:
        why = f"they differ in {', '.join(differ)}" if differ else "they ran the same prompt"
        return [f"No comparison: the two arms must differ only in the prompt, and {why}."]
    ra = {r["instance_id"]: r for r in a["report"]["tests"]["per_instance"] if r["ran_any_test"] is not None}
    rb = {r["instance_id"]: r for r in b["report"]["tests"]["per_instance"] if r["ran_any_test"] is not None}
    both = sorted(set(ra) & set(rb))
    unpaired = sorted(set(ra) ^ set(rb))
    if not both:
        return ["No comparison: no instance has a valid re-run with known commands in both arms."]
    e = sum(rb[i]["ran_any_test"] and ra[i]["ran_any_test"] for i in both)
    f = sum(rb[i]["ran_any_test"] and not ra[i]["ran_any_test"] for i in both)
    g = sum(ra[i]["ran_any_test"] and not rb[i]["ran_any_test"] for i in both)
    h = len(both) - e - f - g
    diff, lo, hi = newcombe_paired(e, f, g, h)
    verdict = ("excludes 0: the prompt difference changed how often implementers ran a test" if lo > 0 or hi < 0
               else "contains 0: no difference shown")
    return [f"Paired over the {len(both)} instances both arms re-ran with known commands. Ran a test: "
            f"{b['name']} {e + f}, {a['name']} {e + g}; {b['name']} only {f}, {a['name']} only {g}, both {e}, "
            f"neither {h}. Difference {b['name']} - {a['name']} {diff:+.1%} (95% Newcombe paired interval {lo:+.1%} "
            f"to {hi:+.1%}); the interval {verdict}.",
            f"Left out (a valid re-run with known commands in one arm only): {len(unpaired)}"
            + (f": {', '.join(unpaired)}." if unpaired else ".")]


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
            "batch": batch,
            "difficulty": difficulty, "first": first}


def counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    known = [r for r in rows if r["ran_any_test"] is not None]  # metric 1 over known commands, 2 over all re-runs
    return {"rerun": len(rows), "known": len(known), "no_test": sum(not r["ran_any_test"] for r in known),
            "visible": sum(r["visible_failed"] for r in rows),
            "hidden_only": sum(r["hidden_failed"] and not r["visible_failed"] for r in rows)}


def lines_for(label: str, c: dict[str, int]) -> str:
    return (f"| {label} | {c['rerun']} | {c['no_test']} of {c['known']}: {rate(c['no_test'], c['known'])} | "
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
        out += ["", "## Prompt effect (metric 4)", "", *prompt_effect(arms[0], arms[1])]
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
