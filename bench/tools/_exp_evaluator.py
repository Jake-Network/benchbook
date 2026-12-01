"""Bench-only child of exp run. The supervisor logs the exact solver result or its timeout."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.environ["BENCH_ROOT"])
from bench.common import EXP_RUN_TIMEOUT, EvalLog, _solve_cached  # noqa: E402
from bench.tools.evaluate import RECEIPT_FIELDS  # noqa: E402

# Leave time to write the receipt before exp run's deadline.
SOLVE_TIMEOUT = EXP_RUN_TIMEOUT - 30


def bounded_solve(config: str, seed: int) -> dict:
    try:
        result = subprocess.run([sys.executable, __file__, config, str(seed)], capture_output=True, text=True,
                                timeout=SOLVE_TIMEOUT, check=True, stdin=subprocess.DEVNULL)
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        return {"run_status": "timeout", "value": None, "notes": f"solver exceeded {SOLVE_TIMEOUT}s"}
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        return {"run_status": "error", "value": None, "notes": str(exc)[:200]}


def evaluate(agent: str, eval_id: str) -> None:
    config = os.environ["BENCHBOOK_EXP_CONFIG"]
    seed = int(os.environ["BENCHBOOK_EXP_SEED"])
    result = bounded_solve(config, seed)
    log = EvalLog(Path(os.environ["BENCH_EVALS"]))
    try:
        row = log.append(agent, json.loads(config), seed, -1, result, eval_id=eval_id)
    finally:
        log.close()
    print(json.dumps({key: row[key] for key in RECEIPT_FIELDS}), flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "--evaluate":
        evaluate(sys.argv[2], sys.argv[3])
    else:
        print(json.dumps(_solve_cached(sys.argv[1], int(sys.argv[2])), allow_nan=False))
