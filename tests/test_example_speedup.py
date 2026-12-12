"""examples/python-speedup: the walkthrough runs the whole cycle with real timings; CI checks the flow (records, the
failed candidate, the decision, the report), not that the sieve wins on this machine."""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

from benchbook import Ledger
from benchbook.core import results

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "examples" / "python-speedup" / "walkthrough.sh"


def test_walkthrough(db_url: str, tmp_path: Path) -> None:
    pid = f"speedup-{uuid.uuid4().hex[:6]}"
    env = {k: v for k, v in os.environ.items() if k != "BENCHBOOK_PROJECT"}
    env.update(BENCHBOOK_DATABASE_URL=db_url, BB=f"{sys.executable} -m benchbook.cli", PROJECT=pid,
               TMPDIR=str(tmp_path))
    r = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env, cwd=tmp_path, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "early_exit gave a wrong answer" in r.stdout and "wrong answer: early_exit counted 3285" in r.stdout
    lg = Ledger.open(project=pid, agent="human", database_url=db_url)
    runs = lg.sql_internal("SELECT config->>'impl' AS impl, run_status, author, seed FROM benchbook.experiments"
                           " WHERE project_id=%s ORDER BY created_at", (pid,))
    assert [(x["impl"], x["run_status"]) for x in runs].count(("early_exit", "error")) == 1
    assert sum(x["impl"] == "sieve" and x["run_status"] == "ok" for x in runs) == 3
    assert sum(x["impl"] == "baseline" and x["run_status"] == "ok" for x in runs) == 3
    (s,) = results.summarize(lg).scopes
    assert s.runs.failed == 1 and s.best_observed is not None
    status = lg.sql_internal("SELECT status FROM benchbook.v_claim_status WHERE project_id=%s", (pid,))
    assert [x["status"] for x in status] in (["verified"], ["supported"])  # timings decide, not the test
    if status[0]["status"] == "verified":
        assert s.best_verified is not None and s.best_verified.n == 3
    (report,) = tmp_path.glob("*/speedup-report.md")
    assert report.read_text().startswith(f"# benchbook results: {pid}")
    assert not (ROOT / "examples" / "python-speedup" / ".benchbook").exists()
