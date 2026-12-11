"""benchbook settings / settings set and init --partition-key: the settings a swarm's lead needs (lease_seconds,
partition_key) were reachable only from the Python SDK, so a SciFact lead could neither lengthen the 900 s lease nor
keep 13 holdout runs from being compared with the best dev result."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from benchbook import Ledger
from benchbook.core.ledger import KNOWN_SETTINGS


@pytest.fixture
def cli(tmp_path: Path, db_url: str):  # type: ignore[no-untyped-def]
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url}
    env.pop("BENCHBOOK_PROJECT", None)
    env.pop("BENCHBOOK_AGENT", None)

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "benchbook.cli", *args], capture_output=True, text=True,
                              cwd=tmp_path, env=env, timeout=60)
    return run


def _init(cli, *extra: str) -> str:  # type: ignore[no-untyped-def]
    pid = f"st-{uuid.uuid4().hex[:6]}"
    r = cli("init", "--project", pid, "--metric", "score", "--direction", "max", *extra)
    assert r.returncode == 0, r.stderr
    return pid


def test_settings_set_and_show(cli, db_url: str) -> None:  # type: ignore[no-untyped-def]
    pid = _init(cli)
    r = cli("settings", "set", "lease_seconds", "1800", "--as", "lead")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "lease_seconds = 1800" and r.stderr == ""
    assert json.loads(cli("settings", "--json").stdout) == {"lease_seconds": 1800}
    assert cli("settings", "set", "partition_key", "split", "--as", "lead").stdout.strip() == 'partition_key = "split"'
    assert cli("settings", "set", "lease_seconds", "null", "--as", "lead").stdout.strip() == "lease_seconds removed"
    assert json.loads(cli("settings", "--json").stdout) == {"partition_key": "split"}
    lead = Ledger.open(project=pid, agent="lead", database_url=db_url)
    assert lead.lease_default() == 900
    events = lead.sql_internal("SELECT agent_id, patch FROM benchbook.settings_events WHERE project_id=%s ORDER BY id",
                               (pid,))
    assert [(e["agent_id"], e["patch"]) for e in events] == [
        ("lead", {"lease_seconds": 1800}), ("lead", {"partition_key": "split"}), ("lead", {"lease_seconds": None})]


def test_a_worker_cannot_change_settings(cli) -> None:  # type: ignore[no-untyped-def]
    _init(cli)
    r = cli("--agent", "w1", "settings", "set", "lease_seconds", "60")
    assert r.returncode == 1 and "only orchestrator or human" in r.stderr
    r = cli("settings", "set", "lease_seconds", "60", "--as", "w1")
    assert r.returncode == 1 and "--as is an agent name, not a role" in r.stderr
    assert json.loads(cli("settings", "--json").stdout) == {}


def test_an_unknown_key_is_saved_with_a_warning(cli) -> None:  # type: ignore[no-untyped-def]
    _init(cli)
    r = cli("settings", "set", "lease_second", "3600", "--as", "lead")
    assert r.returncode == 0
    assert r.stderr.startswith("note: lease_second: not a setting benchbook reads (a typo?); saved anyway. Known: ")
    assert "lease_seconds" in r.stderr
    r = cli("--json", "settings", "set", "lease_second", "null", "--as", "lead")
    assert r.stderr == "" and json.loads(r.stdout)["notes"][0].startswith("lease_second: not a setting")


def test_changing_partition_key_says_recorded_outcomes_stay(cli, db_url: str) -> None:  # type: ignore[no-untyped-def]
    pid = _init(cli)
    Ledger.open(project=pid, agent="w1", database_url=db_url).record_experiment({"split": "dev"}, {"score": 1.0})
    r = cli("settings", "set", "partition_key", "split", "--as", "lead")
    assert r.returncode == 0
    assert ("note: partition_key (none) -> split: the best value, the leaderboard, duplicate checks and rerun "
            "baselines split by it from now on, but the outcomes (improved, no_change, worse) of the 1 experiments "
            "already recorded stay as they were computed") in r.stderr
    assert cli("settings", "set", "partition_key", "split", "--as", "lead").stderr == ""  # no change, no note


def test_init_partition_key(cli, db_url: str) -> None:  # type: ignore[no-untyped-def]
    pid = _init(cli, "--partition-key", "split")
    assert json.loads(cli("settings", "--json").stdout) == {"partition_key": "split"}
    r = cli("init", "--project", pid, "--metric", "score", "--direction", "max", "--partition-key", "fold")
    assert r.returncode == 0
    assert (f"note: project {pid} exists with partition_key split; init does not change settings: benchbook settings "
            "set partition_key fold --as lead") in r.stderr
    assert json.loads(cli("settings", "--json").stdout) == {"partition_key": "split"}
    assert cli("init", "--project", pid, "--metric", "score", "--direction", "max",
               "--partition-key", "split").stderr == ""
    # holdout runs are compared within their own partition, not with the best dev run
    w1 = Ledger.open(project=pid, agent="w1", database_url=db_url)
    assert w1.record_experiment({"m": "a", "split": "dev"}, {"score": 0.9}).outcome == "improved"
    assert w1.record_experiment({"m": "a", "split": "holdout"}, {"score": 0.7}).outcome == "improved"
    assert w1.record_experiment({"m": "b", "split": "holdout"}, {"score": 0.6}).outcome == "worse"
    other = _init(cli)
    w2 = Ledger.open(project=other, agent="w2", database_url=db_url)
    w2.record_experiment({"m": "a", "split": "dev"}, {"score": 0.9})
    assert w2.record_experiment({"m": "a", "split": "holdout"}, {"score": 0.7}).outcome == "worse"  # the swarm's case


def test_every_known_setting_is_documented() -> None:
    schema = (Path(__file__).resolve().parent.parent / "docs" / "schema.md").read_text(encoding="utf-8")
    row = next(line for line in schema.splitlines() if line.startswith("| `projects` |"))
    assert [k for k in KNOWN_SETTINGS if f"`{k}`" not in row] == []



# review findings ------------------------------------------------------------------------------------
@pytest.mark.parametrize(("key", "value"), [("partition_key", ["split"]), ("lease_seconds", 0), ("lease_seconds", "60"),
                                            ("rerun_min_seeds", 1.5), ("worker_intents", "yes"),
                                            ("epsilon_floor", -1), ("knob_ignore", "lr")])
def test_a_setting_benchbook_cannot_use_is_refused_and_not_stored(db_url: str, key: str, value: object) -> None:
    """Review: partition_key ["split"] was saved and every scored exp record then failed (TypeError); lease_seconds 0
    was saved and read as 900. A known key's value is checked before anything is stored, audit row included."""
    from benchbook.errors import ValidationFailed

    from .conftest import make_project

    pid = make_project(db_url)
    lead = Ledger.open(project=pid, agent="lead", database_url=db_url)
    with pytest.raises(ValidationFailed, match=f"{key}: must be"):
        lead.update_settings({key: value})
    assert lead.refresh().settings == {}
    assert lead.sql_internal("SELECT id FROM benchbook.settings_events WHERE project_id=%s", (pid,)) == []
    lead.update_settings({key: None})  # removing a key is always allowed


def test_settings_set_refuses_a_bad_value(cli) -> None:  # type: ignore[no-untyped-def]
    _init(cli)
    r = cli("settings", "set", "partition_key", '["split"]', "--as", "lead")
    assert r.returncode == 1 and "partition_key: must be a non-empty string" in r.stderr
    assert json.loads(cli("settings", "--json").stdout) == {}


def test_a_long_lived_handle_checks_records_against_the_schema_as_changed(db_url: str) -> None:
    """Review: an MCP server opened before settings set config_schema kept the schema it was opened with, so records
    without the now required key were stored. Tightened, relaxed and removed: each applies to an open handle."""
    from benchbook.errors import ValidationFailed

    from .conftest import make_project

    pid = make_project(db_url)
    open_before = Ledger.open(project=pid, agent="w1", database_url=db_url)  # as the MCP server holds it
    lead = Ledger.open(project=pid, agent="lead", database_url=db_url)
    lead.update_settings({"config_schema": {"type": "object", "required": ["split"]}})
    with pytest.raises(ValidationFailed, match="split"):
        open_before.record_experiment({"m": "a"}, {"score": 1.0})
    with pytest.raises(ValidationFailed, match="split"):
        open_before.as_agent("w2").record_experiment({"m": "b"}, {"score": 1.0})
    lead.update_settings({"config_schema": {"required": None}})  # a merge patch: drop the requirement
    assert open_before.record_experiment({"m": "a"}, {"score": 1.0}).id is not None
    lead.update_settings({"config_schema": {"required": ["fold"]}})
    with pytest.raises(ValidationFailed, match="fold"):
        open_before.check_tried({"m": "c"})
    lead.update_settings({"config_schema": None})
    assert open_before.record_experiment({"m": "c"}, {"score": 1.0}).id is not None



def test_schema_false_refuses_every_record(db_url: str) -> None:
    """Review: config_schema false, a valid JSON Schema that nothing satisfies, was read as no schema."""
    from benchbook.errors import ValidationFailed

    from .conftest import make_project

    pid = make_project(db_url)
    lead = Ledger.open(project=pid, agent="lead", database_url=db_url)
    lead.update_settings({"config_schema": False})
    with pytest.raises(ValidationFailed, match="config"):
        Ledger.open(project=pid, agent="w1", database_url=db_url).record_experiment({"m": "a"}, {"score": 1.0})


def test_a_record_cannot_commit_after_a_schema_change_it_was_not_checked_against(db_url: str) -> None:
    """Review: a record checked against the old schema committed after a change that requires split had committed.
    The record checks the schema after taking the project lock that settings changes take."""
    import threading
    import time

    import psycopg

    from benchbook.errors import ValidationFailed

    from .conftest import make_project

    pid = make_project(db_url)
    w1 = Ledger.open(project=pid, agent="w1", database_url=db_url)
    got: list[object] = []

    def record() -> None:
        try:
            got.append(w1.record_experiment({"m": "a"}, {"score": 1.0}))
        except ValidationFailed as e:
            got.append(e)

    with psycopg.connect(db_url, autocommit=True) as hold:
        hold.execute("SELECT pg_advisory_lock(hashtext(%s))", (pid,))
        t = threading.Thread(target=record)
        t.start()
        time.sleep(1.0)  # the record has checked its config and waits for the lock
        hold.execute("UPDATE benchbook.projects SET settings = settings || %s::jsonb WHERE id = %s",
                     (json.dumps({"config_schema": {"type": "object", "required": ["split"]}}), pid))
        hold.execute("SELECT pg_advisory_unlock(hashtext(%s))", (pid,))
        t.join(timeout=30)
    assert len(got) == 1 and isinstance(got[0], ValidationFailed), got


def test_history_reads_do_not_apply_the_current_schema(db_url: str) -> None:
    """Review: after the schema was tightened, experiments(config) refused the config of runs already recorded."""
    from .conftest import make_project

    pid = make_project(db_url)
    w1 = Ledger.open(project=pid, agent="w1", database_url=db_url)
    e = w1.record_experiment({"m": "a"}, {"score": 1.0}, seed=0).id
    Ledger.open(project=pid, agent="lead", database_url=db_url).update_settings(
        {"config_schema": {"type": "object", "required": ["split"]}})
    assert [r.id for r in w1.experiments({"m": "a"})] == [e]


@pytest.mark.parametrize("key", ["lease_seconds", "max_lease_seconds"])
def test_a_lease_longer_than_a_year_is_refused(db_url: str, key: str) -> None:
    """Review: lease_seconds 100000000000000 was saved, and every claim using the default then failed (interval
    overflow in PostgreSQL)."""
    from benchbook.errors import ValidationFailed

    from .conftest import make_project

    lead = Ledger.open(project=make_project(db_url), agent="lead", database_url=db_url)
    with pytest.raises(ValidationFailed, match=f"{key}: must be a whole number >= 1 and <= 31536000"):
        lead.update_settings({key: 100000000000000})
    lead.update_settings({key: 31536000})
