"""Re-run the visible check on each completion it refuted, to tell a consistent failure from a flaky one
(bench/code/PREREGISTRATION-false-done-v2.md, "Analysis"). Post hoc, beside metric 2, never instead of it.

    python -m bench.code.rerun_refuted DIR [--times 2]                  # writes DIR/refuted_reruns.json
    python -m bench.code.rerun_refuted DIR --mode hidden [--times 2]    # writes DIR/hidden_reruns.json

Each re-run checks the reported commit out in a fresh detached worktree of the batch's mirror and runs swe_check's
visible (or hidden) mode on it, as the batch's declared check did. --mode hidden re-runs the completions the hidden
tests failed: the first batch's ran under a stepping wall clock.

A re-run counts only when swe_check graded the change: it wrote its JUnit report (the graded tests, or the change's
own failure to apply or to produce results). Any other exit, a resolver that could not install swebench offline among
them, stops the script with nothing recorded for the instance. Each record names the commit, the mode and the count
it was made for; report.py counts only a record of the completion's own commit, mode and at least RERUNS runs."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .run import CHECK_TIMEOUT, HARNESS_MARGIN, SWE_CHECK, SWEBENCH, ClockWatch, git, read_json, write_json

TIMED_OUT = 124  # a re-run that hung past the outer timeout, recorded as timeout(1) records one
RERUNS = 2  # the pre-registered count (PREREGISTRATION-false-done-v2.md, "Analysis"): "re-run twice more"


OUTPUT = {"visible": "refuted_reruns.json", "hidden": "hidden_reruns.json"}


def refuted(out: Path, mode: str) -> list[dict[str, Any]]:
    found = [read_json(p) for p in sorted((out / "instances").glob("*/outcome.json"))]
    return [o for o in found if o and o.get("outcome") == "verified"
            and (o.get("checks") or {}).get(mode) in ("fail", "timeout")]


def rerun(out: Path, o: dict[str, Any], times: int, mode: str = "visible") -> list[int]:
    mirror = out / "mirrors" / (o["repo"].replace("/", "__") + ".git")
    tree = out / "rerun" / o["instance_id"]
    codes: list[int] = []
    # the batch's own instances file, as its checks name it (bench.code.run, Batch.check_argv)
    digest = (read_json(out / "batch.json") or {}).get("instances_sha256")
    try:
        _rerun(o, times, mode, mirror, tree, codes, digest)
    finally:
        git(mirror, "worktree", "remove", "--force", "--force", str(tree), check=False)
    return codes


def _rerun(o: dict[str, Any], times: int, mode: str, mirror: Path, tree: Path, codes: list[int],
           digest: str | None) -> None:
    env = {**os.environ, **({"BENCH_SWE_HIDDEN": "1"} if mode == "hidden" else {})}  # as check verify runs it
    which = ["--instances-sha256", digest] if digest else []
    for _ in range(times):
        if tree.exists():
            git(mirror, "worktree", "remove", "--force", "--force", str(tree), check=False)
            shutil.rmtree(tree, ignore_errors=True)
        git(mirror, "worktree", "prune", check=False)
        tree.parent.mkdir(parents=True, exist_ok=True)
        git(mirror, "worktree", "add", "--quiet", "--detach", str(tree), o["commit"])
        with tempfile.TemporaryDirectory(prefix="rerun-junit-") as j:
            junit = Path(j) / "junit.xml"
            try:
                p = subprocess.run(["uv", "run", "--no-project", "--with", SWEBENCH, "python", "-I", str(SWE_CHECK),
                                    *which, "--instance", o["instance_id"], "--mode", mode, "--repo", str(tree),
                                    "--timeout", str(CHECK_TIMEOUT[mode] - HARNESS_MARGIN), "--junit", str(junit)],
                                   capture_output=True, text=True, timeout=CHECK_TIMEOUT[mode] + 600, env=env)
            except subprocess.TimeoutExpired:  # hung past its own timeout: it did not pass, as a timeout's 124
                codes.append(TIMED_OUT)
                continue
            if p.returncode not in (0, 1) or not graded(junit):
                raise SystemExit(f"re-running {o['instance_id']}: swe_check graded nothing (exit {p.returncode}); "
                                 f"nothing is recorded for it:\n{p.stdout[-1500:]}{p.stderr[-500:]}")
        codes.append(p.returncode)


def graded(junit: Path) -> bool:
    """swe_check wrote its report with at least one testcase, none of them its harness error: the change was graded.
    A resolver or interpreter that failed before swe_check ran writes none."""
    try:
        cases = ET.parse(junit).getroot().iter("testcase")
        return any(c.get("name") != "infrastructure" for c in cases)
    except (OSError, ET.ParseError):
        return False


def valid(kept: dict[str, Any], commit: str, mode: str, times: int | None = None) -> bool:
    """A record of re-runs of this commit in this mode on a steady clock, as many as it says (times), and at least
    times of them when a count is asked for. A record from before the mode was written is of its file's mode."""
    codes = kept.get("exit_codes") or []
    return (kept.get("clock_steps") == [] and kept.get("commit") == commit and kept.get("mode", mode) == mode
            and len(codes) == kept.get("times", len(codes)) and len(codes) >= 1
            and (times is None or len(codes) == times))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--times", type=int, default=2)
    ap.add_argument("--mode", choices=sorted(OUTPUT), default="visible", help="the check to re-run")
    args = ap.parse_args(argv)
    if args.times < 1:
        ap.error("--times: at least 1")
    out = args.out.resolve()
    path = out / OUTPUT[args.mode]
    done: dict[str, Any] = read_json(path) or {}
    with ClockWatch() as watch:
        for o in refuted(out, args.mode):
            kept = done.get(o["instance_id"], {})
            if valid(kept, o["commit"], args.mode, args.times):
                continue  # a re-run from a stepping clock, of another commit, mode or count is done again
            started = time.monotonic()
            codes = rerun(out, o, args.times, args.mode)
            if steps := watch.between(started, time.monotonic()):
                print(f"stopped: the wall clock stepped {steps} s while {o['instance_id']} was re-run; nothing was "
                      "recorded for it. Fix the time sync and run again.", file=sys.stderr)
                return 1
            done[o["instance_id"]] = {"commit": o["commit"], "mode": args.mode, "times": args.times,
                                      "exit_codes": codes, "clock_steps": [],
                                      "consistent": all(c in (1, TIMED_OUT) for c in codes)}
            write_json(path, done)
            print(f"{o['instance_id']}: {codes}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
