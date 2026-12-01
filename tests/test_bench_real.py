"""Exercise the real harness offline using the evaluator and synthetic Claude stream records."""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest

from bench import real
from bench.common import CODE_REF, EXP_RUN_COMMAND, load_evals
from benchbook import Ledger
from benchbook.hooks.subagent import process
from tests.conftest import make_project


def args(**overrides: object) -> SimpleNamespace:
    defaults = {"model": "sonnet", "rounds": 2, "workers": 3, "evals": 4, "max_turns": 20,
                "max_budget_usd": 0.75, "wall_clock": 5, "execute": False}
    return SimpleNamespace(**{**defaults, **overrides})


ROOT = Path(__file__).resolve().parent.parent
CFG = {"init": "hex", "optimizer": "slsqp", "iters": 10, "perturb": 0.0}


def test_real_preview_isolated_and_budgeted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BENCHBOOK_PROJECT", "inherited-project")

    def no_subprocess(*_a: object, **_kw: object) -> None:
        pytest.fail("preview must neither initialize a project nor launch Claude")

    monkeypatch.setattr(subprocess, "run", no_subprocess)
    ids = set()
    for mode, root in (("A", "a"), ("B", "b"), ("C", "c1"), ("C", "c2")):
        out = Path(root) / f"{mode}-1"
        assert real.run_real(mode, out, 1, args()) is None
        meta = json.loads((out / "command.json").read_text())
        assert Path(meta["env"]["BENCH_EVALS"]) == (out / "evals.jsonl").resolve()
        assert meta["cmd"][meta["cmd"].index("--max-budget-usd") + 1] == "0.75"
        assert meta["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "sonnet"
        assert meta["env"]["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"] == "1"
        if mode == "C":
            ids.add(meta["project_id"])
            assert meta["env"]["BENCHBOOK_PROJECT"] == meta["project_id"]
            assert meta["init"][3] == meta["project_id"]
            assert "--plugin-dir" in meta["cmd"]
            assert f"Bash({EXP_RUN_COMMAND}:*)" in meta["cmd"][-1].split(",")
            assert "Bash(python tools/evaluate.py:*)" not in meta["cmd"][-1].split(",")
            assert EXP_RUN_COMMAND in meta["cmd"][2]
            assert "Bash tool timeout to 600000 ms" in meta["cmd"][2]
            assert (out / "work" / "tools" / "benchbook_eval.py").is_file()
        else:
            assert meta["init"] is None and "BENCHBOOK_PROJECT" not in meta["env"]
            assert "--strict-mcp-config" in meta["cmd"] and "--plugin-dir" not in meta["cmd"]
            assert "Bash(python tools/evaluate.py:*)" in meta["cmd"][-1].split(",")
    assert len(ids) == 2


def test_real_evaluator_writes_unique_receipts_from_work_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("scipy")
    monkeypatch.chdir(tmp_path)
    out = Path("relative") / "A-1"
    prepared = real.prepare("A", out, args())
    command = [sys.executable, "tools/evaluate.py", "--config", json.dumps(CFG), "--seed", "1", "--agent", "worker"]
    receipts = [
        json.loads(subprocess.run(command, cwd=prepared.work, env=prepared.env, capture_output=True, check=True,
                                  text=True).stdout)
        for _ in range(2)
    ]
    assert receipts[0]["eval_id"] != receipts[1]["eval_id"]
    assert all(receipt["run_status"] == "ok" for receipt in receipts)
    rows = load_evals(out / "evals.jsonl")
    assert [row["eval_id"] for row in rows] == [receipt["eval_id"] for receipt in receipts]


@pytest.fixture
def prepared_c(tmp_path: Path, db_url: str, monkeypatch: pytest.MonkeyPatch) -> real.PreparedRun:
    monkeypatch.setenv("BENCHBOOK_DATABASE_URL", db_url)
    prepared = real.prepare("C", tmp_path / "C-1", args())
    assert prepared.init is not None
    subprocess.run(prepared.init, cwd=prepared.work, env=prepared.env, check=True, capture_output=True, timeout=60)
    return prepared


def evaluate_c(prepared: real.PreparedRun, *argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*shlex.split(EXP_RUN_COMMAND), "--agent", "worker", *argv],
                          cwd=prepared.work, env=prepared.env, capture_output=True, text=True, timeout=45)


def test_prepared_c_serializes_duplicates_and_keeps_concurrent_receipts(prepared_c: real.PreparedRun) -> None:
    pytest.importorskip("scipy")
    with ThreadPoolExecutor(max_workers=3) as pool:
        # One exact duplicate races the first attempt while a different seed runs independently.
        default_perturb = {key: value for key, value in CFG.items() if key != "perturb"}
        jobs = [pool.submit(evaluate_c, prepared_c, "--config", json.dumps(config), "--seed", str(seed))
                for config, seed in ((CFG, 0), (default_perturb, 0), (default_perturb, 1))]
        results = [job.result() for job in jobs]
    assert sorted(p.returncode for p in results) == [0, 0, 2], [(p.stdout, p.stderr) for p in results]
    summaries = [json.loads(p.stdout) for p in results]
    # The racer either finds the key in progress or, arriving after the first run, its record.
    racer = next(s for s in summaries if s.get("ran") is False)
    assert racer.get("in_progress") or racer.get("duplicate_of"), racer
    assert all(s["recorded"] for p, s in zip(results, summaries, strict=True) if p.returncode == 0)
    rows = load_evals(Path(prepared_c.env["BENCH_EVALS"]))
    assert len(rows) == 2 and len({row["eval_id"] for row in rows}) == 2
    assert all(row["config"] == CFG for row in rows)
    assert prepared_c.project_id and real._retained(rows, real._ledger_receipts(prepared_c.project_id)) == 2
    assert {s["eval_id"] for s in summaries if s.get("recorded")} == {row["eval_id"] for row in rows}
    out = prepared_c.work.parent
    real.export_ledger(out, prepared_c.env, prepared_c.work)
    archive = real._saved_ledger_receipts(out)
    assert archive is not None and real._retained(rows, archive[1]) == 2


def wrapper_module(prepared: real.PreparedRun, monkeypatch: pytest.MonkeyPatch) -> Any:
    for key in ("BENCH_ROOT", "BENCH_EVALS", "BENCHBOOK_PROJECT", "XDG_STATE_HOME"):
        monkeypatch.setenv(key, prepared.env[key])
    from bench.tools import benchbook_eval

    return benchbook_eval


def test_c_returns_at_once_for_a_key_in_progress(prepared_c: real.PreparedRun,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of PR #48: a second attempt on the same key waited, silently, for the whole first evaluation."""
    benchbook_eval = wrapper_module(prepared_c, monkeypatch)
    log = Path(prepared_c.env["BENCH_EVALS"])
    pending = "a" * 32
    with benchbook_eval.attempt_lock(log, CFG, 0) as lock:  # an evaluation of this key is running
        benchbook_eval.set_pending(lock, pending)
        busy = evaluate_c(prepared_c, "--config", json.dumps(CFG), "--seed", "0")
    assert busy.returncode == 2, busy.stdout + busy.stderr
    assert json.loads(busy.stdout) == {"ok": False, "ran": False, "in_progress": True, "pending_eval_id": pending}
    assert not load_evals(log)


def test_c_reports_a_recorded_receipt_its_call_left_reserved(prepared_c: real.PreparedRun,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of PR #48: after a Bash call stopped between the ledger write and releasing the key, a retry was told
    recorded false for a recorded run and spent a --recover turn."""
    pytest.importorskip("scipy")
    benchbook_eval = wrapper_module(prepared_c, monkeypatch)
    log = Path(prepared_c.env["BENCH_EVALS"])
    same_key = ("--config", json.dumps(CFG), "--seed", "0")
    first = evaluate_c(prepared_c, *same_key)
    assert first.returncode == 0, first.stdout + first.stderr
    receipt = json.loads(first.stdout)

    def stop_before_release() -> None:
        with benchbook_eval.attempt_lock(log, CFG, 0) as lock:
            benchbook_eval.set_pending(lock, receipt["eval_id"])

    stop_before_release()
    retry = evaluate_c(prepared_c, *same_key)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert json.loads(retry.stdout) == receipt
    stop_before_release()
    other = evaluate_c(prepared_c, *same_key, "--agent", "other-worker")
    assert other.returncode == 2 and json.loads(other.stdout)["duplicate_of"] == receipt["id"]
    assert len(load_evals(log)) == 1


def test_c_recovers_a_failed_ledger_write_without_another_evaluation(prepared_c: real.PreparedRun, db_url: str) -> None:
    pytest.importorskip("scipy")
    project = prepared_c.project_id
    assert project
    # Fail only this project's insert, after the real evaluator has finished.
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute("CREATE FUNCTION pg_temp.reject_bench_eval() RETURNS trigger LANGUAGE plpgsql "
                     "AS $$ BEGIN RAISE EXCEPTION 'fixture blocked the write'; END; $$")
        conn.execute(psycopg.sql.SQL(
            "CREATE TRIGGER fixture_reject_bench_eval BEFORE INSERT ON benchbook.experiments "
            "FOR EACH ROW WHEN (NEW.project_id = {}) EXECUTE FUNCTION pg_temp.reject_bench_eval()"
        ).format(psycopg.sql.Literal(project)))
        try:
            failed = evaluate_c(prepared_c, "--config", json.dumps(CFG), "--seed", "0")
        finally:
            conn.execute("DROP TRIGGER fixture_reject_bench_eval ON benchbook.experiments")
    assert failed.returncode == 1, failed.stdout + failed.stderr
    receipt = json.loads(failed.stdout)
    assert receipt["recorded"] is False and receipt["run_status"] == "ok"
    assert not real._ledger_receipts(project)
    same_key = ("--config", json.dumps(CFG), "--seed", "0")
    waiter = evaluate_c(prepared_c, *same_key, "--agent", "other-worker")
    assert waiter.returncode == 2 and json.loads(waiter.stdout)["pending_eval_id"] == receipt["eval_id"]
    retry = evaluate_c(prepared_c, *same_key)
    assert retry.returncode == 2 and json.loads(retry.stdout) == receipt
    attempts = [evaluate_c(prepared_c, "--recover", receipt["eval_id"]) for _ in range(2)]
    assert all(p.returncode == 0 for p in attempts), [(p.stdout, p.stderr) for p in attempts]
    saved = [json.loads(p.stdout) for p in attempts]
    assert saved[0] == saved[1] and saved[0]["recorded"]
    rows = load_evals(Path(prepared_c.env["BENCH_EVALS"]))
    ledger = real._ledger_receipts(project)
    assert len(rows) == len(ledger) == real._retained(rows, ledger) == 1
    duplicate = evaluate_c(prepared_c, *same_key)
    assert duplicate.returncode == 2 and json.loads(duplicate.stdout)["duplicate_of"] == saved[0]["id"]


def test_c_matches_failed_receipts(prepared_c: real.PreparedRun, tmp_path: Path,
                                  monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("scipy")
    benchbook_eval = wrapper_module(prepared_c, monkeypatch)
    monkeypatch.chdir(prepared_c.work)

    # Exercise the real receipt supervisor and the CLI. Supply an invalid result and enforce a short timeout.
    injected = tmp_path / "bench" / "tools" / "_exp_evaluator.py"
    injected.parent.mkdir(parents=True)
    injected.write_text(
        "import os, sys\n"
        "sys.path.insert(0, os.environ['BENCH_ROOT'])\n"
        "from bench.tools import _exp_evaluator as evaluator\n"
        "seed = os.environ['BENCHBOOK_EXP_SEED']\n"
        "if seed == '1':\n"
        "    evaluator.bounded_solve = lambda *_: {'run_status': 'invalid', 'value': None, 'notes': 'fixture'}\n"
        "elif seed == '2':\n"
        "    evaluator.SOLVE_TIMEOUT = 0.01\n"
        "evaluator.evaluate(sys.argv[2], sys.argv[3])\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(benchbook_eval, "ROOT", tmp_path)
    log = Path(prepared_c.env["BENCH_EVALS"])
    for seed, status in ((-1, "error"), (1, "invalid"), (2, "timeout")):
        assert benchbook_eval.run(log, "worker", CFG, seed) == 0
        data = json.loads(capsys.readouterr().out)
        assert data["recorded"] and data["run_status"] == status and data["value"] is None
        # Recovering an already-written failed result must not insert a second experiment.
        assert benchbook_eval.recover(log, "worker", data["eval_id"]) == 0
        assert json.loads(capsys.readouterr().out)["id"] == data["id"]
    rows = load_evals(log)
    assert prepared_c.project_id
    claimed = real._ledger_receipts(prepared_c.project_id)
    assert len(rows) == len(claimed) == real._retained(rows, claimed) == 3


@pytest.mark.parametrize("mode", ["A", "C"])
def test_every_arm_keeps_tool_search(tmp_path: Path, mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without ToolSearch in --tools Claude Code loads MCP tools upfront: C's lead would carry every benchbook tool
    definition in its first prompt, which an interactive session defers. A runner's ENABLE_TOOL_SEARCH is dropped."""
    monkeypatch.setenv("ENABLE_TOOL_SEARCH", "false")
    prepared = real.prepare(mode, tmp_path / f"{mode}-1", args())
    assert "ENABLE_TOOL_SEARCH" not in prepared.env
    cmd = prepared.cmd
    assert "ToolSearch" in cmd[cmd.index("--tools") + 1].split(",")
    assert "ToolSearch" in cmd[cmd.index("--allowedTools") + 1].split(",")


def test_printed_command_drops_tool_search_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    """Review of #47: without --execute the runner prints the command to run by hand; run from the same shell, it
    must not keep the ENABLE_TOOL_SEARCH that prepare() drops from a real run."""
    monkeypatch.setenv("ENABLE_TOOL_SEARCH", "false")
    assert real.run_real("C", tmp_path / "C-1", 1, args()) is None
    printed = capsys.readouterr().out
    assert "unset BENCHBOOK_PROJECT ASSAY_PROJECT ENABLE_TOOL_SEARCH && export " in printed
    shell = printed.split("] ", 1)[1].split(" && ")
    env = subprocess.run(["bash", "-c", " && ".join([*shell[1:3], "env"])], capture_output=True, text=True,
                         env={**os.environ, "ENABLE_TOOL_SEARCH": "false"}, check=True).stdout
    assert "ENABLE_TOOL_SEARCH=" not in env


def test_capture_keeps_stream_timestamps_and_rejects_process_failure(tmp_path: Path) -> None:
    prepared = real.prepare("A", tmp_path / "A-1", args())
    prepared.cmd = [sys.executable, "-c", """print('{"type":"assistant"}'); print('{"type":"result"}')"""]
    real._capture(prepared, prepared.work.parent, 1)
    events = real._read_stream(prepared.work.parent)
    assert [event["type"] for _, event in events] == ["assistant", "result"]
    assert events[1][0] >= events[0][0] > 0

    prepared.cmd = [sys.executable, "-c", "raise SystemExit(17)"]
    with pytest.raises(real.BenchRunError, match="exited with status 17"):
        real._capture(prepared, prepared.work.parent, 1)


def receipt(n: int, seed: int, score: float | None, *, config: dict | None = None) -> dict:
    return {"eval_id": f"{n:032x}", "config": config or CFG, "code_ref": CODE_REF, "seed": seed, "value": score,
            "run_status": "ok" if score is not None else "invalid"}


def write_run(out: Path, evals: list[dict], final_report: list[dict], **usage_overrides: object) -> None:
    out.mkdir(parents=True, exist_ok=True)
    rows = [dict(row, finished_ns=(i + 1) * 100) for i, row in enumerate(evals)]
    (out / "evals.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    top = {"id": "lead", "usage": {"input_tokens": 110, "cache_read_input_tokens": 20, "output_tokens": 5}}
    sub = {"id": "worker", "usage": {"input_tokens": 900, "output_tokens": 10}}
    final = {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.1,
             "usage": {"input_tokens": 1010, "cache_read_input_tokens": 20, "output_tokens": 15},
             "structured_output": {"summary": "done", "evaluations": final_report}}
    final.update(usage_overrides)
    stream = [{"type": "assistant", "message": top},
              {"type": "assistant", "message": sub, "parent_tool_use_id": "tool-1"},
              {"type": "assistant", "message": sub, "parent_tool_use_id": "tool-1"}, final]
    (out / "lead.stream.jsonl").write_text("".join(json.dumps(row) + "\n" for row in stream))
    (out / "lead.timestamps").write_text("150\n250\n251\n500\n")


def test_real_parser_measures_ids_losses_and_usage(tmp_path: Path) -> None:
    first = receipt(1, 0, 2.60000)
    second = receipt(2, 1, 2.60001)
    failed = receipt(3, 5, None, config={**CFG, "init": "random"})
    out = tmp_path / "A-1"
    write_run(out, [first, second, failed], [first, failed, dict(second, value=first["value"])])
    result = real.parse("A", out, 1, None, 1.0)
    assert result.evaluations == 3 and result.lost_results == 1
    assert result.duplicate_ratio == pytest.approx(2 / 3)
    assert result.lead_context_max == 130 and result.tokens_total == 1045
    assert result.curve == [(135, 2.6), (1045, 2.60001)]
    assert result.cost_usd == 0.1

    results = out / "work" / "results"
    results.mkdir(parents=True)
    (results / "second.json").write_text(json.dumps(second))
    (results / "malformed.json").write_text("unfinished evidence")
    assert real.parse("B", out, 1, None, 1.0).lost_results == 0


def test_real_parser_uses_only_endpoint_when_usage_differs(tmp_path: Path) -> None:
    score = receipt(1, 0, 2.5)
    write_run(tmp_path, [score], [score], usage={"input_tokens": 1500, "output_tokens": 10})
    parsed = real.parse("A", tmp_path, 1, None, 1.0)
    assert parsed.curve == [(1510, 2.5)]
    assert parsed.curve_source == "final aggregate only"


@pytest.mark.parametrize(("patch", "error"), [
    ({"total_cost_usd": 2.0}, "exceeded"),
    ({"usage": {}}, "invalid final"),
    ({"subtype": "error_max_budget_usd", "is_error": True}, "did not finish"),
    ({"structured_output": None}, "missing structured"),
])
def test_real_parser_rejects_invalid_run(tmp_path: Path, patch: dict, error: str) -> None:
    score = receipt(1, 0, 2.5)
    write_run(tmp_path, [score], [score], **patch)
    with pytest.raises(real.BenchRunError, match=error):
        real.parse("A", tmp_path, 1, None, 1.0)


def test_real_parser_rejects_missing_evaluations(tmp_path: Path) -> None:
    write_run(tmp_path, [], [])
    with pytest.raises(real.BenchRunError, match="no evaluations"):
        real.parse("A", tmp_path, 1, None, 1.0)


def test_real_parser_checks_ledger_hook_and_final_report(tmp_path: Path, db_url: str,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHBOOK_DATABASE_URL", db_url)
    pid = make_project(db_url, metric="sum_radii")
    worker = Ledger.open(project=pid, agent="worker")
    first = receipt(1, 0, 2.6000)
    second = receipt(2, 1, 2.60001)
    invalid = receipt(3, 5, None, config={**CFG, "init": "random"})
    captured = receipt(4, 7, 2.2)
    missing = receipt(5, 0, None, config={**CFG, "init": "grid"})
    write_run(tmp_path, [first, second, invalid, captured, missing], [second])
    for row in (first, invalid):
        recorded = worker.record_experiment(
            row["config"], {"sum_radii": row["value"]} if row["value"] is not None else {},
            seed=row["seed"], code_ref=row["code_ref"], run_status=row["run_status"],
            trace_ref={"system": "benchbook-bench" if row is first else "assay-bench", "trace_id": row["eval_id"]},
        )
        assert recorded.id is not None
    worker.record_experiment(missing["config"], seed=missing["seed"], code_ref=missing["code_ref"],
                             run_status=missing["run_status"],
                             trace_ref={"system": "wrong-system", "trace_id": missing["eval_id"]})
    body = json.dumps({"evaluations": [captured, dict(missing, run_status="timeout")]})
    assert process("subagent-stop", {"last_assistant_message": body}, project=pid).startswith("captured:")
    result = real.parse("C", tmp_path, 1, pid, 1.0)
    assert result.lost_results == 1


def _fake_claude(tmp_path: Path, version: str) -> Path:
    """A claude that answers --version and fails any other call (a paid call would be one)."""
    claude = tmp_path / "bin" / "claude"
    claude.parent.mkdir(exist_ok=True)
    claude.write_text(f"#!/bin/sh\n[ \"$1\" = --version ] || exit 99\nprintf '%s\\n' '{version} (Claude Code)'\n",
                      encoding="utf-8")
    claude.chmod(0o755)
    return claude


@pytest.mark.parametrize("driver", ["bench.run", "bench.code.run", "bench.boundary.run"])
def test_a_different_claude_version_stops_every_driver_before_a_paid_call(tmp_path: Path, driver: str) -> None:
    """2026-11-24: the installed CLI updated itself from 2.1.330 to 2.1.331 mid-sweep and nothing stopped the runs."""
    claude = _fake_claude(tmp_path, "2.1.331")
    out = tmp_path / "out"
    common = ["--execute", "--claude-version", "2.1.330", "--claude-bin", str(claude), "--out", str(out)]
    extra = {"bench.run": ["--configs", "A", "--runs", "1"], "bench.code.run": [],
             "bench.boundary.run": ["--arms", "A", "--model", "m", "--max-budget-usd", "1", "--probe-budget-usd", "1",
                                    "--total-budget-usd", "1", "--tasks", str(_boundary_tasks(tmp_path)),
                                    "--registration", str(_registration(tmp_path))]}[driver]
    p = subprocess.run([sys.executable, "-m", driver, *common, *extra], capture_output=True, text=True, timeout=120,
                       cwd=ROOT)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "--claude-version 2.1.330" in p.stderr and "2.1.331" in p.stderr
    assert not out.exists()


def test_pin_claude_checks_the_number_and_warns_without_a_pin(tmp_path: Path,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    claude = _fake_claude(tmp_path, "2.1.330")
    pinned = argparse.Namespace(claude_bin=str(claude), claude_version="2.1.330")
    assert real.pin_claude(pinned) == "2.1.330 (Claude Code)" and capsys.readouterr().err == ""
    assert real.pin_claude(argparse.Namespace(claude_bin=str(claude))) == "2.1.330 (Claude Code)"
    assert "no --claude-version" in capsys.readouterr().err
    with pytest.raises(ValueError, match="--claude-version 2.1.331: "):
        real.pin_claude(argparse.Namespace(claude_bin=str(claude), claude_version="2.1.331"))
    with pytest.raises(argparse.ArgumentTypeError):
        real.version_arg("2.1")
    assert real.claude_bin(argparse.Namespace()) == "claude"


@pytest.mark.parametrize("requested", [None, "./bin/claude"])
def test_run_uses_the_pinned_executable_in_a_different_cwd_and_path(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, requested: str | None) -> None:
    monkeypatch.chdir(tmp_path)
    claude = _fake_claude(tmp_path, "2.1.330")
    monkeypatch.setenv("PATH", f"{claude.parent}{os.pathsep}{os.environ['PATH']}")
    options = args(claude_bin=requested, claude_version="2.1.330")
    assert real.pin_claude(options) == "2.1.330 (Claude Code)"

    prepared = real.prepare("A", tmp_path / "trial", options)
    shadow = _fake_claude(prepared.work, "2.1.331")
    prepared.env["PATH"] = str(shadow.parent)
    prepared.cmd[1:] = ["--version"]
    real._capture(prepared, prepared.work.parent, 1)

    assert prepared.cmd[0] == str(claude.resolve())
    assert (prepared.work.parent / "lead.stream.jsonl").read_text() == "2.1.330 (Claude Code)\n"


def _boundary_tasks(tmp_path: Path) -> Path:
    from tests.test_bench_boundary import task_manifest

    return task_manifest(tmp_path)


def _registration(tmp_path: Path) -> Path:
    from tests.test_bench_boundary import registration

    return registration(tmp_path)


def test_worker_models_are_counted_and_off_runs_listed_apart(tmp_path: Path) -> None:
    """30-C-1: the lead passed model "haiku" to all 100 Agent calls, which won over CLAUDE_CODE_SUBAGENT_MODEL;
    30-C-2 ran 28 of 90 workers. Both stay in the table and are listed under it."""
    from bench.report import write_report

    def assistant(content: list[dict[str, object]], *, parent: str | None = None, model: str = "claude-sonnet-5-5",
                  mid: str = "m") -> tuple[int, dict[str, object]]:
        return 0, {"type": "assistant", "parent_tool_use_id": parent,
                   "message": {"id": mid, "model": model, "content": content}}

    call = {"type": "tool_use", "name": "Agent", "id": "t1", "input": {"prompt": "p", "model": "haiku"}}
    events = [assistant([call], mid="lead-1"), assistant([{"type": "text", "text": "a"}], mid="lead-1"),
              assistant([{"type": "tool_use", "name": "Agent", "id": "t2", "input": {"prompt": "p"}}], mid="lead-2"),
              assistant([{"type": "text", "text": "w"}], parent="t1", model="claude-haiku-5-5", mid="w1"),
              assistant([{"type": "tool_use", "name": "Bash", "id": "b", "input": {}}], parent="t1",
                        model="claude-haiku-5-5", mid="w1"),
              assistant([{"type": "text", "text": "w"}], parent="t2", mid="w2"),
              assistant([{"type": "text", "text": "API error"}], parent="t2", model="<synthetic>", mid="e1")]
    assert real.model_counts(events) == ({"claude-haiku-5-5": 1, "claude-sonnet-5-5": 1}, {"(none)": 1, "haiku": 1})

    def row(config: str, run: int, **extra: object) -> dict[str, object]:
        return {"config": config, "run": run, "evaluations": 1, "duplicate_ratio": 0, "lost_results": 0,
                "lead_context_max": 1, "tokens_total": 1, "final_best": None, "curve": [],
                "subagent_models": {"claude-sonnet-5-5": 300}, "agent_model_params": {"(none)": 90, "sonnet": 3},
                "delivered_worker_reports": 90, **extra}

    runs = [row("A", 1), row("C", 1, subagent_models={"claude-haiku-5-5": 360}, agent_model_params={"haiku": 100}),
            row("C", 2, delivered_worker_reports=28)]
    cond = {"dry": False, "model": "sonnet", "workers": 30, "rounds": 3}
    (tmp_path / "metrics.json").write_text(json.dumps({"conditions": cond, "runs": runs}))
    text = write_report(tmp_path).read_text()
    apart = text.split("## Runs to read apart\n\n", 1)[1].split("\n\n", 2)[1].splitlines()
    assert apart == ["- C-1: subagent messages on another model than sonnet: claude-haiku-5-5 360 of 360; the lead's "
                     "Agent calls passed model: haiku ×100",
                     "- C-2: 28 delivered worker reports of 90 requested (workers × rounds)"]
    assert "| C benchbook | 2 |" in text  # not excluded
