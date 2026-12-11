"""`benchbook exp run`: check, run and record one evaluation in a single command.

Each attempt used to cost an agent three tool calls (check_tried, the evaluation, record_experiment), and every
call is a turn that re-reads the context. Here the ledger is asked before the command starts and the result is
recorded when it ends, so the agent types one command. The guarantees follow `benchbook ar run`: an exact earlier
run refuses the attempt before anything runs, and every command that starts is recorded, whether it exits non-zero,
times out or is interrupted."""
from __future__ import annotations

import json
import math
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any
from uuid import UUID

import typer

from ..core.ids import short
from ..core.runner import Interrupted, RunResult, parse_summary, run_command, tail

if TYPE_CHECKING:
    from ..core.ledger import Ledger
    from ..core.models import ExperimentSummary

TIMEOUT_EXIT = 124  # what timeout(1) exits with when it kills the command
RECEIPT = "benchbook: "  # the start of every line exp run adds to stdout
NOTES_MAX = 2000
# Keys of an output JSON object that describe the attempt rather than measure it (the bench wrapper's receipt).
_NOT_METRICS = frozenset({"seed", "run_status", "notes", "invalid", "value", "metrics"})


@dataclass
class Parsed:
    """What the command's output says about the attempt."""

    metrics: dict[str, float | int] = field(default_factory=dict)
    run_status: str | None = None  # a run_status the output names (evaluator.py: "invalid")
    note: str | None = None


def command_line(args: list[str]) -> str:
    """One argument is a shell command line as written (`-- 'make eval && cat score'`); several are quoted and joined,
    so `-- python evaluator.py my file.py` cannot be split differently by the shell."""
    if len(args) == 1:
        return args[0]
    return subprocess.list2cmdline(args) if sys.platform == "win32" else shlex.join(args)


def _number(v: Any) -> float | int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v if math.isfinite(v) else None


def parse_output(text: str, primary: str | None = None) -> Parsed:
    """The two formats the examples already print. `key: number` lines anywhere (runner.parse_summary, the
    autoresearch summary), and a JSON object as the last line (examples/circle-packing/evaluator.py, bench's
    tools/evaluate.py). From the object: every top-level number (or those in a "metrics" object) is a metric;
    "run_status", "invalid" (a reason, so run_status invalid) and "notes" describe the attempt, and "value" is the
    primary metric when the object does not name it. The object wins over summary lines with the same key."""
    from ..core.ledger import RUN_STATUSES

    out = Parsed(metrics=parse_summary(text))
    lines = [x.strip() for x in text.replace("\r", "\n").splitlines() if x.strip()]
    if not lines or not lines[-1].startswith("{"):
        return out
    try:
        obj = json.loads(lines[-1])
    except ValueError:
        return out
    if not isinstance(obj, dict):
        return out
    src = obj["metrics"] if isinstance(obj.get("metrics"), dict) else obj
    for k, v in src.items():
        if (src is not obj or k not in _NOT_METRICS) and (n := _number(v)) is not None:
            out.metrics[str(k)] = n
    if primary and primary not in out.metrics and (n := _number(obj.get("value"))) is not None:
        out.metrics[primary] = n
    if obj.get("run_status") in RUN_STATUSES:
        out.run_status = obj["run_status"]
    if isinstance(obj.get("invalid"), str):
        out.run_status = out.run_status or "invalid"
        out.note = obj["invalid"]
    if isinstance(obj.get("notes"), str) and obj["notes"].strip():
        out.note = f"{out.note}; {obj['notes']}" if out.note else obj["notes"]
    return out


def _earlier_line(e: ExperimentSummary, invalidated: bool = False) -> str:
    value = "" if e.primary_value is None else f" {e.primary_value}"
    return (f"{short('experiment', e.id)} by {e.author} (seed {e.seed}): {e.run_status} {e.outcome}{value}"
            + (" (invalidated)" if invalidated else ""))


def _earlier_data(e: ExperimentSummary, invalidated: bool = False) -> dict[str, Any]:
    return {"id": short("experiment", e.id), "author": e.author, "seed": e.seed, "run_status": e.run_status,
            "outcome": e.outcome, "value": e.primary_value, "notes": e.notes, "invalidated": invalidated}


def _note(msg: str) -> None:
    print(f"note: {msg}", file=sys.stderr, flush=True)


def _check_first(lg: Ledger, config: dict[str, Any], code_ref: str | None, seed: int | None,
                 retry_failed: bool) -> None:
    """Ask the ledger before anything runs. A refuse-mode pack stops here (exit 2) when this config, code_ref and
    seed already ran: a valid ok run can never be recorded again, and a failed one is not retried without
    --retry-failed. An invalidated ok run does not stop it: the new run is recorded as its repeat (DECISIONS.md).
    A notify-mode pack runs it anyway."""
    from .main import STATE, emit

    tried = lg.check_tried(config, code_ref)  # also validates the config, so a bad one never runs
    # Every run of this seed, newest first in the ledger's order: tried.exact holds only the 20 latest runs of the
    # key, whatever their seed.
    runs = [e for e in lg.experiments(config, code_ref, include_invalidated=True) if e.seed == seed][::-1]
    same: list[tuple[ExperimentSummary, bool]] = [(e, False) for e in runs if not e.invalidated]
    same += [(e, True) for e in runs if e.invalidated and e.run_status == "ok"]
    valid = [x for x in same if not x[1]]  # an invalidated run does not hold its seed
    ok_same = [x for x in valid if x[0].run_status == "ok"]
    # Only an invalidated ok run: the ledger records this one as its repeat, whatever failed before it.
    redo = [x for x in same if x[1]] if not ok_same else []
    if valid and lg.pack.dedup_mode != "notify" and (ok_same or not (retry_failed or redo)):
        e, inval = (ok_same or valid)[0]
        hint = ("Use a different seed to replicate, or change the config." if ok_same else
                "It failed before; pass --retry-failed to run it again, or change the config.")
        emit({"ok": False, "ran": False, "duplicate_of": short("experiment", e.id), "dedup_key": tried.dedup_key,
              "earlier": _earlier_data(e, inval), "note": tried.note},
             f"{RECEIPT}not run: duplicate of {_earlier_line(e, inval)}. Same config, code_ref and seed. {hint}")
        raise typer.Exit(2)
    if STATE["json"]:
        return  # the JSON result names the earlier run (duplicate_of); stderr stays quiet
    if same:
        e, inval = (redo or same)[0] if lg.pack.dedup_mode != "notify" else same[0]
        repeat = ("running it again (pack " + lg.pack.name + ": dedup_mode notify)" if lg.pack.dedup_mode == "notify"
                  else "running it again, to be recorded as its repeat" if redo
                  else "it failed; running it again (--retry-failed)")
        _note(f"same config, code_ref and seed as {_earlier_line(e, inval)}; {repeat}")
    others = [e for e in tried.exact if e.seed != seed]
    if others:
        ids = ", ".join(f"{short('experiment', e.id)} (seed {e.seed}, {e.run_status})" for e in others[:3])
        _note(f"this config and code_ref ran {len(others)}x with other seeds, best {tried.best_value}: {ids}"
              + (", ..." if len(others) > 3 else ""))
    if tried.note:
        _note(tried.note)


def _run(cmd: str, timeout: float, env: dict[str, str]) -> tuple[RunResult, str, BaseException | None, Path]:
    """Run with tee so the agent sees the command's own output. An interruption kills the command, becomes an
    error result and is returned, so the caller records the run before it re-raises (as ar run does)."""
    fd, name = tempfile.mkstemp(prefix="benchbook-exp-run-", suffix=".log")
    os.close(fd)
    log = Path(name)
    t0 = time.monotonic()
    interrupted: BaseException | None = None
    try:
        res = run_command(cmd, Path.cwd(), log, timeout, env=env, tee=True)
    except (KeyboardInterrupt, Interrupted) as e:
        interrupted = e
        text = log.read_bytes().decode("utf-8", errors="replace")
        sig = e.args[0] if isinstance(e, Interrupted) else "SIGINT"
        res = RunResult("error", None, parse_summary(text), int((time.monotonic() - t0) * 1000), tail(text),
                        f"interrupted ({sig})")
    return res, log.read_bytes().decode("utf-8", errors="replace"), interrupted, log


_MIN_WAIT = 0.1  # seconds: a lease of 1 s is renewed three times a second
_LOCK_WAIT = 5.0  # seconds a renewal waits for the task locks before it gives up and tries again
_JOIN_WAIT = 1.0  # seconds the end of the run waits for a renewal in flight


class _LeaseKeeper:
    """Renews the agent's lease on the task while the command runs: the agent is blocked in this one tool call (an
    evaluation can take most of an hour) and cannot send heartbeats itself. Each renewal is a heartbeat of the claim
    the run started under (attempt), so a later claim of the same task is not renewed by an earlier run, and it
    never moves the expiry earlier (extend): a lease claimed for longer, or settings.lease_seconds lowered meanwhile,
    is not cut short. It renews once the time left is within settings.lease_seconds, looking again after a third of
    the time left by the database clock (at least 0.1 s, at most 5 minutes).

    The keeper never holds up the run (DECISIONS.md, "Leases"): a renewal waits at most _LOCK_WAIT for the task locks
    (lock_timeout), a failed reading is retried with a backoff from 0.1 s that stays within the time the lease had
    left at the last reading, and the end of the run waits at most _JOIN_WAIT for a renewal in flight. A lost lease
    stops the renewals, not the run: the experiment still belongs to the task it started under. When the run ends
    the lease is read again (three tries), so a takeover after the last renewal is reported; if it cannot be read,
    the result says so (unknown)."""

    def __init__(self, lg: Ledger, task: UUID, attempt: int):
        self.lg, self.task, self.attempt = lg, task, attempt
        self.lost = False
        self.unknown = False  # the lease could not be read when the run ended
        self._deadline: float | None = None  # time.monotonic() when the lease runs out, at the last reading
        self._fails = 0  # failed readings and renewals since the last renewal that worked (or was not needed)
        self._said = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="benchbook-lease", daemon=True)

    def __enter__(self) -> _LeaseKeeper:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(_JOIN_WAIT)  # a daemon: a renewal still waiting on the database is left behind
        if self.lost:
            return
        for wait in (0.0, 0.2, 0.5):
            time.sleep(wait)
            if (left := self._read()) is not None:
                if left == 0.0:
                    self._lose()
                return
        self.unknown = True
        _note(f"could not read the lease on {short('task', self.task)} when the run ended; it may have been lost")

    def _lose(self) -> None:
        with self._said:
            if self.lost:
                return
            self.lost = True
        when = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%SZ")
        _note(f"lease on {short('task', self.task)} lost at {when}; the run goes on")

    def _read(self) -> float | None:
        """Seconds left on the lease (0 once it ran out or is no longer this claim's), None when the database could
        not be asked."""
        try:
            left = self.lg.lease_left(self.task, self.attempt)
        except Exception:  # noqa: BLE001 - a database hiccup must not break the run; try again soon
            self._fails += 1
            return None
        left = max(left or 0.0, 0.0)
        self._deadline = time.monotonic() + left
        return left

    def _interval(self, left: float | None) -> float:
        if left is not None:
            return min(max(left / 3, _MIN_WAIT), 300.0)
        wait: float = _MIN_WAIT * 2.0 ** min(self._fails, 6)  # 0.2 s, 0.4 s, ... 6.4 s while the database is away
        if self._deadline is not None:
            wait = min(wait, max((self._deadline - time.monotonic()) / 3, _MIN_WAIT))
        return wait

    def _loop(self) -> None:
        from ..errors import LeaseLost

        left = self._read()
        while not self._stop.wait(self._interval(left)):
            try:
                left = self._read()
                if left is None:
                    continue  # unreadable: try again, backing off
                if left > self.lg.lease_default():
                    self._fails = 0
                    continue  # longer than a renewal would make it
                self.lg.heartbeat(self.task, attempt=self.attempt, extend=True, lock_wait=_LOCK_WAIT)
                self._fails = 0
                left = self._read()
            except LeaseLost:
                self._lose()
                return
            except Exception:  # noqa: BLE001 - as above, a lock wait that timed out or a refused renewal included
                self._fails += 1  # a renewal refused every time backs off too, not 10 tries a second
                left = None


def _exit_code(res: RunResult, interrupted: BaseException | None) -> int:
    if isinstance(interrupted, Interrupted):
        return 128 + interrupted.signum
    if interrupted is not None:
        return 130  # SIGINT, as a shell reports it
    if res.exit_code is None:
        return TIMEOUT_EXIT
    return res.exit_code


def exp_run(
    cmd: Annotated[list[str], typer.Argument(metavar="CMD", show_default=False,
                                             help="the evaluation command; put -- before it")],
    config: Annotated[str, typer.Option(help="JSON or @file")],
    seed: Annotated[int | None, typer.Option()] = None,
    code_ref: Annotated[str | None, typer.Option("--code-ref")] = None,
    notes: Annotated[str | None, typer.Option()] = None,
    task: Annotated[str | None, typer.Option()] = None,
    artifacts: Annotated[str | None, typer.Option(help="JSON list or @file")] = None,
    trace_ref: Annotated[str | None, typer.Option("--trace-ref", help="JSON object or @file")] = None,
    tokens: Annotated[int | None, typer.Option()] = None,
    cost_usd: Annotated[float | None, typer.Option("--cost-usd")] = None,
    timeout: Annotated[float, typer.Option(help="seconds before the command is killed")] = 600,
    retry_failed: Annotated[bool, typer.Option("--retry-failed",
                                               help="run again when this config, code_ref and seed only failed")]
    = False,
) -> None:
    """Check, run and record one evaluation, so one command replaces exp tried + exp record.

    benchbook exp run --config '{"lr": 3e-4}' --seed 0 -- python eval.py

    Before running: if this config, code_ref and seed already ran, a refuse-mode
    pack prints the earlier run and exits 2 without running (a run that only
    failed runs again with --retry-failed; one that was invalidated runs again
    and is recorded as its repeat). A notify-mode pack runs it anyway and names
    the earlier run.

    The command runs through the shell in the current directory, stdin closed.
    Its stdout and stderr pass through unchanged on stdout. Its environment has
    BENCHBOOK_EXP_CONFIG (the config as JSON) and BENCHBOOK_EXP_SEED.

    Metrics come from its output: "key: number" lines, and a JSON object on the
    last line (numbers are metrics; "run_status", "invalid" and "notes" describe
    the attempt; "value" is the primary metric if the object does not name it).

    Every run is recorded, failures included: a non-zero exit is run_status
    error, the timeout is timeout, Ctrl-C/SIGTERM/SIGHUP is error (cause in notes).

    Output: after the command's output, one line on stdout that starts with
    "benchbook: ", e.g. "benchbook: recorded e:1a2b3c4d improved sum_radii=2.63
    (ok, 1.2s)". With --json that last line is a JSON object. Notes about
    earlier runs go to stderr.

    Exit code: the command's own; 124 after the timeout; 128+N after signal N
    (130 for Ctrl-C); 2 when a duplicate was not run, or not recorded because
    another agent recorded the same run meanwhile; 1 for a usage error or a run
    that could not be recorded.

    Without --task the experiment belongs to the one task you hold a lease on
    when the command starts, if there is exactly one (a lease claimed while it
    runs does not count). While the command runs, exp run renews your lease on
    that task (a heartbeat a third of the way to its expiry, at most every
    5 minutes). If the lease is lost anyway, the run goes on and is still
    recorded under the task; a note on stderr says so, and --json adds
    "lease_lost": true."""
    from .main import STATE, die, emit, ledger, load_json

    line = command_line(cmd)
    if not line.strip():
        die("give the command to run after --")
    lg = ledger()
    cfg = load_json(config, "--config")
    trace = load_json(trace_ref, "--trace-ref")
    if trace is not None and not isinstance(trace, dict):
        die("--trace-ref: must be a JSON object")
    arts = load_json(artifacts, "--artifacts")
    # The task is settled before the run: a lease lost while it runs does not unlink the experiment, and a lease
    # claimed while it runs does not link it.
    leases = lg.live_leases()
    task_id: UUID | None = None
    if task is not None:
        task_id = lg.resolve(task, ["task"])[1]
    elif len(leases) == 1:
        task_id = leases[0].id
    elif len(leases) > 1:
        print(f"warning: you hold {len(leases)} tasks ({', '.join(t.short_id for t in leases)}); pass --task so "
              "this experiment shows up in the briefs of related tasks", file=sys.stderr)
    _check_first(lg, cfg, code_ref, seed, retry_failed)

    env = {**os.environ, "BENCHBOOK_EXP_CONFIG": json.dumps(cfg, ensure_ascii=False)}
    env.pop("BENCHBOOK_EXP_SEED", None)
    if seed is not None:
        env["BENCHBOOK_EXP_SEED"] = str(seed)
    held = next((t for t in leases if t.id == task_id), None)
    keeper = _LeaseKeeper(lg, held.id, held.attempts) if held is not None else None
    if keeper is None:
        res, text, interrupted, log = _run(line, timeout, env)
    else:
        with keeper:
            res, text, interrupted, log = _run(line, timeout, env)

    parsed = parse_output(text, lg.project.primary_metric)
    status, reason = res.run_status, res.reason
    if status == "ok" and parsed.run_status not in (None, "ok"):
        status, reason = str(parsed.run_status), parsed.note or f"the output says run_status {parsed.run_status}"
    if status == "ok":
        missing = [m for m in lg.pack.ok_metrics_required if m not in parsed.metrics]
        if missing:
            status, reason = "error", f"no {', '.join(missing)} in the output"
    note = notes or ""
    if status == "ok" and parsed.note:
        note = f"{note}\n{parsed.note}" if note else parsed.note
    elif status != "ok":
        cause = f"[{reason}] output tail:\n{res.log_tail}"
        note = f"{note}\n{cause}" if note else cause
    code = _exit_code(res, interrupted)
    record: dict[str, Any] = {
        "config": cfg, "metrics": parsed.metrics, "run_status": status, "seed": seed, "code_ref": code_ref,
        "notes": note[:NOTES_MAX] or None, "task_id": task_id, "artifacts": arts,
        "trace_ref": {"cmd": line, "exit_code": res.exit_code, **(trace or {})}, "duration_ms": res.duration_ms,
        "tokens": tokens, "cost_usd": cost_usd}
    if text and not text.endswith("\n"):
        sys.stdout.write("\n")  # the line exp run adds starts on its own line
    try:
        r = lg.record_experiment(**record, auto_task=False)
    except Exception as e:  # noqa: BLE001 - the run happened: say so and keep its output
        die(f"the command ran ({status}, exit code {code}) but could not be recorded: {e}. Its output is in {log}; "
            f"record it with benchbook exp record --config '{json.dumps(cfg)}' ...")
    log.unlink(missing_ok=True)
    dup = short("experiment", r.duplicate_of) if r.duplicate_of is not None else None
    secs = f"{res.duration_ms / 1000:.1f}s"
    lost: dict[str, Any] = ({"lease_lost": True} if keeper is not None and keeper.lost
                            else {"lease_unknown": True} if keeper is not None and keeper.unknown else {})
    if r.id is None:  # another agent recorded the same ok run while this one ran (refuse mode)
        emit({"ok": False, "ran": True, "run_status": status, "exit_code": res.exit_code, "metrics": parsed.metrics,
              "duplicate_of": dup, "dedup_key": r.dedup_key, **lost},
             f"{RECEIPT}not recorded: duplicate of {dup}, recorded while this ran ({status}, {secs})")
        raise typer.Exit(2)
    rid = short("experiment", r.id)
    data: dict[str, Any] = {"ok": True, "ran": True, "id": rid, "outcome": r.outcome, "is_new_best": r.is_new_best,
                            "run_status": status, "exit_code": res.exit_code, "reason": reason or None,
                            "metrics": parsed.metrics, "duration_ms": res.duration_ms, "duplicate_of": dup, **lost}
    if r.notice is not None:
        data["notice"] = r.notice
        if not STATE["json"]:
            print(f"notice: {r.notice}", file=sys.stderr)
    pm = lg.project.primary_metric
    value = f" {pm}={r.primary_value}" if pm and r.primary_value is not None else ""
    emit(data, f"{RECEIPT}recorded {rid} {r.outcome}{value}{'  ★ new best' if r.is_new_best else ''} "
               f"({status}{': ' + reason if reason else ''}, {secs})" + (f", repeat of {dup}" if dup else ""))
    if code:
        raise typer.Exit(code)
