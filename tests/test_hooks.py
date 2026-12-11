"""Hook adapter (§12.3, §18.1): three stored sample inputs."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from benchbook import Ledger
from benchbook.config import write_config
from benchbook.hooks import spooler
from benchbook.hooks import subagent as hooks
from benchbook.hooks.citations import extract_text
from benchbook.hooks.subagent import process

FX = Path(__file__).parent / "fixtures" / "hooks"


@pytest.fixture
def repo(tmp_path: Path, project: str) -> Path:
    write_config(tmp_path, project)
    return tmp_path


def _load(name: str, **subs: str) -> dict:
    raw = (FX / name).read_text()
    for k, v in subs.items():
        raw = raw.replace("{" + k + "}", v)
    return json.loads(raw)


def _notes(lg: Ledger) -> list[dict]:
    return lg.sql_internal("SELECT * FROM benchbook.claims WHERE project_id=%s AND 'auto-captured' = ANY(tags)",
                           (lg.project_id,))


def test_output_with_existing_ids_is_ignored(repo: Path, worker: Ledger) -> None:
    e = worker.record_experiment({"a": 1}, {"score": 1})
    c = worker.propose_claim("note", "something")
    ref = f"e:{str(e.id)[:8]}"
    data = _load("with_ids.json", EXP=ref, CLAIM=f"c:{str(c.id)[:8]}")
    data["cwd"] = str(repo)
    data["agent_transcript_path"] = str(_transcript(repo / "t.jsonl", datetime.now(UTC) - timedelta(seconds=6),
                                                    agent=worker.agent, result={"id": ref}))
    assert process("subagent-stop", data) == "cited"
    assert _notes(worker) == []


def test_output_without_ids_is_captured(repo: Path, worker: Ledger) -> None:
    data = _load("no_ids.json")
    data["cwd"] = str(repo)
    r = process("subagent-stop", data)
    assert r.startswith("captured:c:")
    [note] = _notes(worker)
    assert note["kind"] == "note" and note["author"] == "hook"
    assert note["statement"].startswith("[auto-captured] I tried lattice perturbation")
    assert note["payload"]["source"]["session_id"] == "s2"
    assert note["payload"]["source"]["event"] == "SubagentStop"
    roles = worker.sql_internal("SELECT role FROM benchbook.agents WHERE project_id=%s AND id='hook'",
                                (worker.project_id,))
    assert roles == [{"role": "harness"}]
    # the same output arriving through a second hook event is not captured twice
    process("post-tool-use", data)
    assert len(_notes(worker)) == 1


def test_output_with_only_unknown_ids_is_captured(repo: Path, worker: Ledger) -> None:
    data = _load("missing_ids.json")
    data["cwd"] = str(repo)
    assert extract_text(data).startswith("Finished; see e:00000000")
    assert process("post-tool-use", data).startswith("captured:")
    assert len(_notes(worker)) == 1


def test_handback_message_is_read() -> None:
    assert extract_text({"tool_name": "SubagentHandback", "tool_input": {"message": "report"}}) == "report"


def test_distinct_hook_reports_with_same_excerpt(repo: Path, worker: Ledger) -> None:
    prefix = "x" * 350
    first = {"cwd": str(repo), "last_assistant_message": prefix + " First conclusion."}
    second = {"cwd": str(repo), "last_assistant_message": prefix + " Second conclusion."}
    captured = process("subagent-stop", first)
    assert process("subagent-stop", second) != captured
    assert process("post-tool-use", first) == captured
    notes = _notes(worker)
    assert len(notes) == 2
    assert {note["statement"] for note in notes} == {"[auto-captured] " + prefix[:300]}
    assert {note["payload"]["text"] for note in notes} == {
        first["last_assistant_message"], second["last_assistant_message"],
    }


def test_spool_retries_with_original_project(repo: Path, worker: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    monkeypatch.setattr(spooler, "RETRY_DELAYS", (0,))
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    spooler._write_spool(spool, {"event": "subagent-stop", "project": worker.project_id,
                             "data": {"cwd": str(repo), "last_assistant_message": "Recovered finding."}})
    write_config(repo, "unrelated-project")
    calls = 0

    def flaky_process(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("temporary database failure")
        return process(*args, **kwargs)

    monkeypatch.setattr(hooks, "process", flaky_process)
    spooler.replay(spool)
    assert calls == 2 and list(spool.glob("*.json")) == []
    [note] = _notes(worker)
    assert note["payload"]["text"] == "Recovered finding."


def test_legacy_spool_entry_can_be_replayed(repo: Path, worker: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    path = repo / "legacy-report.json"
    path.write_text(json.dumps({"event": "subagent-stop", "cwd": str(repo),
                               "input": json.dumps({"last_assistant_message": "Pre-upgrade finding."})}))
    assert spooler.process_file(path).startswith("ok:captured:")
    assert not path.exists()
    [note] = _notes(worker)
    assert note["payload"]["text"] == "Pre-upgrade finding."


def test_hook_cli_is_fast_and_always_exits_zero(repo: Path, worker: Ledger) -> None:
    data = _load("no_ids.json")
    data["cwd"] = str(repo)
    data["last_assistant_message"] = "A different finding, captured through the CLI entry point."
    env = {**os.environ, "XDG_STATE_HOME": str(repo / "state")}
    t = time.monotonic()
    p = subprocess.run([sys.executable, "-m", "benchbook.cli", "hook", "subagent-stop"], input=json.dumps(data),
                       text=True, capture_output=True, cwd=repo, timeout=30, env=env)
    elapsed = time.monotonic() - t
    assert p.returncode == 0, p.stderr
    assert elapsed < 1, f"hook took {elapsed:.2f}s"
    for _ in range(100):
        if len(_notes(worker)) == 1:
            break
        time.sleep(0.1)
    assert len(_notes(worker)) == 1
    # garbage input: still exit 0
    p2 = subprocess.run([sys.executable, "-m", "benchbook.cli", "hook", "subagent-stop"], input="not json",
                        text=True, capture_output=True, cwd=repo, timeout=30, env=env)
    assert p2.returncode == 0


def _transcript(path: Path, start: datetime, agent: str | None = None, result: dict | None = None,
                tool: str = "mcp__plugin_benchbook_benchbook__benchbook_record_experiment") -> Path:
    rows = [{"timestamp": start.isoformat(), "message": {"role": "user", "content": "take a task"}}]
    if agent:
        rows.append({"timestamp": (start + timedelta(seconds=5)).isoformat(), "message": {"content": [
            {"type": "tool_use", "id": "x", "name": tool,
             "input": {"agent": agent, "config": {}}}]}})
    if result:
        rows.append({"timestamp": (start + timedelta(seconds=6)).isoformat(), "message": {"content": [
            {"type": "tool_result", "tool_use_id": "x",
             "content": [{"type": "text", "text": json.dumps(result)}]}]}})
    path.write_text("\n".join(json.dumps(r) for r in rows))
    return path


def _stop(repo: Path, text: str, **kw: object) -> dict:
    return {"cwd": str(repo), "hook_event_name": "SubagentStop", "session_id": "s", "agent_id": "a",
            "agent_type": "benchbook:benchbook-worker", "last_assistant_message": text, **kw}


LONG_REPORT = "Tried hex and grid inits over seeds 0-3; hex won at 2.63. " * 12 + "Records: e:91c0a2f1, c:1a2b3c4d."
REPORT_LIMIT_ROWS = [
    ("long-report-citing-records", {}, None, True),
    ("plugin-prefix-and-old-name", {"agent_type": "assay:assay-worker"}, None, True),
    ("short-report", {"last_assistant_message": "hex won: e:91c0a2f1"}, None, False),
    ("no-record-id", {"last_assistant_message": LONG_REPORT.replace("e:91c0a2f1, c:1a2b3c4d", "none")}, None, False),
    ("task-id-only", {"last_assistant_message": LONG_REPORT.replace("e:91c0a2f1, c:1a2b3c4d", "t:91c0a2f1")}, None,
     False),
    ("second-stop", {"stop_hook_active": True}, None, False),
    ("implementer", {"agent_type": "implementer"}, None, False),
    ("codex", {}, "codex", False),
    ("not-a-stop", {"hook_event_name": "PostToolUse"}, None, False),
    # review: ids this run did not write (another worker's, a made-up one) may leave the report the only copy
    ("cites-only-others-records",
     {"last_assistant_message": LONG_REPORT.replace("e:91c0a2f1, c:1a2b3c4d", "e:0badc0de")}, None, False),
    ("no-transcript", {"agent_transcript_path": "/nonexistent/t.jsonl"}, None, False),
    # review: the ids do not count, or a worker that recorded many runs could only comply by dropping some
    ("many-ids-short-prose", {"last_assistant_message": "hex best. " + ", ".join(["e:91c0a2f1"] * 70)}, None, False),
]


@pytest.mark.parametrize(("change", "harness", "blocked"), [r[1:] for r in REPORT_LIMIT_ROWS],
                         ids=[r[0] for r in REPORT_LIMIT_ROWS])
def test_long_worker_report_is_sent_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: dict,
                                         harness: str | None, blocked: bool) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    # this run wrote e:91c0a2f1 (its write receipt is in its own transcript)
    run = _transcript(tmp_path / "t.jsonl", datetime.now(UTC) - timedelta(seconds=6), agent="worker-1",
                      result={"id": "e:91c0a2f1"})
    data = {**_stop(tmp_path, LONG_REPORT, agent_transcript_path=str(run)), **change}
    out = hooks._report_too_long(data, harness)
    assert (out is not None) == blocked
    if blocked:
        assert out is not None
        answer = json.loads(out)
        assert answer["decision"] == "block"
        prose = len(re.sub(r"\b[ectsdl]:[0-9a-f]{8}\b", "", data["last_assistant_message"]))
        assert f"has {prose} characters besides its record ids" in answer["reason"]
        assert "at most 600" in answer["reason"]


def test_long_report_after_a_handback_is_not_sent_back(repo: Path, worker: Ledger,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """The lead reads the handed-back report, so the closing message's length costs it nothing. The handback hook
    itself marks the run (review: the processor may not have reached the handback when the SubagentStop comes)."""
    state = repo / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    run = _transcript(repo / "t.jsonl", datetime.now(UTC) - timedelta(seconds=6), agent="worker-1",
                      result={"id": "e:91c0a2f1"})
    data = _stop(repo, LONG_REPORT, agent_transcript_path=str(run))
    assert hooks._report_too_long(data, None) is not None
    handback = {**{k: data[k] for k in ("cwd", "session_id", "agent_id", "agent_type")},
                "hook_event_name": "PostToolUse", "tool_name": "SubagentHandback",
                "tool_input": {"message": "Full report: hex won. e:91c0a2f1"}}
    env = {**os.environ, "XDG_STATE_HOME": str(state)}
    env.pop("BENCHBOOK_HOOK_AGENTS", None)
    p = subprocess.run([str(Path(sys.executable).parent / "benchbook"), "hook", "subagent-handback"],
                       input=json.dumps(handback), text=True, capture_output=True, cwd=repo, timeout=30, env=env)
    assert p.returncode == 0 and p.stdout == "" and p.stderr == ""
    assert hooks._report_too_long(data, None) is None


def test_long_report_hook_answers_block_and_keeps_the_full_report(repo: Path, worker: Ledger) -> None:
    """Through the console script: the first stop of a long report that cites this run's own record prints the block
    answer and exits 0. Review of #47: the report also tells of a failure the worker could not record, which the
    one-sentence rewrite may drop, so the full report becomes a note (tag sent-back) although it cites its records;
    the rewrite's stop (stop_hook_active) prints nothing and adds no second note."""
    e = worker.record_experiment({"a": 1}, {"score": 1})
    ref = f"e:{str(e.id)[:8]}"
    run = _transcript(repo / "t.jsonl", datetime.now(UTC) - timedelta(seconds=6), agent=worker.agent,
                      result={"id": ref})
    state = repo / "state"
    env = {**os.environ, "XDG_STATE_HOME": str(state)}
    env.pop("BENCHBOOK_HOOK_AGENTS", None)
    script = str(Path(sys.executable).parent / "benchbook")
    report = (LONG_REPORT.replace("e:91c0a2f1", ref)
              + " The iters=5000 run crashed with a MemoryError and could not be recorded.")
    first = _stop(repo, report, agent_transcript_path=str(run))
    p = subprocess.run([script, "hook", "subagent-stop"], input=json.dumps(first), text=True,
                       capture_output=True, cwd=repo, timeout=30, env=env)
    assert p.returncode == 0 and p.stderr == ""
    assert json.loads(p.stdout)["decision"] == "block"
    again = {**first, "last_assistant_message": f"Hex won. {ref}", "stop_hook_active": True}
    p2 = subprocess.run([script, "hook", "subagent-stop"], input=json.dumps(again), text=True, capture_output=True,
                        cwd=repo, timeout=30, env=env)
    assert p2.returncode == 0 and p2.stdout == "" and p2.stderr == ""
    log = state / "benchbook" / "hook.log"
    for _ in range(150):
        if log.exists() and log.read_text().count("subagent-stop: ") >= 4:
            break
        time.sleep(0.1)
    assert "sent back for a rewrite" in log.read_text()
    [note] = _notes(worker)
    assert note["payload"]["text"] == report and "MemoryError" in note["payload"]["text"]
    assert "sent-back" in note["tags"]


def test_long_report_outside_a_project_is_not_held(tmp_path: Path) -> None:
    env = {**os.environ, "XDG_STATE_HOME": str(tmp_path / "state")}
    for k in ("BENCHBOOK_HOOK_AGENTS", "BENCHBOOK_PROJECT", "ASSAY_PROJECT"):
        env.pop(k, None)
    p = subprocess.run([str(Path(sys.executable).parent / "benchbook"), "hook", "subagent-stop"],
                       input=json.dumps(_stop(tmp_path, LONG_REPORT)), text=True, capture_output=True, cwd=tmp_path,
                       timeout=30, env=env)
    assert p.returncode == 0 and p.stdout == "" and p.stderr == ""


def test_task_id_alone_is_not_a_citation(repo: Path, lead: Ledger, worker: Ledger) -> None:
    [tid] = lead.create_tasks([{"title": "lr sweep"}])
    data = _stop(repo, f"{tid} done, lr=3e-4 gave 2.91")
    assert process("subagent-stop", data).startswith("captured:")


def test_citing_a_record_from_before_this_run_is_captured(repo: Path, worker: Ledger) -> None:
    e = worker.record_experiment({"a": 2}, {"score": 1})
    started = datetime.now(UTC) + timedelta(hours=1)  # the run began after e was recorded
    ref = f"e:{str(e.id)[:8]}"
    data = _stop(repo, f"Baseline {ref} was 1; mine got 1.2 but I did not record it.",
                 agent_transcript_path=str(_transcript(repo / "t.jsonl", started, worker.agent, {"id": ref})))
    assert process("subagent-stop", data, fired_at=(started + timedelta(minutes=1)).timestamp()).startswith("captured:")


def test_citation_must_be_by_this_runs_agent(repo: Path, worker: Ledger) -> None:
    e = worker.record_experiment({"a": 3}, {"score": 1})
    started = datetime.now(UTC) - timedelta(minutes=5)
    ref = f"e:{str(e.id)[:8]}"
    other = _stop(repo, f"Recorded {ref}.",
                  agent_transcript_path=str(_transcript(repo / "o.jsonl", started, "worker-2", {"id": ref})))
    assert process("subagent-stop", other).startswith("captured:")
    mine = _stop(repo, f"Recorded {ref}.", agent_id="b",
                 agent_transcript_path=str(_transcript(repo / "m.jsonl", started, worker.agent, {"id": ref})))
    assert process("subagent-stop", mine) == "cited"


@pytest.mark.parametrize("receipt", ["missing", "read", "duplicate", "different_id"])
def test_citing_a_recent_peer_baseline_preserves_the_report(repo: Path, worker: Ledger, receipt: str) -> None:
    e = worker.record_experiment({"a": 4}, {"score": 1})
    ref = f"e:{str(e.id)[:8]}"
    started = datetime.now(UTC) - timedelta(minutes=5)
    result = {"id": ref}
    author: str | None = worker.agent
    tool = "benchbook_record_experiment"
    if receipt == "missing":
        author = None
        result = {}
    elif receipt == "read":
        tool = "benchbook_get"
    elif receipt == "duplicate":
        result["duplicate_of"] = ref
    elif receipt == "different_id":
        result["id"] = "e:00000000"
    path = _transcript(repo / "t.jsonl", started, author, result, tool)
    data = _stop(repo, f"Baseline {ref} scored 1; my new result is 1.2.", agent_transcript_path=str(path))

    assert process("subagent-stop", data).startswith("captured:")
    assert _notes(worker)[0]["payload"]["text"] == data["last_assistant_message"]


def test_citing_a_record_created_after_the_hook_is_captured(repo: Path, worker: Ledger) -> None:
    e = worker.record_experiment({"a": 5}, {"score": 1})
    ref = f"e:{str(e.id)[:8]}"
    fired_at = datetime.now(UTC) - timedelta(minutes=5)
    path = _transcript(repo / "t.jsonl", fired_at - timedelta(minutes=1), worker.agent, {"id": ref})
    data = _stop(repo, f"See {ref}.", agent_transcript_path=str(path))

    assert process("subagent-stop", data, fired_at=fired_at.timestamp()).startswith("captured:")


def test_direct_cli_write_receipt_is_recognized(repo: Path, worker: Ledger) -> None:
    e = worker.record_experiment({"a": 6}, {"score": 1})
    ref = f"e:{str(e.id)[:8]}"
    started = datetime.now(UTC) - timedelta(minutes=1)
    path = repo / "bash.jsonl"
    rows = [
        {"timestamp": started.isoformat(), "message": {"content": [
            {"type": "tool_use", "id": "bash", "name": "Bash",
             "input": {"command": f"BENCHBOOK_AGENT={worker.agent} benchbook exp record --config '{{}}'"}}]}},
        {"timestamp": (started + timedelta(seconds=1)).isoformat(), "message": {"content": [
            {"type": "tool_result", "tool_use_id": "bash", "content": f"{ref} improved  ★ new best"}]}},
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    data = _stop(repo, f"Recorded {ref}.", agent_transcript_path=str(path))

    assert process("subagent-stop", data) == "cited"


def test_only_benchbook_workers_are_captured(repo: Path, worker: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    data = _stop(repo, "Explore results: the config lives in src/.", agent_type="Explore")
    assert process("subagent-stop", data).startswith("skipped:not-a-worker")
    assert _notes(worker) == []
    monkeypatch.setenv("BENCHBOOK_HOOK_AGENTS", "benchbook-worker,implementer")
    assert process("subagent-stop", {**data, "agent_type": "implementer"}).startswith("captured:")


def test_handback_and_stop_capture_one_report(repo: Path, worker: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    common = {"cwd": str(repo), "session_id": "s9", "agent_id": "a9", "agent_type": "benchbook:benchbook-worker"}
    # the SubagentStop entry is spooled first but must not win
    spooler._write_spool(spool, {"event": "subagent-stop", "project": worker.project_id, "data": {
        **common, "hook_event_name": "SubagentStop", "last_assistant_message": "Handed back."}})
    time.sleep(0.05)
    spooler._write_spool(spool, {"event": "subagent-handback", "project": worker.project_id, "data": {
        **common, "hook_event_name": "PostToolUse", "tool_name": "SubagentHandback",
        "tool_input": {"message": "Full report: hex beats lattice by 0.02."}}})
    s = spooler.replay_now(spool)
    assert (s.captured, s.skipped, s.ok) == (1, 1, True)
    [note] = _notes(worker)
    assert note["payload"]["text"].startswith("Full report")


def test_permanent_failures_go_to_dead_and_replay_reports(repo: Path, worker: Ledger,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    monkeypatch.setattr(spooler, "RETRY_DELAYS", (0, 0))
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    spooler._write_spool(spool, {"event": "subagent-stop", "project": "no-such-project",
                               "data": {"cwd": str(repo), "last_assistant_message": "Lost on a new machine."}})
    spooler._write_spool(spool, {"event": "subagent-stop", "project": worker.project_id,
                               "data": {"cwd": str(repo), "last_assistant_message": "NUL \x00 inside."}})
    t = time.monotonic()
    spooler.replay(spool)
    assert time.monotonic() - t < 10  # no retry loop for an error a retry cannot fix
    assert list(spool.glob("*.json")) == [] and len(list((spool / "dead").glob("*.json"))) == 1
    [note] = _notes(worker)
    assert note["payload"]["text"] == "NUL  inside."
    s = spooler.replay_now(spool)
    assert (s.requeued, s.processed, s.dead, s.ok) == (1, 0, 1, False)
    assert "no-such-project" in str(s) and "dead" in str(s)
    assert s.as_dict()["errors"]


def test_replay_entry_point_returns_summary(repo: Path, worker: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    spooler._write_spool(spool, {"event": "subagent-stop", "project": worker.project_id,
                               "data": {"cwd": str(repo), "last_assistant_message": "Replayed finding."}})
    s = hooks.main("replay")
    assert s is not None and (s.processed, s.captured, s.ok) == (1, 1, True)


def test_replay_quarantines_invalid_utf8_and_drains_valid_reports(repo: Path, worker: Ledger,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    (spool / "broken.json").write_bytes(b"\xff")
    spooler._write_spool(spool, {"event": "subagent-stop", "project": worker.project_id,
                               "data": {"last_assistant_message": "Valid report."}})

    summary = spooler.replay_now(spool)

    assert (summary.captured, summary.dead) == (1, 1)
    assert list(spool.glob("*.json")) == []
    assert (spool / "broken.invalid").read_bytes() == b"\xff"
    assert _notes(worker)[0]["payload"]["text"] == "Valid report."


def test_replay_drains_arrivals_after_snapshot(repo: Path, worker: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    import io

    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    pending = spooler._pending
    queued = False

    def append_after_snapshot(path: Path, lane: str | None = None) -> list[Path]:
        nonlocal queued
        snapshot = pending(path, lane)
        if not queued:
            queued = True
            assert spooler._locked(spool)
            monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
                {"cwd": str(repo), "agent_type": "benchbook-worker", "last_assistant_message": "Concurrent report."})))
            hooks.main("subagent-stop")
        return snapshot

    def unexpected_spawn(*args, **kwargs):
        pytest.fail("The foreground processor already owns the spool.")

    monkeypatch.setattr(spooler, "_pending", append_after_snapshot)
    monkeypatch.setattr(hooks.subprocess, "Popen", unexpected_spawn)

    summary = spooler.replay_now(spool)

    assert (summary.captured, summary.queued, summary.ok) == (1, 0, True)
    assert list(spool.glob("*.json")) == []
    assert _notes(worker)[0]["payload"]["text"] == "Concurrent report."


def test_no_processor_spawned_while_one_drains(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    with spooler._lock(spool, blocking=False) as got:
        assert got and spooler._locked(spool)
    assert not spooler._locked(spool)


def test_missing_project_is_logged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import io

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("BENCHBOOK_PROJECT", raising=False)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(tmp_path), "agent_type": "benchbook-worker",
                                                                     "last_assistant_message": "x"})))
    monkeypatch.setattr(hooks.subprocess, "Popen", lambda *a, **k: None)
    hooks.main("subagent-stop")
    assert "no benchbook project" in (tmp_path / "state" / "benchbook" / "hook.log").read_text()


def test_other_subagents_exit_before_any_work(repo: Path, worker: Ledger) -> None:
    """The plugin hook fires for every subagent; a type outside BENCHBOOK_HOOK_AGENTS records and spools nothing and
    returns quickly through the installed console script."""
    data = _stop(repo, "Explore results: the config lives in src/.", agent_type="Explore")
    state = repo / "state"
    env = {**os.environ, "XDG_STATE_HOME": str(state)}
    env.pop("BENCHBOOK_HOOK_AGENTS", None)
    script = str(Path(sys.executable).parent / "benchbook")
    times = []
    for _ in range(3):
        t = time.monotonic()
        p = subprocess.run([script, "hook", "subagent-stop"], input=json.dumps(data), text=True,
                           capture_output=True, cwd=repo, timeout=30, env=env)
        times.append(time.monotonic() - t)
        assert p.returncode == 0 and p.stdout == "" and p.stderr == ""
    assert min(times) < 0.5, f"hook took {min(times):.3f}s"
    assert not list(state.glob("benchbook/spool/*/*.json"))
    assert not (state / "benchbook" / "hook.log").exists()
    assert _notes(worker) == []


def test_plugin_hook_passes_every_subagent() -> None:
    root = Path(__file__).resolve().parent.parent / "integrations" / "claude-code"
    for f in (root / "hooks" / "hooks.json", root / "manual" / "settings.hooks.json"):
        [stop] = json.loads(f.read_text())["hooks"]["SubagentStop"]
        assert "matcher" not in stop, f


def test_untyped_events_are_not_captured_unless_wildcard(repo: Path, worker: Ledger,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """The hook fires for every subagent: a new event without an agent type is dropped at the entry point, but an
    untyped entry already in the spool (written by an earlier build behind the plugin matcher) is still replayed."""
    import io

    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    monkeypatch.delenv("BENCHBOOK_HOOK_AGENTS", raising=False)
    monkeypatch.setattr(hooks.subprocess, "Popen", lambda *a, **k: None)
    spool = spooler._spool_dir()
    event = {"cwd": str(repo), "hook_event_name": "SubagentStop", "last_assistant_message": "Untyped report."}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    hooks.main("subagent-stop")
    assert not list(spool.glob("*.json"))
    monkeypatch.setenv("BENCHBOOK_HOOK_AGENTS", "*")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    hooks.main("subagent-stop")
    assert len(list(spool.glob("*.json"))) == 1
    monkeypatch.delenv("BENCHBOOK_HOOK_AGENTS")
    assert spooler.replay_now(spool).captured == 1
    assert _notes(worker)[0]["payload"]["text"] == "Untyped report."


def test_the_compaction_summary_is_never_captured(repo: Path, worker: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    """Claude Code's compaction ends with a SubagentStop whose agent_type is "" (T08): the wildcard skips it too."""
    import io

    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    monkeypatch.setenv("BENCHBOOK_HOOK_AGENTS", "*")
    monkeypatch.setattr(hooks.subprocess, "Popen", lambda *a, **k: None)
    event = {"cwd": str(repo), "hook_event_name": "SubagentStop", "agent_type": "", "agent_id": "a1",
             "last_assistant_message": "<analysis>The conversation so far.</analysis>\n<summary>...</summary>"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    hooks.main("subagent-stop")
    assert not list(spooler._spool_dir().glob("*.json"))


def test_hook_help_is_not_read_as_an_event() -> None:
    script = str(Path(sys.executable).parent / "benchbook")
    p = subprocess.run([script, "hook", "--help"], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert p.returncode == 0 and "Usage" in p.stdout


def test_replay_keeps_the_capture_decision_made_at_enqueue(repo: Path, worker: Ledger,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """A custom worker accepted under BENCHBOOK_HOOK_AGENTS=implementer is still captured when `benchbook hook replay`
    runs from a shell with the default setting."""
    import io

    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    monkeypatch.setattr(hooks.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setenv("BENCHBOOK_HOOK_AGENTS", "benchbook-worker,implementer")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"cwd": str(repo), "hook_event_name": "SubagentStop", "agent_type": "implementer",
         "last_assistant_message": "Implementer finding."})))
    hooks.main("subagent-stop")
    spool = spooler._spool_dir()
    [entry] = spool.glob("*.json")
    assert json.loads(entry.read_text())["accepted"] is True
    monkeypatch.delenv("BENCHBOOK_HOOK_AGENTS")
    s = spooler.replay_now(spool)
    assert (s.captured, s.skipped) == (1, 0)
    assert _notes(worker)[0]["payload"]["text"] == "Implementer finding."


def test_entry_without_a_recorded_decision_is_kept_for_a_replay_with_its_setting(
        repo: Path, worker: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    """An earlier build queued an implementer report without `accepted`. Replaying under the default setting must not
    delete it: it waits in dead/ until a replay with the original BENCHBOOK_HOOK_AGENTS captures it."""
    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    monkeypatch.delenv("BENCHBOOK_HOOK_AGENTS", raising=False)
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    entry = {"event": "subagent-stop", "project": worker.project_id, "spooled_at": time.time(),
             "data": {"cwd": str(repo), "hook_event_name": "SubagentStop", "agent_type": "implementer",
                      "last_assistant_message": "Queued before the upgrade."}}
    (spool / "old.json").write_text(json.dumps(entry))
    s = spooler.replay_now(spool)
    assert (s.captured, s.skipped, s.dead) == (0, 0, 1) and not s.ok
    assert (spool / "dead" / "old.json").exists() and not _notes(worker)
    assert "BENCHBOOK_HOOK_AGENTS=" in (spooler._state_dir() / "hook.log").read_text()
    s = spooler.replay_now(spool)  # a second replay with the wrong setting still keeps it
    assert s.dead == 1 and (spool / "dead" / "old.json").exists()
    monkeypatch.setenv("BENCHBOOK_HOOK_AGENTS", "benchbook-worker,implementer")
    s = spooler.replay_now(spool)
    assert (s.captured, s.dead) == (1, 0) and not list(spool.rglob("*.json"))
    assert _notes(worker)[0]["payload"]["text"] == "Queued before the upgrade."


def test_malformed_legacy_entry_does_not_stop_replay(repo: Path, worker: Ledger,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """An earlier build spooled Agent events whatever their tool_input; a string there must not stop the entries
    after it."""
    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    monkeypatch.delenv("BENCHBOOK_HOOK_AGENTS", raising=False)
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    bad = {"event": "subagent-stop", "project": worker.project_id, "spooled_at": time.time(),
           "data": {"cwd": str(repo), "tool_name": "Agent", "tool_input": "not an object",
                    "tool_response": "Legacy report."}}
    (spool / "a-old.json").write_text(json.dumps(bad))
    os.utime(spool / "a-old.json", (1, 1))  # first in the drain order
    spooler._write_spool(spool, {"event": "subagent-stop", "project": worker.project_id, "accepted": True,
                               "data": {"cwd": str(repo), "last_assistant_message": "Valid report."}})
    s = spooler.replay_now(spool)
    assert s.queued == 0 and not list(spool.glob("*.json"))
    assert {n["payload"]["text"] for n in _notes(worker)} == {"Legacy report.", "Valid report."}
    spooler._write_spool(spool, {"event": "subagent-stop", "project": worker.project_id,
                               "data": {"tool_name": "SubagentHandback", "tool_input": ["x"]}})
    assert spooler.replay_now(spool).ok  # no text to capture, and no AttributeError


# a shell call that is not a declared check, as each harness's shell-result hook receives it (docs/harnesses.md)
_NOT_A_CHECK = "git status --short && ls -la src"
NOT_A_CHECK_INPUTS: dict[str, dict] = {
    "claude-code": {"session_id": "s", "hook_event_name": "PostToolUse", "tool_name": "Bash",
                    "tool_input": {"command": _NOT_A_CHECK, "description": "look around"},
                    "tool_response": {"stdout": "", "stderr": "", "interrupted": False, "isImage": False},
                    "tool_use_id": "toolu_1", "duration_ms": 12},
    "codex": {"session_id": "thr_1", "hook_event_name": "PostToolUse", "turn_id": "t", "tool_name": "Bash",
              "tool_use_id": "call_1", "tool_input": {"command": _NOT_A_CHECK}, "tool_response": "M src/x.py\n"},
    "cursor": {"conversation_id": "c", "hook_event_name": "postToolUse", "cursor_version": "1.7.2",
               "tool_name": "Shell", "tool_input": {"command": _NOT_A_CHECK}, "tool_use_id": "abc",
               "tool_output": json.dumps({"exitCode": 0, "stdout": ""}), "duration": 12},
    "gemini": {"session_id": "g", "hook_event_name": "AfterTool", "timestamp": "2026-11-21T09:00:00.000Z",
               "tool_name": "run_shell_command", "tool_input": {"command": _NOT_A_CHECK},
               "tool_response": {"llmContent": "Output: (empty)\nProcess Group PGID: 1", "returnDisplay": ""}},
}


@pytest.mark.parametrize("harness", sorted(NOT_A_CHECK_INPUTS))
def test_bash_hook_for_a_command_that_is_not_a_check_finishes_within_50ms(harness: str, tmp_path: Path) -> None:
    """Acceptance (PR 2-P0b): the Bash hook runs after every Bash call; for one that is not a declared check it reads
    config.toml and leaves within 50 ms, writing nothing. Timed in a fresh interpreter from the console script's
    entry point to its exit (imports included; the interpreter's own start-up is not benchbook's to spend).
    PR 2-P1d: the same for each harness's shell-result event (`--harness` in its manifest)."""
    (tmp_path / ".benchbook").mkdir()
    (tmp_path / ".benchbook" / "config.toml").write_text(
        'project = "p"\n\n[checks.unit]\ncmd = "uv run pytest tests -q --junitxml={junit}"\njunit = true\n\n'
        '[checks.lint]\ncmd = "uv run ruff check src"\n')
    data = {**NOT_A_CHECK_INPUTS[harness], "cwd": str(tmp_path)}
    argv = ["benchbook", "hook", "bash-result"] + ([] if harness == "claude-code" else ["--harness", harness])
    code = ("import io, sys, time\n"
            f"sys.argv = {argv!r}\n"
            "sys.stdin = io.StringIO(" + repr(json.dumps(data)) + ")\n"
            "t = time.perf_counter()\n"
            "from benchbook.entry import main\n"
            "try:\n    main()\nexcept SystemExit as e:\n    assert e.code == 0, e.code\n"
            "print(time.perf_counter() - t)\n")
    env = {**os.environ, "XDG_STATE_HOME": str(tmp_path / "state")}
    times = []
    for _ in range(5):
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tmp_path, env=env,
                           timeout=60)
        assert p.returncode == 0 and p.stderr == "", p.stderr
        *answer, elapsed = p.stdout.splitlines()  # the hook's own stdout, then the time printed above
        assert answer == ([] if harness in ("claude-code", "codex") else ["{}"]), p.stdout
        times.append(float(elapsed))
    assert min(times) < 0.05, f"bash-result ({harness}) took {min(times) * 1000:.1f} ms"
    assert not (tmp_path / "state").exists()


# REPL-mode transcripts (docs/harnesses.md, "Claude Code: REPL mode transcripts") ---------------------------------
# Reduced from two SciFact worker transcripts (Claude Code 2.1.345): every tool call the worker's REPL scripts made is
# a pair of isVirtual rows with a repl_ id, an empty tool_result content and the output in the row's toolUseResult;
# every exp run was "cd '<dir>' && benchbook ... exp run ...". Statements, outputs and paths are removed.
REPL_TRANSCRIPTS = Path(__file__).parent / "fixtures" / "transcripts"
REPL_RECEIPTS = {
    "repl_worker_a.jsonl": ("worker-4", ["e:3a3dccab", "e:70a4b5f8", "e:2e78ad65", "e:5934945c", "e:0266f4fa",
                                         "e:5908dea0", "e:dbb03ff1", "e:711ff4f1", "e:702dd511", "e:64f98e17",
                                         "e:ae0a0f79", "e:1ae67253", "c:98813afa", "c:e44807fe", "c:2e498b42"]),
    # two exp runs failed (is_error, an error text in content): no receipt
    "repl_worker_b.jsonl": ("worker-3", ["e:54d45a01", "e:75932794", "e:53f322f5", "e:76113f60", "e:bbbf6928",
                                         "e:b8544a3d", "e:bcbc55e4", "e:f3e9c843", "e:0cb2db59", "e:1a6f269e",
                                         "c:21db3622", "c:e088eb59", "c:93763223"]),
}


@pytest.mark.parametrize("name", sorted(REPL_RECEIPTS))
def test_receipts_of_repl_mode_tool_calls_are_read(name: str) -> None:
    """All 14 SciFact notes were captured although each report cited the worker's own records: no receipt was read."""
    from benchbook.hooks import citations

    agent, refs = REPL_RECEIPTS[name]
    start, receipts, edited = citations.scan_transcript(
        {"agent_transcript_path": str(REPL_TRANSCRIPTS / name)}, datetime(2026, 12, 12, tzinfo=UTC))
    assert start is not None and start.date().isoformat() == "2026-12-11"
    assert receipts == dict.fromkeys(refs, agent)
    if name.endswith("a.jsonl"):  # the virtual Write of the worker's component still tells where it worked
        assert edited == ("/work/retrieval-swarm/components/worker4_hybrid.py",)


def test_a_repl_mode_report_citing_its_own_records_is_not_captured(repo: Path, worker: Ledger) -> None:
    """End to end: the swarm's transcript, with its ids and agent swapped for records of this test's worker and its
    clock moved to now."""
    e = worker.record_experiment({"a": 8}, {"score": 1})
    c = worker.propose_claim("observation", "a=8 scores 1")
    mine = {"e:3a3dccab": f"e:{str(e.id)[:8]}", "c:98813afa": f"c:{str(c.id)[:8]}", "worker-4": worker.agent}
    text = (REPL_TRANSCRIPTS / "repl_worker_a.jsonl").read_text(encoding="utf-8")
    for old, new in mine.items():
        text = text.replace(old, new)
    rows = [json.loads(line) for line in text.splitlines()]
    last = max(datetime.fromisoformat(r["timestamp"]) for r in rows if "timestamp" in r)
    shift = datetime.now(UTC) - timedelta(seconds=30) - last
    for r in rows:
        if "timestamp" in r:
            r["timestamp"] = (datetime.fromisoformat(r["timestamp"]) + shift).isoformat()
    path = repo / "repl.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    report = (f"Hybrid BM25 + dense: RRF k=60 scored lower than dense alone ({mine['e:3a3dccab']}); "
              f"claim {mine['c:98813afa']}. ") * 8
    assert process("subagent-stop", _stop(repo, report, agent_transcript_path=str(path))) == "cited"


@pytest.mark.parametrize(("command", "write"), [
    ("cd '/work/swarm' && benchbook --agent w exp run --config '{}' -- python e.py", True),
    ("cd /work/swarm && benchbook --agent w exp run --config '{}' -- python e.py 2>&1", True),
    ("benchbook --agent w exp run --config '{}' -- python e.py 2>&1", True),
    ("benchbook --agent w exp run --config '{}' -- 'make eval && cat score'", True),  # the && is the command's own
    ("cd /work/swarm && benchbook --agent w exp run --config '{}' -- python e.py | tail -3", False),
    ("cd /work/swarm; benchbook --agent w exp run --config '{}' -- python e.py", False),
    ("cd /a && cd /b && benchbook --agent w exp run --config '{}' -- python e.py", False),
    ("cd /work/swarm && benchbook --agent w exp run --config '{}' -- python e.py && echo done", False),
    ("benchbook --agent w exp run --config '{}' -- python e.py 2>&1 >/dev/null", False),
])
def test_an_exp_run_after_cd_or_before_2_to_1_is_a_write(command: str, write: bool) -> None:
    from benchbook.hooks import citations

    got = citations._write_tool({"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": command}})
    assert got == (("e", "w", False, True) if write else None)



@pytest.mark.parametrize("stdout", ["e:1a2b3c4d improved  ★ new best",
                                    '{"ok": true, "id": "e:1a2b3c4d", "outcome": "x"}'])
def test_a_repl_mode_receipt_is_read_from_stdout_alone(stdout: str) -> None:
    """Review: exp record with two leases prints its receipt on stdout and a warning on stderr; the REPL row's
    toolUseResult has both, and stdout + stderr was no receipt, as text or --json."""
    from benchbook.hooks import citations

    row = {"toolUseResult": {"stdout": stdout + "\n", "stderr": "warning: you hold 2 tasks (t:1, t:2); pass --task"}}
    text = citations._result_text(row, {"type": "tool_result", "content": ""})
    assert citations._receipt(text, "e", False) == "e:1a2b3c4d"


def test_the_author_is_read_from_benchbook_arguments_only() -> None:
    """Review: an evaluation command with its own --agent after -- named the author instead of benchbook's --agent."""
    from benchbook.hooks import citations

    cmd = "benchbook --agent worker-3 exp run --config '{}' --seed 0 -- python eval.py --agent baseline"
    got = citations._write_tool({"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": cmd}})
    assert got == ("e", "worker-3", False, True)



@pytest.mark.parametrize("stdout", ["warning: you hold 2 tasks (t:1, t:2); pass --task\ne:1a2b3c4d improved",
                                    'warning: you hold 2 tasks\n{"ok": true, "id": "e:1a2b3c4d", "outcome": "x"}',
                                    "e:1a2b3c4d improved\nnotice: recorded as a repeat of e:00000000"])
def test_a_receipt_is_read_past_benchbooks_own_notes(stdout: str) -> None:
    """Review: a REPL-mode shell merges the command's stderr into stdout (every recorded Bash toolUseResult has an
    empty stderr), so benchbook's warning and notice lines sit next to the receipt there."""
    from benchbook.hooks import citations

    text = citations._result_text({"toolUseResult": {"stdout": stdout, "stderr": ""}}, {"content": ""})
    assert citations._receipt(text, "e", False) == "e:1a2b3c4d"



@pytest.mark.parametrize("json_out", [False, True])
def test_a_receipt_is_read_past_the_directory_cd_prints(json_out: bool) -> None:
    """Review: under CDPATH, 'cd DIR && benchbook ... exp record ...' prints the directory before the receipt, and the
    worker's report was captured again. The receipt is the last receipt-shaped line; who wrote the output is settled by
    the command line, which still refuses any other command."""
    from benchbook.hooks import citations

    cmd = "cd swarm && benchbook --agent w exp record --config '{}' --metrics '{\"score\": 1}'"
    if json_out:
        cmd = cmd.replace("exp record", "--json exp record")
    assert citations._write_tool({"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": cmd}}) \
        == ("e", "w", False, False)
    receipt = '{"ok": true, "id": "e:1a2b3c4d", "outcome": "improved"}' if json_out else "e:1a2b3c4d improved"
    assert citations._receipt(f"/work/swarm\n{receipt}", "e", False) == "e:1a2b3c4d"
    for other in ("cd swarm && echo e:1a2b3c4d improved",
                  "cd swarm && benchbook --agent w exp record --config '{}'; echo e:1a2b3c4d improved",
                  "cd swarm && benchbook --agent w exp record --config '{}' && echo e:1a2b3c4d improved"):
        assert citations._write_tool({"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": other}}) \
            is None
    assert citations._receipt("/work/swarm\nduplicate of e:1a2b3c4d: same config", "e", False) is None



@pytest.mark.parametrize("json_out", [False, True])
def test_an_exp_run_receipt_is_never_taken_from_the_evaluations_output(json_out: bool) -> None:
    """Review: an exp run that could not record its run printed no 'benchbook: ' line, and the line scan took a
    receipt-shaped line the evaluation command had printed. An exp run's receipt is benchbook's last line only, and an
    error of exp run itself means none."""
    from benchbook.hooks import citations

    cmd = "cd swarm && benchbook --agent w exp run --config '{}' -- python eval.py"
    write = citations._write_tool({"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": cmd}})
    assert write == ("e", "w", False, True)
    if json_out:
        text = ('{"ok": true, "ran": true, "id": "e:1a2b3c4d"}\n'
                '{"ok": false, "error": "the command ran (ok, exit code 0) but could not be recorded: x"}')
    else:
        text = ("e:1a2b3c4d improved\nbenchbook: recorded e:1a2b3c4d improved (ok, 0.1s)\n"
                "error: the command ran (ok, exit code 0) but could not be recorded: x")
    assert citations._receipt(text, "e", False, exp_run=True) is None
    assert citations._receipt("e:1a2b3c4d improved\nscore: 1", "e", False, exp_run=True) is None
