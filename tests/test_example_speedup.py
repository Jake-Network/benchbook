"""examples/python-speedup: the walkthrough runs the whole cycle with real timings; CI checks the flow (records, the
failed candidate, the decision, the report), not that the sieve wins on this machine."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from benchbook import Ledger
from benchbook.core import results

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "examples" / "python-speedup" / "walkthrough.sh"


def test_walkthrough(db_url: str, tmp_path: Path) -> None:
    pid = "python-speedup"
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    cfg = tmp_path / ".benchbook/config.toml"
    cfg.parent.mkdir()
    cfg.write_text('project = "parent"\n')
    env = dict(os.environ, BENCHBOOK_PROJECT="other", ASSAY_PROJECT="legacy", PROJECT="other",
               BENCHBOOK_DATABASE_URL="invalid", ASSAY_DATABASE_URL="invalid", PGHOST="invalid",
               GIT_DIR=str(tmp_path / ".git"), GIT_WORK_TREE=str(tmp_path), TMPDIR=str(tmp_path))
    # Deliberately inject a test database into the CLI only after the walkthrough cleared the caller's settings.
    cmd = ["bash", str(SCRIPT), "env", f"BENCHBOOK_DATABASE_URL={db_url}", sys.executable, "-m", "benchbook.cli"]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=tmp_path, timeout=300)
    assert cfg.read_text() == 'project = "parent"\n'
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
    (report,) = tmp_path.glob("*/example/speedup-report.md")
    assert report.read_text().startswith(f"# benchbook results: {pid}")
    assert not (ROOT / "examples" / "python-speedup" / ".benchbook").exists()
