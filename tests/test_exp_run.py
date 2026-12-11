"""benchbook exp run: check_tried, the command (through the core runner, with tee) and record_experiment in one
command. Exit codes and output pass through; every run that starts is recorded."""
from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from benchbook import Ledger
from benchbook.cli import main as cli
from benchbook.cli.exp_run import command_line, parse_output
from benchbook.errors import LeaseLost
from benchbook.hooks import citations
from tests.conftest import make_project
from tests.test_dedup_mode import notify_project  # noqa: F401 - fixture

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")


def _script(tmp_path: Path, name: str, body: str) -> list[str]:
    """The argv after --: this interpreter running a script file (no quoting differs between shells)."""
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return [sys.executable, str(path)]


@pytest.fixture
def run(tmp_path: Path, db_url: str, project: str):  # type: ignore[no-untyped-def]
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "BENCHBOOK_PROJECT": project, "BENCHBOOK_AGENT": "w1"}

    def go(*args: str, project_id: str | None = None, **kw: Any) -> subprocess.CompletedProcess[str]:
        e = {**env, "BENCHBOOK_PROJECT": project_id} if project_id else env
        return subprocess.run([sys.executable, "-m", "benchbook.cli", "exp", "run", *args], capture_output=True,
                              text=True, cwd=tmp_path, env=e, timeout=120, **kw)
    return go


def _exps(lg: Ledger) -> list[dict[str, Any]]:
    return lg.sql_internal("SELECT * FROM benchbook.experiments WHERE project_id=%s ORDER BY created_at",
                           (lg.project_id,))


def _receipt_id(stdout: str) -> str:
    last = stdout.rstrip("\n").splitlines()[-1]
    assert last.startswith("benchbook: recorded e:"), stdout
    return last.split()[2]


# output parsing ------------------------------------------------------------------------------------
def test_metrics_come_from_the_formats_the_examples_print() -> None:
    # runner.parse_summary lines (autoresearch's summary)
    assert parse_output("step 1\nval_bpb: 0.99\npeak_vram_mb: 100\n").metrics == {"val_bpb": 0.99, "peak_vram_mb": 100}
    # examples/circle-packing/evaluator.py: a JSON object on the last line
    p = parse_output('working\n{"sum_radii": 2.5, "max_violation": 0.0}\n')
    assert p.metrics == {"sum_radii": 2.5, "max_violation": 0.0} and p.run_status is None
    p = parse_output('{"invalid": "constraint violated by 0.1", "run_status": "invalid"}')
    assert p.metrics == {} and p.run_status == "invalid" and p.note == "constraint violated by 0.1"
    # bench/tools/evaluate.py's receipt: "value" is the primary metric, the seed is not a metric
    receipt = {"eval_id": "x", "config": {"iters": 10}, "code_ref": "c", "seed": 3, "run_status": "ok",
               "value": 2.6, "notes": "SLSQP did not converge"}
    p = parse_output(json.dumps(receipt), primary="sum_radii")
    assert p.metrics == {"sum_radii": 2.6} and p.run_status == "ok" and p.note == "SLSQP did not converge"
    assert parse_output(json.dumps({"metrics": {"seed": 1, "a": True}, "b": 2})).metrics == {"seed": 1}
    assert parse_output('{"x": NaN, "y": Infinity, "z": 1}\nnot json').metrics == {}
    assert parse_output('{"x": NaN, "y": Infinity, "z": 1}').metrics == {"z": 1}


def test_command_line_keeps_one_argument_as_a_shell_line() -> None:
    assert command_line(["make eval && cat score"]) == "make eval && cat score"
    if sys.platform != "win32":
        assert shlex.split(command_line(["python", "my file.py", "--x=1"])) == ["python", "my file.py", "--x=1"]


# one command per attempt ---------------------------------------------------------------------------
def test_ok_run_passes_output_through_and_records_its_metrics(run, tmp_path: Path, lead: Ledger) -> None:  # type: ignore[no-untyped-def]
    body = ("import os, sys\nprint('cfg', os.environ['BENCHBOOK_EXP_CONFIG'], os.environ['BENCHBOOK_EXP_SEED'])\n"
            "sys.stderr.write('to stderr\\n')\nprint('score: 2.5')\nsys.stdout.write('no newline at the end')\n")
    argv = _script(tmp_path, "ok.py", body)
    exp_env = {**os.environ, "BENCHBOOK_EXP_CONFIG": '{"lr": 0.1}', "BENCHBOOK_EXP_SEED": "4"}
    plain = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=exp_env).stdout
    r = run("--config", '{"lr": 0.1}', "--seed", "4", "--code-ref", "v1", "--notes", "first try", "--", *argv)
    assert r.returncode == 0, r.stderr
    assert 'cfg {"lr": 0.1} 4\n' in plain and plain.endswith("no newline at the end")
    out, receipt = r.stdout.rsplit("\n", 2)[:2]
    assert out == plain  # unchanged; the line exp run adds starts on a line of its own
    assert receipt.startswith("benchbook: recorded e:") and "improved score=2.5  ★ new best (ok, " in receipt
    assert r.stdout.endswith("\n")
    rid = _receipt_id(r.stdout)
    [e] = _exps(lead)
    assert f"e:{str(e['id'])[:8]}" == rid and e["author"] == "w1"
    assert (e["config"], e["seed"], e["code_ref"], e["run_status"]) == ({"lr": 0.1}, 4, "v1", "ok")
    assert e["metrics"] == {"score": 2.5} and e["notes"] == "first try" and e["duration_ms"] >= 0
    assert e["trace_ref"]["exit_code"] == 0 and str(tmp_path / "ok.py") in e["trace_ref"]["cmd"]
    assert citations._receipt(r.stdout.strip() + "\n" + r.stderr, "e", False) == rid  # the capture hook's view


def test_json_mode_puts_one_json_line_after_the_output(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    argv = _script(tmp_path, "eval.py", 'import json\nprint(json.dumps({"score": 1.5, "max_violation": 0.0}))\n')
    r = run("--config", '{"a": 1}', "--json", "--", *argv)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert json.loads(lines[0]) == {"score": 1.5, "max_violation": 0.0} and len(lines) == 2
    res = json.loads(lines[1])
    assert res["ok"] and res["ran"] and res["run_status"] == "ok" and res["exit_code"] == 0
    assert res["metrics"] == {"score": 1.5, "max_violation": 0.0} and res["outcome"] == "improved"
    assert citations._receipt(r.stdout.strip(), "e", False) == res["id"]


def test_invalid_result_named_by_the_output_is_recorded_as_invalid(run, tmp_path: Path, lead: Ledger) -> None:  # type: ignore[no-untyped-def]
    line = '{"invalid": "expected 26 circles, got 25", "run_status": "invalid"}'
    argv = _script(tmp_path, "bad.py", f"print({line!r})\n")
    r = run("--config", '{"a": 2}', "--", *argv)
    assert r.returncode == 0, r.stderr  # the command's exit code
    assert "failed (invalid: expected 26 circles, got 25" in r.stdout.splitlines()[-1]
    [e] = _exps(lead)
    assert e["run_status"] == "invalid" and e["outcome"] == "failed" and "expected 26 circles" in e["notes"]


def test_refuse_mode_does_not_run_an_exact_repeat(run, tmp_path: Path, lead: Ledger) -> None:  # type: ignore[no-untyped-def]
    argv = _script(tmp_path, "count.py", "open('ran', 'a').write('x')\nprint('score: 1')\n")
    first = run("--config", '{"a": 3}', "--seed", "0", "--", *argv)
    assert first.returncode == 0, first.stderr
    fid = _receipt_id(first.stdout)
    again = run("--config", '{"a": 3}', "--seed", "0", "--", *argv)
    assert again.returncode == 2  # as exp record exits for a refused duplicate
    assert (tmp_path / "ran").read_text() == "x"  # not run again
    assert again.stdout.startswith(f"benchbook: not run: duplicate of {fid} by w1 (seed 0): ok improved 1.0")
    assert citations._receipt(again.stdout.strip(), "e", False) is None
    js = run("--config", '{"a": 3}', "--seed", "0", "--json", "--", *argv)
    data = json.loads(js.stdout)
    assert js.returncode == 2 and data["ok"] is False and data["ran"] is False and data["duplicate_of"] == fid
    assert data["earlier"]["value"] == 1.0
    other = run("--config", '{"a": 3}', "--seed", "1", "--", *argv)  # another seed is a replicate: it runs
    assert other.returncode == 0 and (tmp_path / "ran").read_text() == "xx"
    assert fid in other.stderr and "other seeds" in other.stderr
    assert len(_exps(lead)) == 2


def test_refuse_mode_reruns_an_invalidated_seed(run, tmp_path: Path, lead: Ledger) -> None:  # type: ignore[no-untyped-def]
    argv = _script(tmp_path, "count.py", "open('ran', 'a').write('x')\nprint('score: 1')\n")
    first = run("--config", '{"a": 5}', "--seed", "0", "--", *argv)
    assert first.returncode == 0, first.stderr
    fid = _receipt_id(first.stdout)
    lead.decide(fid, "invalidated", "human", "the machine slept mid-run")
    again = run("--config", '{"a": 5}', "--seed", "0", "--", *argv)
    assert again.returncode == 0, again.stdout + again.stderr
    assert (tmp_path / "ran").read_text() == "xx"  # it ran
    assert f"repeat of {fid}" in again.stdout and "(invalidated); running it again" in again.stderr
    rid = _receipt_id(again.stdout)
    dup = {str(r["id"])[:8]: r["duplicate_of"] for r in _exps(lead)}  # not by created_at: the clock may step
    assert dup[fid[2:]] is None and str(dup[rid[2:]])[:8] == fid[2:]
    third = run("--config", '{"a": 5}', "--seed", "0", "--", *argv)  # the valid repeat holds the seed now
    assert third.returncode == 2 and (tmp_path / "ran").read_text() == "xx"
    assert third.stdout.startswith(f"benchbook: not run: duplicate of {rid}")


def test_an_earlier_failure_does_not_block_an_invalidated_seed(run, tmp_path: Path, lead: Ledger) -> None:  # type: ignore[no-untyped-def]
    """Review finding: a failed run before the invalidated ok one made exp run ask for --retry-failed, although the
    ledger records the new run as the invalidated run's repeat."""
    crash = _script(tmp_path, "crash.py", "import sys\nsys.exit(3)\n")
    ok = _script(tmp_path, "count.py", "open('ran', 'a').write('x')\nprint('score: 1')\n")
    assert run("--config", '{"a": 7}', "--seed", "0", "--", *crash).returncode == 3
    first = run("--config", '{"a": 7}', "--seed", "0", "--retry-failed", "--", *ok)
    assert first.returncode == 0, first.stderr
    oid = _receipt_id(first.stdout)
    lead.decide(oid, "invalidated", "human", "the machine slept mid-run")
    again = run("--config", '{"a": 7}', "--seed", "0", "--", *ok)
    assert again.returncode == 0, again.stdout + again.stderr
    assert (tmp_path / "ran").read_text() == "xx" and f"repeat of {oid}" in again.stdout
    assert f"{oid} by w1 (seed 0): ok" in again.stderr and "recorded as its repeat" in again.stderr


def test_a_trace_ref_that_is_not_an_object_does_not_stop_another_seed(run, tmp_path: Path, lead: Ledger) -> None:  # type: ignore[no-untyped-def]
    """Review finding: exp record --trace-ref takes any JSON value, and ExperimentRecord took only an object, so one
    stored URL made Ledger.experiments, and every exp run of that config, fail before the command started."""
    w = lead.as_agent("w1")
    url = "https://ci.example/run/123"
    w.record_experiment({"a": 8}, {"score": 1.0}, seed=0, trace_ref=url)  # type: ignore[arg-type]
    assert [r.trace_ref for r in w.experiments({"a": 8})] == [url]
    argv = _script(tmp_path, "count.py", "open('ran', 'a').write('x')\nprint('score: 1')\n")
    other = run("--config", '{"a": 8}', "--seed", "1", "--", *argv)
    assert other.returncode == 0, other.stdout + other.stderr
    assert (tmp_path / "ran").read_text() == "x"


def test_refuse_mode_finds_its_seed_among_more_than_20_runs(run, tmp_path: Path, lead: Ledger) -> None:  # type: ignore[no-untyped-def]
    w = lead.as_agent("w1")
    for s in range(25):  # seed 0 first: check_tried's 20 latest no longer include it
        w.record_experiment({"a": 6}, {"score": 1.0}, seed=s)
    argv = _script(tmp_path, "count.py", "open('ran', 'a').write('x')\nprint('score: 1')\n")
    again = run("--config", '{"a": 6}', "--seed", "0", "--", *argv)
    assert again.returncode == 2 and not (tmp_path / "ran").exists()
    assert again.stdout.startswith("benchbook: not run: duplicate of")


def test_failures_are_recorded_and_retried_only_on_request(run, tmp_path: Path, lead: Ledger) -> None:  # type: ignore[no-untyped-def]
    argv = _script(tmp_path, "crash.py", "import sys\nprint('loading')\nprint('Traceback: boom')\nsys.exit(3)\n")
    r = run("--config", '{"a": 4}', "--", *argv)
    assert r.returncode == 3  # passed through
    assert r.stdout.startswith("loading\nTraceback: boom\n") and "failed (error: exit 3" in r.stdout
    [e] = _exps(lead)
    assert e["run_status"] == "error" and e["trace_ref"]["exit_code"] == 3
    assert e["notes"].startswith("[exit 3] output tail:") and "Traceback: boom" in e["notes"]
    again = run("--config", '{"a": 4}', "--", *argv)
    assert again.returncode == 2 and "--retry-failed" in again.stdout and len(_exps(lead)) == 1
    retry = run("--config", '{"a": 4}', "--retry-failed", "--", *argv)
    assert retry.returncode == 3 and "it failed; running it again" in retry.stderr and len(_exps(lead)) == 2


def test_timeout_is_recorded_as_timeout(run, tmp_path: Path, lead: Ledger) -> None:  # type: ignore[no-untyped-def]
    argv = _script(tmp_path, "slow.py", "import time\nprint('started', flush=True)\ntime.sleep(60)\n")
    t0 = time.monotonic()
    r = run("--config", '{"a": 5}', "--timeout", "1", "--", *argv)
    assert r.returncode == 124 and time.monotonic() - t0 < 30
    assert r.stdout.startswith("started\n") and "failed (timeout: timeout after 1s" in r.stdout
    [e] = _exps(lead)
    assert e["run_status"] == "timeout" and e["trace_ref"]["exit_code"] is None and "started" in e["notes"]


@posix_only
@pytest.mark.parametrize(("sig", "code"), [(signal.SIGTERM, 143), (signal.SIGINT, 130)])
def test_interrupt_is_recorded_before_exiting(tmp_path: Path, db_url: str, project: str, lead: Ledger,
                                              sig: int, code: int) -> None:
    argv = _script(tmp_path, "long.py", "import time\nopen('started', 'w').write('1')\nprint('working', flush=True)\n"
                                        "time.sleep(60)\n")
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "BENCHBOOK_PROJECT": project, "BENCHBOOK_AGENT": "w1"}
    p = subprocess.Popen([sys.executable, "-m", "benchbook.cli", "exp", "run", "--config", '{"a": 6}', "--", *argv],
                         cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 60
    while not (tmp_path / "started").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.3)
    p.send_signal(sig)
    out, err = p.communicate(timeout=60)
    assert p.returncode == code, err
    assert out.startswith("working\n") and "failed (error: interrupted (" in out
    [e] = _exps(lead)
    assert e["run_status"] == "error" and e["notes"].startswith(f"[interrupted ({signal.Signals(sig).name})]")


def test_a_required_metric_missing_from_the_output_is_an_error(run, tmp_path: Path, db_url: str) -> None:  # type: ignore[no-untyped-def]
    pid = make_project(db_url, metric="val_bpb", direction="min", pack="ml-research")
    argv = _script(tmp_path, "train.py", "print('loss: 1.0')\n")
    r = run("--config", '{"partition": "p"}', "--", *argv, project_id=pid)
    assert r.returncode == 0 and "failed (error: no val_bpb in the output" in r.stdout
    lg = Ledger.open(project=pid, agent="lead", database_url=db_url)
    [e] = _exps(lg)
    assert e["run_status"] == "error" and e["metrics"] == {"loss": 1.0}


def test_a_bad_config_never_runs(run, tmp_path: Path, lead: Ledger) -> None:  # type: ignore[no-untyped-def]
    argv = _script(tmp_path, "touch.py", "open('ran', 'w').write('x')\n")
    r = run("--config", "{not json", "--", *argv)
    assert r.returncode == 1 and "--config" in r.stderr
    assert run("--config", "[1]", "--", *argv).returncode == 1
    assert run("--config", "{}").returncode == 1  # no command
    assert not (tmp_path / "ran").exists() and _exps(lead) == []


def test_task_linkage_follows_the_one_lease(run, tmp_path: Path, lead: Ledger, db_url: str, project: str) -> None:  # type: ignore[no-untyped-def]
    [tid] = lead.create_tasks([{"title": "explore"}])
    w1 = Ledger.open(project=project, agent="w1", database_url=db_url)
    assert w1.next_task() is not None
    argv = _script(tmp_path, "ok.py", "print('score: 1')\n")
    assert run("--config", '{"a": 7}', "--", *argv).returncode == 0
    assert _exps(lead)[0]["task_id"] == tid


def _heartbeats(lg: Ledger, tid: Any) -> list[dict[str, Any]]:
    return lg.sql_internal("SELECT agent_id FROM benchbook.task_events WHERE task_id=%s AND event='heartbeat'",
                           (tid,))


def test_exp_run_keeps_the_lease_while_the_command_runs(run, tmp_path: Path, lead: Ledger, db_url: str,  # type: ignore[no-untyped-def]
                                                        project: str) -> None:
    """The agent is blocked in exp run and cannot send heartbeats (a SciFact evaluation ran up to 53 minutes against
    a 900 s lease); exp run renews the lease itself, so a run longer than several leases keeps its task."""
    lead.update_settings({"lease_seconds": 4})  # every renewal adds 4 s: the 9 s run outlives two leases
    [tid] = lead.create_tasks([{"title": "long eval"}])
    w1 = Ledger.open(project=project, agent="w1", database_url=db_url)
    w1.claim_task(tid)
    argv = _script(tmp_path, "slow.py", "import time\ntime.sleep(9)\nprint('score: 1')\n")
    r = run("--config", '{"a": 1}', "--json", "--", *argv)
    assert r.returncode == 0, r.stderr
    assert "lease_lost" not in json.loads(r.stdout.splitlines()[-1]) and "lost at" not in r.stderr
    t = lead.get_task(tid)
    assert t.status == "claimed" and t.lease_owner == "w1"
    assert (w1.lease_left(tid) or 0) > 0
    assert len(_heartbeats(lead, tid)) >= 2 and {b["agent_id"] for b in _heartbeats(lead, tid)} == {"w1"}
    assert _exps(lead)[0]["task_id"] == tid


def test_a_lease_lost_during_the_run_keeps_the_experiment_on_its_task(tmp_path: Path, lead: Ledger, db_url: str,
                                                                        project: str) -> None:
    """Another agent takes the task over while the command runs: the run goes on, is recorded under the task it
    started under, and says the lease was lost (stderr note, lease_lost in --json)."""
    lead.update_settings({"lease_seconds": 3})  # renewals every second, so the loss is seen while the run lasts
    [tid] = lead.create_tasks([{"title": "long eval"}])
    Ledger.open(project=project, agent="w1", database_url=db_url).claim_task(tid)
    argv = _script(tmp_path, "slow.py", "import time\nopen('started', 'w').write('1')\ntime.sleep(6)\n"
                                        "print('score: 1')\n")
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "BENCHBOOK_PROJECT": project, "BENCHBOOK_AGENT": "w1"}
    p = subprocess.Popen([sys.executable, "-m", "benchbook.cli", "exp", "run", "--config", '{"a": 1}', "--json", "--",
                          *argv], cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 60
    while not (tmp_path / "started").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    # The keeper renews the lease, so it is run out by hand before another agent can take the task.
    lead.sql_internal("UPDATE benchbook.tasks SET lease_expires_at = clock_timestamp() - interval '1 second'"
                      " WHERE id=%s RETURNING id", (tid,))
    Ledger.open(project=project, agent="w2", database_url=db_url).claim_task(tid)
    out, err = p.communicate(timeout=60)
    assert p.returncode == 0, err
    res = json.loads(out.splitlines()[-1])
    assert res["ok"] and res["lease_lost"] is True
    assert f"note: lease on {lead.get_task(tid).short_id} lost at " in err and "benchbook: " not in err
    assert _exps(lead)[0]["task_id"] == tid and lead.get_task(tid).lease_owner == "w2"


def test_exp_run_renews_only_a_lease_of_its_own(run, tmp_path: Path, lead: Ledger, db_url: str,  # type: ignore[no-untyped-def]
                                                project: str) -> None:
    """No lease, or --task naming a task another agent holds: no renewals, and the experiment still links to
    --task."""
    lead.update_settings({"lease_seconds": 3})  # a keeper would renew within the 2.5 s run
    [tid] = lead.create_tasks([{"title": "held by w2"}])
    Ledger.open(project=project, agent="w2", database_url=db_url).claim_task(tid)
    argv = _script(tmp_path, "slow.py", "import time\ntime.sleep(2.5)\nprint('score: 1')\n")
    assert run("--config", '{"a": 1}', "--", *argv).returncode == 0
    assert run("--task", str(tid), "--config", '{"a": 2}', "--", *argv).returncode == 0
    assert _heartbeats(lead, tid) == []
    assert [e["task_id"] for e in _exps(lead)] == [None, tid]


def test_exp_run_does_not_shorten_a_longer_lease(run, tmp_path: Path, lead: Ledger, db_url: str,  # type: ignore[no-untyped-def]
                                                project: str) -> None:
    """Review: a renewal extends to now + settings.lease_seconds, so renewing a lease claimed for longer cut it short
    (claimed for 7200 s, cut to 900 s after the first renewal). The keeper renews only once the time left is within
    settings.lease_seconds."""
    lead.update_settings({"lease_seconds": 2})
    [tid] = lead.create_tasks([{"title": "long"}])
    Ledger.open(project=project, agent="w1", database_url=db_url).claim_task(tid, lease_seconds=12)
    before = lead.get_task(tid).lease_expires_at
    argv = _script(tmp_path, "slow.py", "import time\ntime.sleep(6)\nprint('score: 1')\n")
    assert run("--config", '{"a": 1}', "--", *argv).returncode == 0
    assert lead.get_task(tid).lease_expires_at == before and _heartbeats(lead, tid) == []


def _start(tmp_path: Path, db_url: str, project: str, *args: str) -> subprocess.Popen[str]:
    """exp run (as w1, --json) of a command that writes 'started' and then waits for the test to write 'go'."""
    argv = _script(tmp_path, "gated.py", "import os, time\nopen('started', 'w').write('1')\n"
                                         "while not os.path.exists('go'):\n    time.sleep(0.05)\nprint('score: 1')\n")
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "BENCHBOOK_PROJECT": project, "BENCHBOOK_AGENT": "w1"}
    p = subprocess.Popen([sys.executable, "-m", "benchbook.cli", "exp", "run", *args, "--json", "--", *argv],
                         cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 60
    while not (tmp_path / "started").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    return p


def _finish(tmp_path: Path, p: subprocess.Popen[str]) -> tuple[dict[str, Any], str]:
    (tmp_path / "go").write_text("1")
    out, err = p.communicate(timeout=60)
    return json.loads(out.splitlines()[-1]), err


def _take_over(lead: Ledger, tid: Any, db_url: str, project: str, agent: str = "w2") -> None:
    lead.sql_internal("UPDATE benchbook.tasks SET lease_expires_at = clock_timestamp() - interval '1 second'"
                      " WHERE id=%s RETURNING id", (tid,))
    Ledger.open(project=project, agent=agent, database_url=db_url).claim_task(tid)


@pytest.mark.parametrize("held_at_start", [0, 2])
def test_a_lease_claimed_during_the_run_does_not_take_the_experiment(tmp_path: Path, lead: Ledger, db_url: str,
                                                                     project: str, held_at_start: int) -> None:
    """Review: with no lease (or two) when the command started, a task claimed while it ran got the experiment: the
    SDK read a None task_id as 'the one lease held now'. The task is settled when the run starts."""
    tids = lead.create_tasks([{"title": f"t{i}"} for i in range(3)])
    w1 = Ledger.open(project=project, agent="w1", database_url=db_url)
    for tid in tids[:held_at_start]:
        w1.claim_task(tid)
    p = _start(tmp_path, db_url, project, "--config", '{"a": 1}')
    if held_at_start:
        w1.complete_task(tids[0])  # two leases at the start, one now
    else:
        w1.claim_task(tids[2])  # none at the start, one now
    res, err = _finish(tmp_path, p)
    assert res["ok"], err
    assert len(w1.live_leases()) == 1 and _exps(lead)[0]["task_id"] is None


def test_a_takeover_after_the_last_renewal_is_reported(tmp_path: Path, lead: Ledger, db_url: str,
                                                       project: str) -> None:
    """Review: another agent took the task over just before the run ended, between two renewals: neither stderr nor
    --json said the lease was lost. exp run reads the lease once more when the run ends."""
    [tid] = lead.create_tasks([{"title": "long eval"}])  # lease 900 s: no renewal while the run lasts
    Ledger.open(project=project, agent="w1", database_url=db_url).claim_task(tid)
    p = _start(tmp_path, db_url, project, "--config", '{"a": 1}')
    _take_over(lead, tid, db_url, project)
    res, err = _finish(tmp_path, p)
    assert res["ok"] and res["lease_lost"] is True, err
    assert f"note: lease on {lead.get_task(tid).short_id} lost at " in err
    assert _exps(lead)[0]["task_id"] == tid


def test_a_lost_lease_is_reported_when_the_record_is_refused(tmp_path: Path, lead: Ledger, db_url: str,
                                                             project: str) -> None:
    """Review: the lease was lost and, meanwhile, another agent recorded the same run: the refusal's --json dropped
    lease_lost."""
    [tid] = lead.create_tasks([{"title": "long eval"}])
    Ledger.open(project=project, agent="w1", database_url=db_url).claim_task(tid)
    p = _start(tmp_path, db_url, project, "--config", '{"a": 1}', "--seed", "0")
    _take_over(lead, tid, db_url, project)
    Ledger.open(project=project, agent="w2", database_url=db_url).record_experiment({"a": 1}, {"score": 1}, seed=0)
    res, err = _finish(tmp_path, p)
    assert p.returncode == 2 and res["ok"] is False and res["lease_lost"] is True, err


def test_the_keeper_does_not_renew_a_later_claim_of_the_task(tmp_path: Path, lead: Ledger, db_url: str,
                                                             project: str) -> None:
    """Review: the lease ran out and the same worker claimed the task again while the run went on; the run's keeper
    renewed the new claim's lease as its own. It renews only the claim the run started under."""
    lead.update_settings({"lease_seconds": 3})  # renewals about every second
    [tid] = lead.create_tasks([{"title": "long eval"}])
    Ledger.open(project=project, agent="w1", database_url=db_url).claim_task(tid)
    p = _start(tmp_path, db_url, project, "--config", '{"a": 1}')
    _take_over(lead, tid, db_url, project, agent="w1")  # claim 2, by the same worker
    claimed = lead.sql_internal("SELECT max(id) AS id FROM benchbook.task_events WHERE task_id=%s"
                                " AND event='claimed'", (tid,))[0]["id"]
    time.sleep(2.5)
    res, err = _finish(tmp_path, p)
    assert res["ok"] and res["lease_lost"] is True, err
    assert lead.sql_internal("SELECT id FROM benchbook.task_events WHERE task_id=%s AND event='heartbeat'"
                             " AND id > %s", (tid, claimed)) == []


class _FakeLedger:
    """lease_left answers from a list (an exception is raised), heartbeat counts its calls."""

    def __init__(self, lefts: list[Any], default: int = 900, refuse: bool = False):
        self.lefts, self.default, self.beats = lefts, default, []  # type: list[dict[str, Any]]
        self.refuse = refuse

    def lease_left(self, task: Any, attempt: int | None = None) -> float | None:
        left = self.lefts.pop(0) if len(self.lefts) > 1 else self.lefts[0]
        if isinstance(left, Exception):
            raise left
        return left  # type: ignore[no-any-return]

    def lease_default(self) -> int:
        return self.default

    def heartbeat(self, task: Any, **kw: Any) -> None:
        self.beats.append(kw)
        if self.refuse:
            raise RuntimeError("refused")


def _keep(lg: _FakeLedger, seconds: float) -> None:
    from uuid import uuid4

    from benchbook.cli.exp_run import _LeaseKeeper

    with _LeaseKeeper(lg, uuid4(), 1):  # type: ignore[arg-type]
        time.sleep(seconds)


def test_the_keeper_renews_a_one_second_lease_in_time() -> None:
    """Review: the keeper waited at least 1 s, so a 1 s lease ran out before its first renewal."""
    lg = _FakeLedger([1.0], default=1)
    _keep(lg, 0.8)
    assert lg.beats and lg.beats[0] == {"attempt": 1, "extend": True, "lock_wait": 5.0}


def test_the_keeper_retries_within_the_lease_after_a_database_error() -> None:
    """Review: one failed reading of a 4 s lease made the keeper wait 10 s. It retries within the time the lease had
    left at the last reading."""
    lg = _FakeLedger([4.0, 4.0, RuntimeError("connection reset"), 4.0])
    _keep(lg, 3.5)
    assert len(lg.beats) >= 2


def test_a_renewal_never_moves_the_expiry_earlier(lead: Ledger, db_url: str, project: str) -> None:
    """Review: the keeper read lease_seconds 20, the setting became 2, and its heartbeat cut a lease with 5 s left to
    2 s. heartbeat(extend=True) keeps the later expiry, in the same statement that renews it."""
    [tid] = lead.create_tasks([{"title": "t"}])
    w1 = Ledger.open(project=project, agent="w1", database_url=db_url)
    w1.claim_task(tid, lease_seconds=20)
    lead.update_settings({"lease_seconds": 2})
    before = lead.get_task(tid).lease_expires_at
    assert w1.heartbeat(tid, extend=True) == before == lead.get_task(tid).lease_expires_at
    assert w1.heartbeat(tid, attempt=1, extend=True) == before
    with pytest.raises(LeaseLost, match="claim 2 of .* you hold it now by claim 1"):
        w1.heartbeat(tid, attempt=2)
    assert w1.lease_left(tid, attempt=2) is None and (w1.lease_left(tid, attempt=1) or 0) > 0



def test_the_keeper_retries_a_failed_first_reading_in_time() -> None:
    """Review: the first reading of a 1 s lease failed and the keeper waited 1 s before trying again: the lease ran out.
    With no reading yet it retries after 0.2 s, backing off."""
    lg = _FakeLedger([RuntimeError("connection reset"), 1.0], default=1)
    _keep(lg, 0.8)
    assert lg.beats



def test_a_renewal_refused_every_time_backs_off() -> None:
    """Review: a heartbeat that always failed after a good reading (a guard_task refusal, say) was retried every 0.1 s
    for the whole run. Failed renewals count in the backoff like failed readings."""
    lg = _FakeLedger([3.0], refuse=True)  # a renewal after 1 s, then 0.2 s, 0.4 s, 0.8 s (it was 0.1 s each)
    _keep(lg, 2.0)
    assert 1 <= len(lg.beats) <= 5, len(lg.beats)


def test_an_unreadable_lease_at_the_end_is_reported_as_unknown(capsys: pytest.CaptureFixture[str]) -> None:
    """Review: another worker took the task over and the one reading at the end failed: the experiment was recorded
    with neither lease_lost nor a note. The end reads three times, then says it could not tell."""
    from uuid import uuid4

    from benchbook.cli.exp_run import _LeaseKeeper

    lg = _FakeLedger([900.0, RuntimeError("gone")])
    with _LeaseKeeper(lg, uuid4(), 1) as keeper:  # type: ignore[arg-type]
        time.sleep(0.1)
    assert keeper.unknown and not keeper.lost
    assert "could not read the lease on t:" in capsys.readouterr().err


def test_a_renewal_waiting_on_the_task_locks_does_not_hold_up_the_record(tmp_path: Path, lead: Ledger, db_url: str,
                                                                         project: str) -> None:
    """Review: the command had printed its score, but the keeper's heartbeat waited on the task locks another writer
    held, and joining it kept the finished run from being recorded until the lock was released (a SIGTERM then lost
    it). A renewal waits at most 5 s for the locks, and the end of the run at most 1 s for a renewal."""
    import psycopg

    lead.update_settings({"lease_seconds": 3})  # a renewal about every second
    [tid] = lead.create_tasks([{"title": "long eval"}])
    Ledger.open(project=project, agent="w1", database_url=db_url).claim_task(tid)
    p = _start(tmp_path, db_url, project, "--config", '{"a": 1}')
    with psycopg.connect(db_url, autocommit=True) as hold:
        hold.execute("SELECT pg_advisory_lock(hashtext(%s))", ("intent:" + project,))
        try:
            time.sleep(1.5)  # the keeper is now waiting for the lock
            t0 = time.monotonic()
            res, err = _finish(tmp_path, p)
            took = time.monotonic() - t0
        finally:
            hold.execute("SELECT pg_advisory_unlock(hashtext(%s))", ("intent:" + project,))
            if p.poll() is None:
                p.kill()
    assert res["ok"] and took < 8, (took, err)
    assert _exps(lead)[0]["task_id"] == tid


# notify mode ---------------------------------------------------------------------------------------
def _cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(list(argv))
    out = capsys.readouterr()
    code = exit_info.value.code
    return (code if isinstance(code, int) else 0), out.out, out.err


def test_notify_mode_runs_a_repeat_and_names_the_earlier_run(db_url: str, notify_project: str, tmp_path: Path,  # noqa: F811
                                                             monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    # In process: the temporary notify pack exists only here.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BENCHBOOK_DATABASE_URL", db_url)
    for key in ("json", "project", "agent"):
        monkeypatch.setitem(cli.STATE, key, False if key == "json" else None)
    argv = _script(tmp_path, "check.py", "open('ran', 'a').write('x')\nprint('score: 2')\n")
    cmd = ("--project", notify_project, "exp", "run", "--config", '{"part": "p1", "x": 1}', "--seed", "0",
           "--code-ref", "a1b2c3d")
    code, out, err = _cli(capsys, "--agent", "implementer", *cmd, "--json", "--", *argv)
    first = json.loads(out.splitlines()[-1])
    assert code == 0 and first["duplicate_of"] is None
    code, out, err = _cli(capsys, "--agent", "verifier", *cmd, "--json", "--", *argv)
    again = json.loads(out.splitlines()[-1])
    assert code == 0 and (tmp_path / "ran").read_text() == "xx"  # it ran again
    assert again["id"] != first["id"] and again["duplicate_of"] == first["id"] and first["id"] in again["notice"]
    assert citations._receipt(out.strip(), "e", False) == again["id"]
    monkeypatch.setitem(cli.STATE, "json", False)
    code, out, err = _cli(capsys, "--agent", "verifier", *cmd, "--", *argv)
    assert code == 0 and (tmp_path / "ran").read_text() == "xxx"
    assert f"same config, code_ref and seed as {first['id']}" in err and "dedup_mode notify" in err
    assert out.splitlines()[-1].endswith(f", repeat of {first['id']}")


# the capture hook ----------------------------------------------------------------------------------
def test_hook_reads_an_exp_run_bash_call_as_a_write() -> None:
    block = {"type": "tool_use", "id": "b", "name": "Bash",
             "input": {"command": "benchbook --agent worker-3 exp run --config '{\"a\": 1}' --seed 0 -- python e.py"}}
    assert citations._write_tool(block) == ("e", "worker-3", False, True)
    text = "some output\nbenchbook: recorded e:1a2b3c4d improved score=1  ★ new best (ok, 0.1s)\nnote: x"
    assert citations._receipt(text, "e", False) == "e:1a2b3c4d"
    assert citations._receipt("benchbook: recorded e:1a2b3c4d no_change (ok, 0.1s)", "e", False) == "e:1a2b3c4d"
    assert citations._receipt("benchbook: not run: duplicate of e:1a2b3c4d by w (seed 0): ok", "e", False) is None
    assert citations._receipt("x\nbenchbook: not recorded: duplicate of e:1a2b3c4d", "e", False) is None
    assert citations._receipt('{"a": 1}\n{"ok": true, "ran": true, "id": "e:1a2b3c4d"}', "e", False) == "e:1a2b3c4d"
    assert citations._receipt("benchbook: recorded e:1a2b3c4d improved (ok, 0.1s)", "e", True) is None  # MCP: JSON only
