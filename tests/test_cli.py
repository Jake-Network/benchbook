"""CLI: --json output and exit codes (0 ok, 1 user error, 2 duplicate, 3 no task)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest


@pytest.fixture
def cli(tmp_path: Path, db_url: str):  # type: ignore[no-untyped-def]
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url}
    env.pop("BENCHBOOK_PROJECT", None)

    def run(*args: str, input: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "benchbook.cli", *args], capture_output=True, text=True,
                              cwd=tmp_path, env=env, input=input, timeout=60)
    return run


def test_cli_flow(cli, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    pid = f"cli-{uuid.uuid4().hex[:6]}"
    r = cli("init", "--project", pid, "--goal", "Pack circles", "--metric", "sum_radii", "--direction", "max",
            "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["project"] == pid
    assert (tmp_path / ".benchbook" / "config.toml").read_text().startswith(f'project = "{pid}"')
    (tmp_path / "cfg.json").write_text('{"init": "hex"}')
    r = cli("exp", "record", "--config", "@cfg.json", "--metrics", '{"sum_radii": 2.5}', "--seed", "0")
    assert r.returncode == 1 and "BENCHBOOK_AGENT" in r.stderr  # writes need a name; no silent 'human' (I1)
    r = cli("--agent", "w0", "exp", "record", "--config", "@cfg.json", "--metrics", '{"sum_radii": 2.5}', "--seed", "0",
            "--json")
    assert r.returncode == 0, r.stderr
    rec = json.loads(r.stdout)
    assert rec["outcome"] == "improved" and rec["is_new_best"]
    r = cli("--agent", "w0", "exp", "record", "--config", "@cfg.json", "--metrics", '{"sum_radii": 2.5}', "--seed", "0",
            "--json")
    assert r.returncode == 2 and json.loads(r.stdout)["duplicate_of"] == rec["id"]
    r = cli("--agent", "w0", "exp", "tried", "--config", "-", "--json", input='{"init": "hex"}')
    assert json.loads(r.stdout)["tried"] is True
    assert cli("--agent", "w0", "task", "next", "--json").returncode == 3
    r = cli("--agent", "human", "task", "add", "Try random", "--tags", "init", "--json")
    tid = json.loads(r.stdout)["ids"][0]
    r = cli("--agent", "w1", "task", "next", "--json")
    assert r.returncode == 0 and json.loads(r.stdout)["task"]["lease_owner"] == "w1"
    assert cli("--agent", "human", "task", "done", tid, "-m", "nope").returncode == 1  # human does not hold the lease
    assert cli("--agent", "w1", "task", "done", tid, "-m", "done").returncode == 0
    r = cli("--agent", "w0", "claim", "add", "hypothesis", "hex is good", "--supports", rec["id"], "--json")
    cid = json.loads(r.stdout)["id"]
    r = cli("--agent", "w1", "decide", cid, "supported", "--oracle", "metric", "--rationale", "x")
    assert r.returncode == 1 and "only orchestrator or human" in r.stderr and "--as" not in r.stderr  # not given
    r = cli("decide", cid, "supported", "--oracle", "metric", "--rationale", "x", "--as", "orchestrator")
    assert r.returncode == 1  # --as names an agent; a new name is a worker, whatever it is called
    assert "agent 'orchestrator' has role worker" in r.stderr and "--as human" in r.stderr
    r = cli("decide", cid, "supported", "--oracle", "metric", "--rationale", "measured", "--as", "human", "--json")
    assert r.returncode == 0 and json.loads(r.stdout)["status"] == "supported"
    r = cli("sql", "SELECT status FROM v_claim_status", "--json")
    assert json.loads(r.stdout)["rows"] == [{"status": "supported"}]
    r = cli("--agent", "w0", "exp", "record", "--config", '{"a":1}', "--metrics", '{"sum_radii":[1]}', "--json")
    assert r.returncode == 1 and "metrics.sum_radii" in json.loads(r.stdout)["problems"][0]
    r = cli("--agent", "human", "brief")
    assert r.returncode == 0 and r.stdout.startswith(f"# benchbook brief · {pid}")
    r = cli("--agent", "human", "brief", "--budget", "0", "--json")
    assert r.returncode == 1 and "budget" in json.loads(r.stdout)["problems"][0]
    lines = cli("export").stdout.strip().splitlines()
    assert json.loads(lines[0])["type"] == "project" and len(lines) > 5
    assert cli("exp", "record", "--bogus").returncode == 1
    assert cli("get", "e:zzzz").returncode == 1
    r = cli("--agent", "human", "task", "add", "Assigned", "--json")
    t2 = json.loads(r.stdout)["ids"][0]
    r = cli("--agent", "w2", "task", "claim", t2, "--json")
    assert r.returncode == 0 and json.loads(r.stdout)["task"]["lease_owner"] == "w2"
    assert cli("--agent", "w3", "task", "claim", t2).returncode == 3


def test_brief_reads_without_a_name(tmp_path: Path, db_url: str) -> None:
    """brief, like status and get, reads as 'human' when neither --agent nor a name in the environment is given."""
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url}
    for k in ("BENCHBOOK_PROJECT", "BENCHBOOK_AGENT", "ASSAY_AGENT", "BENCHBOOK_TOKEN", "ASSAY_TOKEN"):
        env.pop(k, None)
    pid = f"cli-{uuid.uuid4().hex[:6]}"

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "benchbook.cli", *args], capture_output=True, text=True,
                              cwd=tmp_path, env=env, timeout=60)
    assert run("init", "--project", pid, "--metric", "loss", "--direction", "min").returncode == 0
    r = run("brief")
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith(f"# benchbook brief · {pid}")


def test_code_init_points_to_the_code_commands(cli, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    """A code project's init ends with its own next steps, not the experiment mode's exp record."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    r = cli("init", "--project", f"cli-{uuid.uuid4().hex[:6]}", "--pack", "code", "--yes")
    assert r.returncode == 0, r.stderr
    last = r.stdout.rstrip("\n").splitlines()[-1]
    assert last == "next: benchbook doctor   |   benchbook status   |   benchbook brief --here"
    assert "exp record" not in r.stdout


def test_init_says_it_creates_the_embedded_postgres_only_the_first_time(
        cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """A first init in a clean container was silent for 4 to 16 s while initdb ran."""
    from benchbook.cli.main import first_run_notice

    for name in ("BENCHBOOK_DATABASE_URL", "ASSAY_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    pg = tmp_path / "pg"
    monkeypatch.setenv("BENCHBOOK_DATA_DIR", str(pg))
    assert first_run_notice() == (f"benchbook: creating a local Postgres for the ledger in {pg} (first run only, a "
                                  "few seconds)")
    (pg / "base").mkdir(parents=True)
    (pg / "global").mkdir()
    (pg / "PG_VERSION").write_text("16\n")
    (pg / "global" / "pg_control").write_bytes(b"")
    assert first_run_notice() is None  # a cluster is there
    (pg / "PG_VERSION").unlink()
    monkeypatch.setenv("BENCHBOOK_DATABASE_URL", "postgresql://elsewhere/db")
    assert first_run_notice() is None  # a server of its own
    r = cli("init", "--project", f"cli-{uuid.uuid4().hex[:6]}", "--metric", "loss", "--direction", "min")
    assert r.returncode == 0 and "local Postgres" not in r.stdout + r.stderr


def test_init_with_another_pack_refuses_an_existing_project(cli, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    """A project made as core (the assay days) cannot become a code project: init --pack code said "using existing
    project ... (pack core)" and exited 0, leaving the code pack's rules out of reach without a word."""
    pid = f"cli-{uuid.uuid4().hex[:6]}"
    assert cli("init", "--project", pid, "--metric", "loss", "--direction", "min").returncode == 0
    cfg = tmp_path / ".benchbook" / "config.toml"
    before = cfg.read_text()
    r = cli("init", "--project", pid, "--pack", "code", "--yes")
    assert r.returncode != 0
    assert f"project {pid} already exists with pack core; a project's pack cannot change" in r.stderr
    assert "--project <new name>" in r.stderr
    assert cfg.read_text() == before
    # without --pack an existing project is used as it is, whatever the default pack would be
    again = cli("init", "--project", pid)
    assert again.returncode == 0, again.stderr
    assert f"using existing project {pid} (pack core)" in again.stdout
    assert cli("init", "--project", pid, "--pack", "core").returncode == 0


def test_module_entry_shares_global_options(tmp_path: Path) -> None:
    """`python -m benchbook.cli --json ar ...` must see --json/--project (one STATE, not two)."""
    for mod in ("benchbook", "benchbook.cli"):
        r = subprocess.run([sys.executable, "-m", mod, "--json", "ar", "status"], cwd=tmp_path,
                           capture_output=True, text=True)
        assert r.stdout.startswith("{"), (mod, r.stdout, r.stderr)


# ------------------------------------------------------------------------------------- get within 400 tokens (T12)

def test_get_text_is_bounded_and_json_is_whole(db_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from benchbook import Ledger
    from benchbook.core import lookup
    from benchbook.core.tokens import estimate_tokens
    from tests.conftest import make_project

    pid = make_project(db_url)
    lg = Ledger.open(project=pid, agent="w", database_url=db_url)
    c = lg.propose_claim("observation", "a claim with many links " + "x" * 200).id
    for i in range(50):
        e = lg.record_experiment({"i": i}, {"score": float(i)}).id
        lg.link(e, "supports", c)
    got = lg.get(c)
    text = lookup.render(got)
    assert estimate_tokens(text) <= lookup.LIMIT_TOKENS
    assert "links in (50):" in text and "more (--json)" in text and "checked: none" in text
    assert len(got["links_in"]) == 50  # the record itself is whole
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    lookup.log_lookup(pid, got["id"])
    [line] = (tmp_path / "state" / "benchbook" / "lookups.jsonl").read_text().splitlines()
    assert json.loads(line)["id"] == got["id"]


def test_task_add_warns_when_the_last_create_tasks_shared_keys_it_lacks(cli, db_url: str) -> None:  # type: ignore[no-untyped-def]
    from benchbook import Ledger

    pid = f"cli-{uuid.uuid4().hex[:6]}"
    assert cli("init", "--project", pid, "--metric", "score", "--direction", "max").returncode == 0
    Ledger.open(project=pid, agent="lead", database_url=db_url).create_tasks([{"title": "a"}],
                                                                             shared={"run_command": "x"})
    r = cli("--agent", "lead", "task", "add", "b")
    assert r.returncode == 0 and r.stderr.startswith("warning: the previous create_tasks call shared run_command;")
    r = cli("--agent", "lead", "task", "add", "c", "--spec", '{"run_command": "y"}', "--json")
    assert r.returncode == 0 and r.stderr == "" and "warning" not in json.loads(r.stdout)
