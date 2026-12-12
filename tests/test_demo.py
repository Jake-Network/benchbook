"""`benchbook demo` (src/benchbook/demo.py): the scripted cycle in a temporary ledger. Each test runs the real command
in a subprocess, with its own embedded Postgres, so it also checks what is left behind."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import psycopg
import pytest

DEMO = [sys.executable, "-m", "benchbook.cli"]


def demo_env(tmp: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BENCHBOOK_", "PG"))}
    (tmp / "tmp").mkdir(exist_ok=True)
    return {**env, "TMPDIR": str(tmp / "tmp"), **extra}


def leftovers(tmp: Path) -> tuple[list[str], list[str]]:
    """Processes whose command line names the demo's temp directory, and what is left in it."""
    ps = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True, check=True).stdout
    procs = [line for line in ps.splitlines() if str(tmp / "tmp") in line]
    # .lockfile is the embedded server package's one lock for every server of this user, so it stays
    return procs, sorted(p.name for p in (tmp / "tmp").iterdir() if p.name != ".lockfile")


def core(out: dict[str, Any]) -> list[Any]:
    """What must not change between runs: every step without its ids, and the summary's numbers and states."""
    steps = [{k: v for k, v in s.items() if k not in ("id", "A", "B", "claim", "decision", "duplicate_of", "refusal")}
             for s in out["steps"]]
    (s,) = out["results"]["scopes"]
    v = s["best_verified"]
    return [steps, s["label"], s["runs"], s["best_observed"]["value"], s["observed_status"]["state"],
            v["mean"], v["rerun_mean"], v["baseline"], v["epsilon"], s["next_baseline"]["value"]]


def test_three_runs_give_the_same_result_and_leave_nothing(tmp_path: Path) -> None:
    env = demo_env(tmp_path)
    outs = []
    for _ in range(3):
        r = subprocess.run([*DEMO, "--json", "demo"], capture_output=True, text=True, env=env, cwd=tmp_path,
                           timeout=120)
        assert r.returncode == 0, r.stderr
        assert len(r.stdout.strip().splitlines()) == 1  # one JSON object on stdout
        outs.append(json.loads(r.stdout))
    assert core(outs[0]) == core(outs[1]) == core(outs[2])
    out = outs[0]
    assert out["simulation"] is True and out["note"] == "Simulation · scripted workers · no model calls"
    (s,) = out["results"]["scopes"]
    assert s["best_observed"]["value"] == 0.95 and s["best_verified"]["mean"] == pytest.approx(0.79)
    assert s["best_verified"]["rerun_mean"] == pytest.approx(0.785) and s["next_baseline"]["value"] == 0.95
    assert s["runs"]["duplicates_rejected"] == 1
    refused = next(x for x in out["steps"] if x["step"] == "verify" and not x["verified"])
    assert "independent reruns 0.665" in refused["refusal"] and refused["status"] == "inconclusive"
    assert [x["outcome"] for x in out["steps"] if x["step"] == "run"][:3] == ["improved", "improved", "worse"]
    assert leftovers(tmp_path) == ([], [])


def test_text_output_starts_with_the_simulation_line(tmp_path: Path) -> None:
    r = subprocess.run([*DEMO, "demo"], capture_output=True, text=True, env=demo_env(tmp_path), cwd=tmp_path,
                       timeout=120)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert lines[0] == "Simulation · scripted workers · no model calls"
    text = r.stdout
    for needle in ("best observed           0.95", "best verified           0.79", "independent reruns 0.785",
                   "refused, duplicate of e:", "the lead records A inconclusive", "next run compared with  0.95",
                   "Why the two differ", "independent reruns average 0.665, not above 0.7 + 0.01"):
        assert needle in text


def test_two_at_once(tmp_path: Path) -> None:
    env = demo_env(tmp_path)
    procs = [subprocess.Popen([*DEMO, "--json", "demo"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              env=env, cwd=tmp_path) for _ in range(2)]
    for p in procs:
        out, err = p.communicate(timeout=120)
        assert p.returncode == 0, err
        assert json.loads(out)["results"]["scopes"][0]["best_verified"]["mean"] == pytest.approx(0.79)
    assert leftovers(tmp_path) == ([], [])


def test_the_users_project_database_and_libpq_settings_are_not_used(tmp_path: Path, db_url: str,
                                                                    project: str) -> None:
    """Inside a project directory, with BENCHBOOK_* and PG* variables that would break or redirect a connection, the
    demo runs on its own ledger and the user's database gets nothing."""
    with psycopg.connect(db_url) as c:
        before = c.execute("SELECT count(*) FROM benchbook.projects").fetchone()
    (tmp_path / ".benchbook").mkdir()
    (tmp_path / ".benchbook" / "config.toml").write_text('project = "mine"\n')
    env = demo_env(tmp_path, BENCHBOOK_DATABASE_URL=db_url, BENCHBOOK_PROJECT="mine", BENCHBOOK_AGENT="someone",
                   ASSAY_DATABASE_URL="postgresql://nobody@127.0.0.1:1/none", PGHOST="/nonexistent",
                   PGPORT="1", PGUSER="nobody", PGDATABASE="none", PGOPTIONS="-c statement_timeout=1")
    r = subprocess.run([*DEMO, "--json", "demo"], capture_output=True, text=True, env=env, cwd=tmp_path, timeout=120)
    assert r.returncode == 0, r.stderr
    with psycopg.connect(db_url) as c:
        assert c.execute("SELECT count(*) FROM benchbook.projects").fetchone() == before
        assert c.execute("SELECT count(*) FROM benchbook.projects WHERE id='demo'").fetchone() == (0,)
    assert (tmp_path / ".benchbook" / "config.toml").read_text() == 'project = "mine"\n'
    assert leftovers(tmp_path) == ([], [])


def test_project_and_agent_are_refused(tmp_path: Path) -> None:
    for flag in ("--project", "--agent"):
        r = subprocess.run([*DEMO, flag, "x", "demo"], capture_output=True, text=True, env=demo_env(tmp_path),
                           cwd=tmp_path, timeout=60)
        assert r.returncode == 1 and "own temporary project" in r.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="process groups")
def test_ctrl_c_stops_the_server_and_removes_the_ledger(tmp_path: Path) -> None:
    """Ctrl+C reaches the whole foreground process group, the embedded server included; then a new run works."""
    env = demo_env(tmp_path)
    p = subprocess.Popen([*DEMO, "demo"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                         cwd=tmp_path, start_new_session=True)
    assert p.stdout is not None
    deadline = time.monotonic() + 60
    for line in p.stdout:
        if line.startswith("1. ") or time.monotonic() > deadline:
            break
    os.killpg(p.pid, signal.SIGINT)
    _, err = p.communicate(timeout=60)
    assert p.returncode == 130, err
    assert "interrupted" in err
    assert leftovers(tmp_path) == ([], [])
    r = subprocess.run([*DEMO, "--json", "demo"], capture_output=True, text=True, env=env, cwd=tmp_path, timeout=120)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP], ids=["SIGTERM", "SIGHUP"])
@pytest.mark.parametrize("serve", [False, True], ids=["run", "serve"])
def test_sigterm_and_sighup_also_clean_up(tmp_path: Path, sig: int, serve: bool) -> None:
    """Sent to the demo's process alone (a closed terminal, a process manager): the server it started still stops."""
    env = demo_env(tmp_path)
    p = subprocess.Popen([*DEMO, "demo", *(["--serve", "--port", "0"] if serve else [])], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, env=env, cwd=tmp_path)
    assert p.stdout is not None
    for line in p.stdout:
        if line.startswith("Viewer: " if serve else "1. "):
            break
    p.send_signal(sig)
    _, err = p.communicate(timeout=60)
    assert p.returncode in ((0, 130) if serve else (130,)), err
    assert leftovers(tmp_path) == ([], [])


def test_serve_shows_the_same_ledger_on_loopback_and_cleans_up(tmp_path: Path) -> None:
    import socket
    import urllib.error
    import urllib.request

    env = demo_env(tmp_path)
    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen()
    port = busy.getsockname()[1]
    r = subprocess.run([*DEMO, "--json", "demo", "--serve"], capture_output=True, text=True, env=env, cwd=tmp_path,
                       timeout=60)
    assert r.returncode == 1 and "--json" in r.stderr
    p = subprocess.Popen([*DEMO, "demo", "--serve", "--port", str(port)], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, env=env, cwd=tmp_path, start_new_session=True)
    try:
        assert p.stdout is not None
        url = None
        for line in p.stdout:
            if line.startswith("Viewer: "):
                url = line.split()[1]
                break
        assert url is not None and url.startswith("http://127.0.0.1:") and f":{port}/" not in url  # port was busy
        page = urllib.request.urlopen(url, timeout=30).read().decode()
        assert "Simulation · scripted workers · no model calls" in page
        assert ">0.95<" in page and ">0.79<" in page and "Why the best observed run is not the verified one" in page
        with pytest.raises(urllib.error.HTTPError) as no_mcp:
            urllib.request.urlopen(url + "mcp", timeout=30)
        assert no_mcp.value.code == 404
    finally:
        busy.close()
        os.killpg(p.pid, signal.SIGINT)
        _, err = p.communicate(timeout=60)
    assert p.returncode == 0, err
    assert leftovers(tmp_path) == ([], [])


def test_serve_stops_on_one_ctrl_c_with_a_live_page_open(tmp_path: Path) -> None:
    """Review of the work order: an open /events stream kept uvicorn waiting after Ctrl+C, silently."""
    import threading
    import urllib.request

    env = demo_env(tmp_path)
    p = subprocess.Popen([*DEMO, "demo", "--serve", "--port", "0"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, env=env, cwd=tmp_path, start_new_session=True)
    assert p.stdout is not None
    url = next(line.split()[1] for line in p.stdout if line.startswith("Viewer: "))
    stream = urllib.request.urlopen(url + "events", timeout=30)
    def read() -> None:
        try:
            stream.read()
        except Exception:  # the stream ends when the server goes
            pass

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    time.sleep(0.5)
    os.killpg(p.pid, signal.SIGINT)
    _, err = p.communicate(timeout=20)
    assert p.returncode == 0, err
    assert leftovers(tmp_path) == ([], [])
