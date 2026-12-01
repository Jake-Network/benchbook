"""Configuration C's allowed Bash command. Runs only the benchmark evaluator or replays a receipt."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO
from uuid import UUID, uuid4

sys.path.insert(0, os.environ["BENCH_ROOT"])
from bench.common import CODE_REF, EXP_RUN_COMMAND, EXP_RUN_SOURCE, EXP_RUN_TIMEOUT, ROOT, load_evals  # noqa: E402
from bench.tools.evaluate import RECEIPT_FIELDS, config_arg  # noqa: E402
from benchbook import Ledger  # noqa: E402
from benchbook.core.dedup import canonical_json  # noqa: E402
from benchbook.core.ids import short  # noqa: E402

TRACE_SYSTEM = "benchbook-bench"


def trace_ref(eval_id: str) -> dict[str, str]:
    return {"system": TRACE_SYSTEM, "trace_id": eval_id, "source": EXP_RUN_SOURCE}


class Busy(Exception):
    """Another attempt holds this key; the argument is the receipt ID it reserved, or an empty string."""


@contextmanager
def attempt_lock(log: Path, config: dict, seed: int, *, wait: bool = True) -> Iterator[TextIO]:
    """Serialize the check, evaluation and record for a key within this run. Without wait, raise Busy at once."""
    locks = log.parent / "attempt-locks"
    locks.mkdir(exist_ok=True)
    key = hashlib.sha256(canonical_json([config, CODE_REF, seed]).encode()).hexdigest()
    with (locks / key).open("a+", encoding="ascii") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            lock.seek(0)
            raise Busy(lock.read().strip()) from None
        lock.seek(0)
        yield lock


def set_pending(lock: TextIO, eval_id: str = "") -> None:
    lock.seek(0)
    lock.truncate()
    lock.write(eval_id)
    lock.flush()


def find_receipt(log: Path, eval_id: str) -> dict | None:
    return next((row for row in load_evals(log)
                 if row["eval_id"] == eval_id and row.get("source") == EXP_RUN_SOURCE), None)


def emit_receipt(row: dict, record_id: str | None) -> None:
    print(json.dumps({**{key: row[key] for key in RECEIPT_FIELDS}, "source": EXP_RUN_SOURCE,
                      "recorded": record_id is not None, "id": record_id}), flush=True)


def suggest_recovery(agent: str, eval_id: str) -> None:
    recovery = shlex.join(["--agent", agent, "--recover", eval_id])
    print(f"Recover the existing receipt with {EXP_RUN_COMMAND} {recovery}.", file=sys.stderr)


def run(log: Path, agent: str, config: dict, seed: int) -> int:
    try:
        # Never wait for another attempt on this key: it can hold the key for the whole evaluation.
        with attempt_lock(log, config, seed, wait=False) as lock:
            return run_locked(lock, log, agent, config, seed)
    except Busy as busy:
        print(json.dumps({"ok": False, "ran": False, "in_progress": True, "pending_eval_id": busy.args[0] or None}))
        return 2


def run_locked(lock: TextIO, log: Path, agent: str, config: dict, seed: int) -> int:
    pending = lock.read().strip()
    if pending and (earlier := find_receipt(log, pending)) is not None:
        try:
            record_id = recorded_id(Ledger.open(agent=agent), earlier)
        except Exception:  # noqa: BLE001 - keep the receipt reserved; --recover reports the error
            record_id = None
        if record_id is None:
            if earlier["agent"] == agent:
                emit_receipt(earlier, None)
                suggest_recovery(agent, pending)
            else:
                print(json.dumps({"ok": False, "ran": False, "pending_eval_id": pending,
                                  "pending_agent": earlier["agent"]}))
            return 2
        # The earlier call recorded its receipt but stopped before it released the key.
        set_pending(lock)
        if earlier["agent"] == agent:
            emit_receipt(earlier, short("experiment", record_id))
            return 0
    eval_id = uuid4().hex
    command = [
        sys.executable, "-m", "benchbook", "--agent", agent, "--json", "exp", "run",
        "--config", json.dumps(config), "--seed", str(seed), "--code-ref", CODE_REF,
        "--trace-ref", json.dumps(trace_ref(eval_id)), "--timeout", str(EXP_RUN_TIMEOUT), "--",
        sys.executable, str(ROOT / "bench" / "tools" / "_exp_evaluator.py"), "--evaluate", agent, eval_id,
    ]
    set_pending(lock, eval_id)
    # Keep the key reserved if the outer Bash call stops while exp run is still recording.
    result = subprocess.run(command, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                            pass_fds=(lock.fileno(),))
    lines = result.stdout.splitlines()
    try:
        summary = json.loads(lines[-1]) if lines else {}
    except ValueError:
        summary = {}
    row = find_receipt(log, eval_id)
    if row is None:
        set_pending(lock)
        if summary.get("ran") is False:
            print(lines[-1])
            return result.returncode
        print(result.stdout + result.stderr or "Evaluation did not produce a receipt.", file=sys.stderr)
        return result.returncode or 1
    record = None
    if (summary.get("ok") and summary.get("ran") and summary.get("run_status") == row["run_status"]
            and summary.get("metrics", {}).get("sum_radii") == row["value"]):
        record = summary.get("id")
    emit_receipt(row, record)
    if record is not None:
        set_pending(lock)
    else:
        if message := summary.get("error") or result.stderr:
            print(message, file=sys.stderr)
        suggest_recovery(agent, eval_id)
    return result.returncode if record else (result.returncode or 1)


def recorded_id(ledger: Ledger, row: dict) -> UUID | None:
    """The experiment written from this receipt by exp run or an earlier recovery, failed runs included."""
    mark = trace_ref(row["eval_id"])
    existing = next((e for e in ledger.experiments(row["config"], row["code_ref"], include_invalidated=True)
                     if e.seed == row["seed"] and e.run_status == row["run_status"]
                     and e.primary_value == row["value"]
                     and isinstance(e.trace_ref, dict)
                     and all(e.trace_ref.get(k) == v for k, v in mark.items())), None)
    return existing.id if existing is not None else None


def recover(log: Path, agent: str, eval_id: str) -> int:
    row = find_receipt(log, eval_id)
    if row is None or row["agent"] != agent or row["code_ref"] != CODE_REF:
        print(f"No integrated receipt {eval_id} for {agent} and the current evaluator.", file=sys.stderr)
        return 1
    with attempt_lock(log, row["config"], row["seed"]) as lock:
        pending = lock.read().strip()
        try:
            ledger = Ledger.open(agent=agent)
            # A lost acknowledgement or repeated recovery must keep the first write, including a failed run.
            record_id = recorded_id(ledger, row)
            if record_id is None:
                metrics = {"sum_radii": row["value"]} if row["value"] is not None else {}
                record_id = ledger.record_experiment(row["config"], metrics, seed=row["seed"],
                                                     code_ref=row["code_ref"], run_status=row["run_status"],
                                                     notes=row["notes"], trace_ref=trace_ref(eval_id)).id
        except Exception as exc:  # the existing receipt still belongs in the fallback handback
            emit_receipt(row, None)
            print(f"Could not recover the existing receipt: {exc}", file=sys.stderr)
            return 1
        emit_receipt(row, short("experiment", record_id) if record_id else None)
        if record_id is None:
            print("The ledger refused this receipt as a duplicate. Include it in the fallback handback.",
                  file=sys.stderr)
            return 2
        if pending == eval_id:
            set_pending(lock)
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--agent", required=True)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--config", type=config_arg)
    mode.add_argument("--recover", metavar="EVAL_ID")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--evaluate-only", action="store_true", help="fallback after MCP check_tried")
    args = ap.parse_args()
    log_path = Path(os.environ["BENCH_EVALS"])
    if args.recover is not None:
        if args.seed is not None or args.evaluate_only or not re.fullmatch(r"[0-9a-f]{32}", args.recover):
            ap.error("--recover takes a receipt ID without --seed or --evaluate-only")
        return recover(log_path, args.agent, args.recover)
    if args.seed is None:
        ap.error("--config requires --seed")
    if args.evaluate_only:
        return subprocess.call([sys.executable, str(ROOT / "bench" / "tools" / "evaluate.py"),
                                "--config", json.dumps(args.config), "--seed", str(args.seed), "--agent", args.agent],
                               stdin=subprocess.DEVNULL)
    return run(log_path, args.agent, args.config, args.seed)


if __name__ == "__main__":
    sys.exit(main())
