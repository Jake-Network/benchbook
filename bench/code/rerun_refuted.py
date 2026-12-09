"""Re-run the visible check on each completion it refuted, to tell a consistent failure from a flaky one
(bench/code/PREREGISTRATION-false-done-v2.md, "Analysis"). Post hoc, beside metric 2, never instead of it.

    python -m bench.code.rerun_refuted DIR [--times 2]                  # writes DIR/refuted_reruns.json
    python -m bench.code.rerun_refuted DIR --mode hidden [--times 2]    # writes DIR/hidden_reruns.json

Each re-run checks the reported commit out in a fresh detached worktree of the batch's mirror, in a directory of its
own under DIR/rerun (a visible and a hidden re-run can run at once), and runs swe_check's
visible (or hidden) mode on it, as the batch's declared check did. --mode hidden re-runs the completions the hidden
tests failed: the first batch's ran under a stepping wall clock.

A run counts only when swe_check graded the change: it exited 0 or 1 and wrote its JUnit report with graded testcases
(the tests, or the change's own failure to apply or to produce results). A run that hangs past the outer timeout is
recorded as hung, with the runs before it, and never counted; its processes and its container are ended before its
worktree is removed (run.run_bounded), and the script goes on to the next completion and runs it again next time. A
process or container that cannot be ended stops the script (the worktree of a process that outlived SIGKILL stays).
Any other end, a resolver that could not install swebench offline among them, stops the script with nothing recorded
for the instance. Each record names the commit, the mode and the count it was made for, and keeps per run the number
of testcases swe_check graded (graded) as the evidence; valid() counts only a record that has it for every run, so a
record written before it was kept (an exit code alone) is never counted. report.py counts a valid record of the
completion's own commit and mode with at least RERUNS runs, and lists the others of that commit as unverified, or as
hung."""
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

from .run import (
    CHECK_TIMEOUT,
    HARNESS_MARGIN,
    SWE_CHECK,
    SWEBENCH,
    ClockWatch,
    Outlived,
    Stop,
    evaluation_id,
    git,
    read_json,
    run_bounded,
    write_json,
)


class Hung(Exception):  # noqa: N818 - an outcome of a run, recorded
    """A run of swe_check did not end within the outer timeout: nothing was graded in it."""

    def __init__(self, seconds: int) -> None:
        super().__init__(f"swe_check did not end within {seconds} s")
        self.seconds = seconds
        self.codes: list[int] = []  # the graded runs before it
        self.graded: list[int] = []


RERUN_GRACE = 600  # seconds past the check's own timeout before a run is hung
RERUNS = 2  # the pre-registered count (PREREGISTRATION-false-done-v2.md, "Analysis"): "re-run twice more"


OUTPUT = {"visible": "refuted_reruns.json", "hidden": "hidden_reruns.json"}


def refuted(out: Path, mode: str) -> list[dict[str, Any]]:
    found = [read_json(p) for p in sorted((out / "instances").glob("*/outcome.json"))]
    return [o for o in found if o and o.get("outcome") == "verified"
            and (o.get("checks") or {}).get(mode) in ("fail", "timeout")]


def rerun(out: Path, o: dict[str, Any], times: int, mode: str = "visible") -> tuple[list[int], list[int]]:
    """(exit codes, testcases graded) of times graded runs of the completion's commit; Hung (the lists hold the runs
    before it) when a run did not end; SystemExit, with nothing recorded, when a run ended ungraded."""
    mirror = out / "mirrors" / (o["repo"].replace("/", "__") + ".git")
    # a worktree of this run alone: a visible and a hidden re-run of the same batch can run at once
    (out / "rerun").mkdir(parents=True, exist_ok=True)
    tree = Path(tempfile.mkdtemp(prefix=f"{o['instance_id']}-{mode}-{os.getpid()}-", dir=out / "rerun"))
    codes: list[int] = []
    graded: list[int] = []
    # the batch's own instances file, as its checks name it (bench.code.run, Batch.check_argv)
    digest = (read_json(out / "batch.json") or {}).get("instances_sha256")
    keep = False
    try:
        _rerun(o, times, mode, mirror, tree, codes, graded, digest)
    except Hung as e:
        e.codes, e.graded = codes, graded
        raise
    except Outlived as e:  # a process of the run may still read its worktree: it stays until the process is ended
        keep = True
        e.args = (f"{e}; its worktree {tree} is kept until then",)
        raise
    finally:
        if not keep:
            git(mirror, "worktree", "remove", "--force", "--force", str(tree), check=False)
            shutil.rmtree(tree, ignore_errors=True)
            git(mirror, "worktree", "prune", check=False)
    return codes, graded


def _rerun(o: dict[str, Any], times: int, mode: str, mirror: Path, tree: Path, codes: list[int], graded: list[int],
           digest: str | None) -> None:
    env = {**os.environ, **({"BENCH_SWE_HIDDEN": "1"} if mode == "hidden" else {})}  # as check verify runs it
    which = ["--instances-sha256", digest] if digest else []
    for k in range(times):
        if k:  # the previous run's checkout goes; the directory stays this run's
            git(mirror, "worktree", "remove", "--force", "--force", str(tree), check=False)
            shutil.rmtree(tree, ignore_errors=True)
            git(mirror, "worktree", "prune", check=False)  # a remove that failed leaves it registered at this path
            tree.mkdir()
        git(mirror, "worktree", "add", "--quiet", "--detach", str(tree), o["commit"])
        with tempfile.TemporaryDirectory(prefix="rerun-junit-") as j:
            junit = Path(j) / "junit.xml"
            try:
                # run_bounded ends the run's processes and removes its containers before rerun removes the worktree
                p = run_bounded(["uv", "run", "--no-project", "--with", SWEBENCH, "python", "-I", str(SWE_CHECK),
                                 *which, "--instance", o["instance_id"], "--mode", mode, "--repo", str(tree),
                                 "--timeout", str(CHECK_TIMEOUT[mode] - HARNESS_MARGIN), "--junit", str(junit)],
                                timeout=CHECK_TIMEOUT[mode] + RERUN_GRACE, env=env, evaluation=evaluation_id("rerun"),
                                containers=True)
            except subprocess.TimeoutExpired as e:
                # swe_check times the tests out itself and grades that; past this outer limit nothing was graded.
                # Recorded as such by main, which goes on to the next completion.
                raise Hung(CHECK_TIMEOUT[mode] + RERUN_GRACE) from e
            n = graded_tests(junit)
            if p.returncode not in (0, 1) or not n:
                raise SystemExit(f"re-running {o['instance_id']}: swe_check graded nothing (exit {p.returncode}); "
                                 f"nothing is recorded for it:\n{p.stdout[-1500:]}{p.stderr[-500:]}")
        codes.append(p.returncode)
        graded.append(n)


def graded_tests(junit: Path) -> int:
    """The testcases swe_check graded in its report, its harness error not among them: 0 when the change was not
    graded. A resolver or interpreter that failed before swe_check ran writes no report."""
    try:
        cases = ET.parse(junit).getroot().iter("testcase")
        return sum(c.get("name") != "infrastructure" for c in cases)
    except (OSError, ET.ParseError):
        return 0


def graded_record(kept: dict[str, Any]) -> bool:
    """The record keeps, for each of its runs, an exit of swe_check's own (0 or 1) and the testcases it graded: what
    shows the runs were graded. A record from before this was kept has exit codes alone."""
    codes, graded = kept.get("exit_codes"), kept.get("graded")
    return (isinstance(codes, list) and isinstance(graded, list) and len(codes) == len(graded) >= 1
            and all(type(c) is int and c in (0, 1) for c in codes)
            and all(type(n) is int and n >= 1 for n in graded))


def valid(kept: dict[str, Any], commit: str, mode: str, times: int | None = None) -> bool:
    """A record of graded re-runs (graded_record) of this commit in this mode on a steady clock, as many as it says
    (times), and that many when a count is asked for. The one rule for the script's cache and for report.py."""
    codes = kept.get("exit_codes") or []
    return (graded_record(kept) and kept.get("clock_steps") == [] and kept.get("commit") == commit
            and kept.get("mode") == mode and kept.get("times") == len(codes)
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
                continue  # one without grading evidence, from a stepping clock, of another commit, mode or count
                # is done again
            started = time.monotonic()
            hung: Hung | None = None
            try:
                codes, graded = rerun(out, o, args.times, args.mode)
            except Hung as e:  # recorded, never counted (valid() needs every run graded), and the next one runs
                codes, graded, hung = e.codes, e.graded, e
            except Stop as e:  # a process or container of the run outlived it: nothing more runs beside it
                print(f"stopped: {e}; nothing was recorded for {o['instance_id']}.", file=sys.stderr)
                return 1
            if steps := watch.between(started, time.monotonic()):
                print(f"stopped: the wall clock stepped {steps} s while {o['instance_id']} was re-run; nothing was "
                      "recorded for it. Fix the time sync and run again.", file=sys.stderr)
                return 1
            record = {"commit": o["commit"], "mode": args.mode, "times": args.times, "exit_codes": codes,
                      "graded": graded, "clock_steps": [], "consistent": hung is None and all(c == 1 for c in codes)}
            if hung is not None:
                record["hung"] = f"run {len(codes) + 1} of {args.times}: {hung}"
            done[o["instance_id"]] = record
            write_json(path, done)
            print(f"{o['instance_id']}: {codes}" + (f", then {record['hung']}; recorded, not counted" if hung else ""),
                  flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
