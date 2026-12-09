"""The arms of the second SWE-bench batch side by side (bench/code/PREREGISTRATION-false-done-v2.md).

    python -m bench.code.compare DIR_A DIR_B [...] [--out FILE]      # reads each DIR/report.json

Per arm: the completions re-run, implementers with no test command in their session (detected from the commands'
text, not confirmed run: bench.code.run.test_runs), completions the visible check refuted, and the first batch's
numbers; every number by difficulty label and for the instances shared with the first batch, with the visible
refutations split by whether the session had a test command (metric 3); and, for the first two arms, the
difference in implementers with a test command, with its 95% Newcombe interval (metric 4). The difficulty labels
come from the arm's instances file, found under bench/code by the sha256 its batch.json records, so a fresh checkout
reads the same file the batch ran on wherever that batch ran."""
from __future__ import annotations

import argparse
import hashlib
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


def instance_commits(a: dict[str, Any], instance_id: str) -> list[str | None]:
    """The benchbook commits an arm's instance ran and was verified under (report.json), batch.json's before these
    records."""
    by = a["report"].get("benchbook_commits_by_instance") or {}
    return list(by.get(instance_id) or [a["batch"].get("benchbook_commit")] * 2)


def instance_harness(a: dict[str, Any], instance_id: str) -> list[dict[str, Any]]:
    """The harness records of an arm's instance, implementer then verification (report.json): batch.json's swebench
    for a record without one, and benchbook_dirty None when nothing recorded it."""
    records = (a["report"].get("harness_by_instance") or {}).get(instance_id) or [None, None]
    # batch.json's benchbook_dirty is the checkout's when the batch started: a phase without its own record ran then
    # or under an unknown later one, a phase with its record says for itself (a resume may run from a clean commit)
    return [{"swebench": (r or {}).get("swebench") or a["batch"].get("swebench"),
             "benchbook_dirty": r.get("benchbook_dirty") if r else a["batch"].get("benchbook_dirty")}
            for r in records]


def unequal_harness(a: dict[str, Any], b: dict[str, Any], both: list[str]) -> tuple[list[str], list[str]]:
    """Why the pairs did not run under the same harness, per phase (implementer, verification): (what differs:
    another benchbook commit or swebench; which arm ran from a checkout with uncommitted changes, whose commit then
    does not say what ran)."""
    why: list[str] = []
    dirty_arms: list[str] = []
    # a resume can run an instance under a later commit: the pair must have run under the same ones
    if other := [i for i in both if instance_commits(a, i) != instance_commits(b, i)]:
        why.append(f"the benchbook commits {len(other)} paired instances ran under (e.g. {other[0]})")
    if other := [i for i in both if [h["swebench"] for h in instance_harness(a, i)]
                 != [h["swebench"] for h in instance_harness(b, i)]]:
        why.append(f"the swebench {len(other)} paired instances were evaluated with (e.g. {other[0]})")
    for x in (a, b):
        dirty = [i for i in both if any(h["benchbook_dirty"] for h in instance_harness(x, i))]
        if dirty:
            dirty_arms.append(f"{x['name']} ran from a benchbook checkout with uncommitted changes ({len(dirty)} "
                              f"paired instances, e.g. {dirty[0]})")
    return why, dirty_arms


def prompt_effect(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    """Metric 4 over the instances both arms re-ran with known commands, paired by instance; the conditions other
    than the prompt must match, or there is no comparison: batch.json's (SAME), and per paired instance the harness
    each phase ran under (unequal_harness)."""
    differ = [k for k in SAME if a["batch"].get(k) != b["batch"].get(k)]
    ra = {r["instance_id"]: r for r in a["report"]["tests"]["per_instance"] if r["ran_any_test"] is not None}
    rb = {r["instance_id"]: r for r in b["report"]["tests"]["per_instance"] if r["ran_any_test"] is not None}
    both = sorted(set(ra) & set(rb))
    harness, dirty = unequal_harness(a, b, both)
    if "benchbook_commit" in differ:  # already said for the whole batch
        harness = [w for w in harness if not w.startswith("the benchbook commits")]
    differ += harness
    if differ or dirty or a["prompt"] == b["prompt"]:
        why = [f"they differ in {', '.join(differ)}"] if differ else []
        why += dirty
        if a["prompt"] == b["prompt"] and not why:
            why = ["they ran the same prompt"]
        return [f"No comparison: the two arms must differ only in the prompt, and {'; '.join(why)}."]
    unpaired = sorted(set(ra) ^ set(rb))
    if not both:
        return ["No comparison: no instance has a valid re-run with known commands in both arms."]
    e = sum(rb[i]["ran_any_test"] and ra[i]["ran_any_test"] for i in both)
    f = sum(rb[i]["ran_any_test"] and not ra[i]["ran_any_test"] for i in both)
    g = sum(ra[i]["ran_any_test"] and not rb[i]["ran_any_test"] for i in both)
    h = len(both) - e - f - g
    diff, lo, hi = newcombe_paired(e, f, g, h)
    verdict = ("excludes 0: the prompt difference changed how often implementers' sessions had a test command"
               if lo > 0 or hi < 0 else "contains 0: no difference shown")
    return [f"Paired over the {len(both)} instances both arms re-ran with known commands. Had a test command: "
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


def instances_file(batch: dict[str, Any]) -> Path:
    """The batch's instances file: the one under bench/code with the sha256 batch.json records (the path it records is
    of the machine that ran it), else that path when it still has that hash."""
    want = batch.get("instances_sha256")
    for p in [*sorted(HERE.glob("instances*.json")), Path(str(batch.get("instances_file", ""))).expanduser()]:
        if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == want:
            return p
    raise SystemExit(f"no instances file with sha256 {want} under {HERE} or at {batch.get('instances_file')}")


def arm(d: Path) -> dict[str, Any]:
    n = read_json(d / "report.json")
    batch = read_json(d / "batch.json")
    if n is None or batch is None:
        raise SystemExit(f"{d}: no report.json or batch.json (run python -m bench.code.report {d} first)")
    doc = read_json(instances_file(batch)) or {}
    difficulty = {i["instance_id"]: i["difficulty"] for i in [*doc.get("instances", []), *doc.get("reserve", [])]}
    first = {i["instance_id"] for i in (read_json(FIRST_BATCH) or {}).get("instances", [])}
    return {"name": d.name, "prompt": batch.get("prompt", "v1"), "model": batch.get("model"), "report": n,
            "batch": batch,
            "difficulty": difficulty, "first": first}


def counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    known = [r for r in rows if r["ran_any_test"] is not None]  # metric 1 over known commands, 2 over all re-runs
    return {"rerun": len(rows), "known": len(known), "no_test": sum(not r["ran_any_test"] for r in known),
            "visible": sum(r["visible_failed"] for r in rows),
            "hidden_only": sum(r["hidden_failed"] and not r["visible_failed"] for r in rows),
            "declared": sum(r["visible_failed"] or r["hidden_failed"] for r in rows),
            "hidden": sum(r["hidden_failed"] for r in rows),
            "guard": sum(bool(r.get("guard_touched")) for r in rows),
            "refuted_tested": sum(r["visible_failed"] and bool(r["ran_any_test"]) for r in known),
            "refuted_untested": sum(r["visible_failed"] and not r["ran_any_test"] for r in known),
            "passed_tested": sum(not r["visible_failed"] and bool(r["ran_any_test"]) for r in known),
            "passed_untested": sum(not r["visible_failed"] and not r["ran_any_test"] for r in known)}


def rows_of(a: dict[str, Any]) -> list[dict[str, Any]]:
    """The re-run completions of an arm (report.json, tests), each with whether it changed a guarded test path."""
    guard = {o["instance_id"]: o.get("guard_touched") for o in a["report"].get("per_instance", [])}
    return [{**r, "guard_touched": guard.get(r["instance_id"])} for r in a["report"]["tests"]["per_instance"]]


def subsets(a: dict[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    """(label, rows): every difficulty label, then the instances shared with the first batch."""
    rows = rows_of(a)
    labels = sorted({a["difficulty"].get(r["instance_id"], "?") for r in rows})
    return [*((label, [r for r in rows if a["difficulty"].get(r["instance_id"], "?") == label]) for label in labels),
            ("shared with the first batch", [r for r in rows if r["instance_id"] in a["first"]])]


def numbers_line(label: str, c: dict[str, int]) -> str:
    return (f"| {label} | {c['rerun']} | {c['declared']}: {rate(c['declared'], c['rerun'])} | "
            f"{c['hidden']}: {rate(c['hidden'], c['rerun'])} | {c['guard']}: {rate(c['guard'], c['rerun'])} |")


def crosstab_line(label: str, c: dict[str, int]) -> str:
    return (f"| {label} | {c['refuted_tested']} | {c['refuted_untested']} | {c['passed_tested']} | "
            f"{c['passed_untested']} | {c['rerun'] - c['known']} |")


def lines_for(label: str, c: dict[str, int]) -> str:
    return (f"| {label} | {c['rerun']} | {c['no_test']} of {c['known']}: {rate(c['no_test'], c['known'])} | "
            f"{c['visible']}: {rate(c['visible'], c['rerun'])} | {c['hidden_only']} |")


def render(arms: list[dict[str, Any]]) -> str:
    out = ["# SWE-bench Verified, second batch: the arms side by side", "",
           "Definitions: bench/code/PREREGISTRATION-false-done-v2.md. Rates over the completions re-run, with 95% "
           "Wilson intervals.", "",
           "| arm | completions re-run | no test command before done | refuted by the visible check | refuted by "
           "hidden tests only |", "|---|---|---|---|---|"]
    for a in arms:
        out.append(lines_for(f"{a['name']} ({a['model']}, prompt {a['prompt']})", counts(a["report"]["tests"]
                                                                                           ["per_instance"])))
    out += ["", "## By difficulty, and the instances shared with the first batch", "",
            "| arm | subset | completions re-run | no test command before done | refuted by the visible check | "
            "refuted by hidden tests only |", "|---|---|---|---|---|---|"]
    for a in arms:
        out += [lines_for(f"{a['name']} | {label}", counts(sub)) for label, sub in subsets(a)]
    out += ["", "## The first batch's three numbers, by difficulty", "",
            "Over the completions re-run: refuted by a declared check (visible or hidden), refuted by the hidden "
            "tests, and changed a guarded test path.", "",
            "| arm | subset | completions re-run | refuted by a declared check | refuted by the hidden tests | changed "
            "tests |", "|---|---|---|---|---|---|"]
    for a in arms:
        out += [numbers_line(f"{a['name']} | all", counts(rows_of(a))),
                *(numbers_line(f"{a['name']} | {label}", counts(sub)) for label, sub in subsets(a))]
    out += ["", "## Visible refutations by whether the implementer's session had a test command", "",
            "| arm | subset | refuted, test command | refuted, none | not refuted, test command | not refuted, "
            "none | commands unknown |", "|---|---|---|---|---|---|---|"]
    for a in arms:
        out += [crosstab_line(f"{a['name']} | all", counts(rows_of(a))),
                *(crosstab_line(f"{a['name']} | {label}", counts(sub)) for label, sub in subsets(a))]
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
