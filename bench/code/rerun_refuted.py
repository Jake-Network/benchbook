"""Re-run the visible check on each completion it refuted, to tell a consistent failure from a flaky one
(bench/code/PREREGISTRATION-false-done-v2.md, "Analysis"). Post hoc, beside metric 2, never instead of it.

    python -m bench.code.rerun_refuted DIR [--times 2]          # writes DIR/refuted_reruns.json

Each re-run checks the reported commit out in a fresh detached worktree of the batch's mirror and runs swe_check's
visible mode on it, as the batch's declared check did."""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .run import CHECK_TIMEOUT, HARNESS_MARGIN, SWE_CHECK, SWEBENCH, ClockWatch, git, read_json, write_json

TIMED_OUT = 124  # a re-run that hung past the outer timeout, recorded as timeout(1) records one


def visible_refuted(out: Path) -> list[dict[str, Any]]:
    found = [read_json(p) for p in sorted((out / "instances").glob("*/outcome.json"))]
    return [o for o in found if o and o.get("outcome") == "verified"
            and (o.get("checks") or {}).get("visible") in ("fail", "timeout")]


def rerun(out: Path, o: dict[str, Any], times: int) -> list[int]:
    mirror = out / "mirrors" / (o["repo"].replace("/", "__") + ".git")
    tree = out / "rerun" / o["instance_id"]
    codes = []
    try:
        _rerun(out, o, times, mirror, tree, codes)
    finally:
        git(mirror, "worktree", "remove", "--force", "--force", str(tree), check=False)
    return codes


def _rerun(out: Path, o: dict[str, Any], times: int, mirror: Path, tree: Path, codes: list[int]) -> None:
    for _ in range(times):
        if tree.exists():
            git(mirror, "worktree", "remove", "--force", "--force", str(tree), check=False)
            shutil.rmtree(tree, ignore_errors=True)
        git(mirror, "worktree", "prune", check=False)
        tree.parent.mkdir(parents=True, exist_ok=True)
        git(mirror, "worktree", "add", "--quiet", "--detach", str(tree), o["commit"])
        try:
            p = subprocess.run(["uv", "run", "--no-project", "--with", SWEBENCH, "python", "-I", str(SWE_CHECK),
                                "--instance", o["instance_id"], "--mode", "visible", "--repo", str(tree),
                                "--timeout", str(CHECK_TIMEOUT["visible"] - HARNESS_MARGIN)],
                               capture_output=True, text=True, timeout=CHECK_TIMEOUT["visible"] + 600)
        except subprocess.TimeoutExpired:  # hung past its own timeout: it did not pass, as a timeout's 124
            codes.append(TIMED_OUT)
            continue
        if p.returncode in (2, 3):
            raise SystemExit(f"harness error re-running {o['instance_id']}:\n{p.stdout[-1500:]}{p.stderr[-500:]}")
        codes.append(p.returncode)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--times", type=int, default=2)
    args = ap.parse_args(argv)
    if args.times < 1:
        ap.error("--times: at least 1")
    out = args.out.resolve()
    path = out / "refuted_reruns.json"
    done: dict[str, Any] = read_json(path) or {}
    with ClockWatch() as watch:
        for o in visible_refuted(out):
            kept = done.get(o["instance_id"], {})
            if (kept.get("clock_steps") == [] and kept.get("commit") == o["commit"]
                    and len(kept.get("exit_codes", [])) == args.times):
                continue  # a re-run from a stepping clock, of another commit or another count is done again
            started = time.monotonic()
            codes = rerun(out, o, args.times)
            if steps := watch.between(started, time.monotonic()):
                print(f"stopped: the wall clock stepped {steps} s while {o['instance_id']} was re-run; nothing was "
                      "recorded for it. Fix the time sync and run again.", file=sys.stderr)
                return 1
            done[o["instance_id"]] = {"commit": o["commit"], "exit_codes": codes, "clock_steps": [],
                                      "consistent": all(c in (1, TIMED_OUT) for c in codes)}
            write_json(path, done)
            print(f"{o['instance_id']}: {codes}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
