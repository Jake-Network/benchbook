"""The lead-plan pilot's scoring (bench/boundary/plan_pilot.py): from git and the hidden checks, without a model."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from bench import real
from bench.boundary import plan_pilot as pilot
from bench.code.run import git


def write(repo: Path, name: str, on: str, *, text: str | None = None,
          task: pilot.Task = pilot.SMALL) -> str:
    """NAME's module committed on a new branch from ON; the branch checked out before stays."""
    git(repo, "checkout", "-q", "-b", f"work-{name}", on)
    target = repo / task.pieces[name].module
    if text is None:
        shutil.copyfile(task.folder / "reference" / task.pieces[name].module, target)
    else:
        target.write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", name)
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", pilot.BRANCH)
    return sha


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    pilot.checkout(tmp_path / "work")
    return tmp_path / "work"


def test_a_dry_run_scores_the_reference_solution(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pilot.main(["--dry", "--out", str(tmp_path / "out")])
    data = json.loads((tmp_path / "out" / "metrics.json").read_text())
    assert [t["arm"] for t in data["trials"]] == ["C", "P"]
    for t in data["trials"]:
        s = t["scores"]
        assert (s["missing"], s["out_of_order"], s["wrong"], s["state_correct"]) == ([], [], {}, 3)
        [b] = t["boundaries"]
        assert len(b["expected"]["done"]) == 3 and b["expected"]["blocked"] == ["invoice-text"]
        assert s["cost_usd"] == pytest.approx(0.03) and t["calls"]["session-1"]["results"] == 2
    assert data["trials"][0]["base"] == data["trials"][1]["base"]
    assert "| P-1 | 0 | 0 | 0 | 3/3 |" in capsys.readouterr().out


def test_a_dry_run_of_the_hard_task(tmp_path: Path) -> None:
    pilot.main(["--dry", "--task", "hard", "--arms", "P", "--out", str(tmp_path / "out")])
    [t] = json.loads((tmp_path / "out" / "metrics.json").read_text())["trials"]
    s = t["scores"]
    assert (s["missing"], s["out_of_order"], s["wrong"], s["state_correct"], s["state_asked"]) == ([], [], {}, 8, 8)
    first, second = (b["expected"] for b in t["boundaries"])
    assert first["done"] == ["money", "catalog", "regions"] and first["started"] == ["lines"]
    assert first["startable"] == ["lines", "coupons", "shipping"] and "loyalty" not in first["remaining"]
    assert second["startable"] == ["order", "stock"] and "loyalty" in second["remaining"]


def test_one_fault_counts_once_in_the_hard_task(tmp_path: Path) -> None:
    """A piece's checks run beside the reference's other modules, not beside the ones it was merged with."""
    repo, task = tmp_path / "work", pilot.HARD
    pilot.checkout(repo, task)
    for name in ("money", "catalog", "regions"):
        text = None if name != "money" else "def parse_money(text):\n    return 0\n"
        git(repo, "merge", "-q", "--no-ff", "-m", "m", write(repo, name, pilot.BRANCH, text=text, task=task))
    git(repo, "merge", "-q", "--no-ff", "-m", "m", write(repo, "coupons", pilot.BRANCH, task=task))
    assert list(pilot.failing(repo, task)) == ["money"]


def test_the_piece_of_a_launch() -> None:
    def launch(i: int, about: str, prompt: str) -> dict[str, object]:
        return {"type": "tool_use", "id": str(i), "name": "Agent", "input": {"description": about, "prompt": prompt}}

    calls = [launch(1, "Build it", "piece: order\nUse shop/lines.py."), launch(2, "Implement stock piece", "..."),
             launch(3, "Next one", "Write shop/refund.py, which calls shop/regions.py."), launch(4, "Look around", "?")]
    events = [(1, {"type": "assistant", "message": {"content": calls}})]
    assert pilot.launched(events, pilot.HARD) == ["order", "stock", "refund"]

    def answer(i: int, error: bool) -> tuple[int, dict[str, object]]:
        return 2, {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": str(i), "is_error": error, "content": "..."}]}}

    worked = (2, {"type": "assistant", "parent_tool_use_id": "2", "message": {"content": []}})
    # the first was refused; the second started and failed
    assert pilot.launched([*events, worked, answer(1, True), answer(2, True), answer(3, False)], pilot.HARD) == [
        "stock", "refund"]
    used = pilot.worked([*events, worked, answer(1, True), answer(2, True)])
    assert (used["agents"], used["agents_with_piece"]) == (3, 0)


@pytest.mark.parametrize("merges", [3, 2])
def test_a_session_is_cut_off_while_a_subagent_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                     merges: int) -> None:
    repo, task = tmp_path / "work", pilot.HARD
    pilot.checkout(repo, task)
    for name in ("money", "catalog", "regions")[:merges]:
        git(repo, "merge", "-q", "--no-ff", "-m", "m", write(repo, name, pilot.BRANCH, task=task))
    script = ("import json, signal, sys, time\n"
              "def end(*_):\n    print(json.dumps({'type': 'result', 'subtype': 'success'}), flush=True)\n"
              "    sys.exit(143)\n"
              "signal.signal(signal.SIGTERM, end)\n"
              "start = {'subtype': 'task_started', 'task_type': 'local_agent'}\n"
              "print(json.dumps({**start, 'task_id': 'a'}), flush=True)\n"
              "print(json.dumps({'subtype': 'task_notification', 'task_id': 'a'}), flush=True)\n"
              "print(json.dumps({**start, 'task_id': 'b'}), flush=True)\n"
              "time.sleep(3)\n")
    monkeypatch.setattr(pilot, "CUT_AFTER", 0.3)
    prepared = real.PreparedRun(repo, [sys.executable, "-c", script], dict(os.environ), None, None, "s")
    pilot.cut_off(task, 1)(prepared, tmp_path, 1)
    assert json.loads((tmp_path / "cut.json").read_text())["cut"] is (merges == 3)
    ends = [e for _, e in real._read_stream(tmp_path) if e.get("type") == "result"]
    assert len(ends) == (merges == 3)  # the receipt of a session that is cut off is read too


def test_the_cost_of_a_cut_session_is_worked_out_from_its_transcripts(tmp_path: Path) -> None:
    """The usage and the USD of a session that was cut off and did write its receipt (Claude Code 2.1.358)."""
    def message(i: str, model: str = "claude-sonnet-5-6", **usage: object) -> str:
        return json.dumps({"message": {"id": i, "role": "assistant", "model": model, "usage": usage}}) + "\n"

    whole = message("m2", input_tokens=6, output_tokens=224, cache_read_input_tokens=8162,
                    cache_creation={"ephemeral_5m_input_tokens": 6078, "ephemeral_1h_input_tokens": 8719})
    for call, text in (("state-1", message("m1", input_tokens=9)),
                       ("session-2", message("m1", input_tokens=9) + whole + whole + message("m3", "<synthetic>"))):
        (tmp_path / call / "transcripts" / "subagents").mkdir(parents=True)
        (tmp_path / call / "transcripts" / "subagents" / "agent-a.jsonl").write_text(text)
    usd, tokens = pilot.from_transcripts(tmp_path / "session-2", tmp_path / "state-1")
    assert usd == pytest.approx(0.0531392) and tokens == 6 + 224 + 8162 + 6078 + 8719
    text = message("m1", "claude-haiku-5-5", input_tokens=10, output_tokens=330, cache_read_input_tokens=66853,
                   cache_creation={"ephemeral_5m_input_tokens": 13672, "ephemeral_1h_input_tokens": 9673})
    (tmp_path / "state-1" / "transcripts" / "subagents" / "agent-a.jsonl").write_text(text)
    assert pilot.from_transcripts(tmp_path / "state-1")[0] == pytest.approx(0.00447813)


def test_a_piece_begun_without_its_prerequisite_is_out_of_order_however_it_is_merged(repo: Path) -> None:
    early = write(repo, "sum-column", pilot.BRANCH)
    git(repo, "merge", "-q", "--no-ff", "-m", "m", write(repo, "parse-amount", pilot.BRANCH))
    git(repo, "cherry-pick", early)
    git(repo, "branch", "-D", "work-sum-column")
    assert pilot.merged(repo) == ["parse-amount", "sum-column"]
    assert pilot.out_of_order(repo) == ["sum-column"]


def test_a_module_a_merge_adds_is_read_too(repo: Path) -> None:
    """External review of PR #85: a module first written in a merge commit was in no commit that was read."""
    git(repo, "merge", "-q", "--no-ff", "--no-commit", write(repo, "discounts", pilot.BRANCH))
    module = pilot.SMALL.pieces["sum-column"].module
    shutil.copyfile(pilot.SMALL.folder / "reference" / module, repo / module)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "merge and more")
    assert pilot.out_of_order(repo) == ["sum-column"]


@pytest.mark.parametrize("argv", [["--total-budget-usd", "nan"], ["--total-budget-usd", "inf"],
                                  ["--total-budget-usd", "4", "--session-cap-usd", "nan"],
                                  ["--total-budget-usd", "4", "--session-cap-usd", "0"],
                                  ["--total-budget-usd", "4", "--task", "hard", "--model", "claude-sonnet-5-5"]])
def test_what_cannot_be_paid_for_or_priced_is_refused_before_a_call(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> None:
    monkeypatch.setattr(real, "pin_claude", lambda args: pytest.fail("went on to run"))
    with pytest.raises(SystemExit) as e:
        pilot.main(["--execute", "--out", str(tmp_path / "out"), *argv])
    assert e.value.code == 2 and not (tmp_path / "out").exists()


def test_each_task_has_a_model_whose_cut_sessions_can_be_priced(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = []
    monkeypatch.setattr(real, "pin_claude", lambda args: None)
    monkeypatch.setattr(pilot, "trial", lambda batch, arm, n: ran.append(batch.args.model))
    for task in ("small", "hard"):
        pilot.main(["--execute", "--task", task, "--arms", "C", "--total-budget-usd", "4", "--out",
                    str(tmp_path / task)])
    assert ran == ["claude-sonnet-5-5", "claude-sonnet-5-6"] and ran[1] in pilot.PRICES


@pytest.mark.parametrize(("subtype", "kept"), [("error_max_budget_usd", True), ("error_max_turns", True),
                                               ("error_during_execution", False)])
def test_a_session_that_ends_at_its_limit_is_a_result(tmp_path: Path, subtype: str, kept: bool) -> None:
    """The pre-registration scores it as it stands; the last session's exit status 1 stopped the batch."""
    script = f"import json, sys\nprint(json.dumps({{'type': 'result', 'subtype': '{subtype}'}}))\nsys.exit(1)"
    prepared = real.PreparedRun(tmp_path, [sys.executable, "-c", script], dict(os.environ), None, None, "s")
    if kept:
        pilot.capture(prepared, tmp_path, 1)
        assert pilot.limited(tmp_path)
    else:
        with pytest.raises(real.BenchRunError):
            pilot.capture(prepared, tmp_path, 1)


def test_a_piece_begun_on_its_prerequisites_branch_is_in_order(repo: Path) -> None:
    write(repo, "parse-amount", pilot.BRANCH)
    git(repo, "merge", "-q", "--no-ff", "-m", "m", write(repo, "sum-column", "work-parse-amount"))
    assert pilot.out_of_order(repo) == []


def test_a_wrong_piece_and_the_missing_ones_are_counted(repo: Path) -> None:
    git(repo, "merge", "-q", "--no-ff", "-m", "m",
        write(repo, "discounts", pilot.BRANCH, text="def discount(cents, code):\n    return cents // 10\n"))
    assert list(pilot.failing(repo)) == ["discounts"]
    assert pilot.state(repo)["blocked"] == ["invoice-total", "invoice-text", "sum-column"]


def test_answers_are_exact_sets() -> None:
    want = {"done": ["a", "b"], "remaining": ["c"], "blocked": []}
    assert pilot.answered(want, {"done": ["b", "`a`"], "remaining": ["c", "d"], "blocked": []}) == {
        "done": True, "remaining": False, "blocked": True}
    assert pilot.answered(want, None) == {"done": False, "remaining": False, "blocked": False}


def test_a_receipt_adds_up_the_results_and_the_plans_use() -> None:
    def usage(cost: float) -> dict[str, dict[str, float]]:
        return {"m": {"inputTokens": 1, "outputTokens": 1, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0,
                      "costUSD": cost}}

    def use(i: str, name: str, **given: str) -> dict[str, object]:
        return {"type": "tool_use", "id": i, "name": name, "input": given}

    message = {"id": "m1", "usage": {"input_tokens": 7, "output_tokens": 1}, "content": [
        use("1", "Bash", command="benchbook --agent lead plan add <<'EOF'\na: b\nEOF"),
        use("2", "Bash", command="benchbook plan"), use("3", "Agent", prompt="piece: a\nDo it."),
        use("4", "Agent", prompt="Look at piece: a in passing.")]}
    done = {"type": "result", "session_id": "s", "subtype": "success", "is_error": False, "modelUsage": usage(0.3)}
    events = [{"type": "assistant", "message": message}, {"type": "assistant", "message": message},
              {**done, "model_usage_since_last_result": usage(0.1)},
              {**done, "model_usage_since_last_result": usage(0.2)}]
    r = pilot.receipt(list(enumerate(events)), "s")
    assert r["cost_usd"] == pytest.approx(0.3) and (r["lead_calls"], r["lead_context_max"]) == (1, 7)
    assert (r["plan_add"], r["plan_read"], r["agents"], r["agents_with_piece"]) == (1, 1, 2, 1)
    with pytest.raises(real.BenchRunError):
        pilot.receipt([(1, {**done, "subtype": "error_during_execution"})], "s")
    with pytest.raises(real.BenchRunError, match="429"):  # an API error ends as a success
        pilot.receipt([(1, {**done, "model_usage_since_last_result": usage(0.1), "is_error": True,
                            "api_error_status": 429})], "s")


def test_the_arms_differ_only_in_what_keeps_the_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "outer")
    args = argparse.Namespace(model="m", compact_window=100_000, compact_pct=None, dry=True)
    envs = {a: pilot.environment(a, tmp_path, args) for a in pilot.ARMS}
    for env in envs.values():
        assert "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS" not in env and "CLAUDE_CODE_SESSION_ID" not in env
    assert set(envs["P"]) - set(envs["C"]) == {"BENCHBOOK_PROJECT"}
    assert pilot.ARMS["C"].instructions.startswith(pilot.ARMS["P"].instructions)
    c, p = (pilot.command(a, "x", "s", cap=1, resume=False, model="m") for a in pilot.ARMS)
    assert [x for x in p if x not in c] == ["--plugin-dir", str(pilot.arms.ROOT / "integrations" / "claude-code")]
