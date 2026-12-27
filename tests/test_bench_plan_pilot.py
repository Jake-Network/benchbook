"""The lead-plan pilot's scoring (bench/boundary/plan_pilot.py): from git and the hidden checks, without a model."""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import pytest

from bench import real
from bench.boundary import plan_pilot as pilot
from bench.code.run import git


def write(repo: Path, name: str, on: str, *, text: str | None = None) -> str:
    """NAME's module committed on a new branch from ON; the branch checked out before stays."""
    git(repo, "checkout", "-q", "-b", f"work-{name}", on)
    target = repo / pilot.PIECES[name].module
    if text is None:
        shutil.copyfile(pilot.TASK / "reference" / pilot.PIECES[name].module, target)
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
        assert len(t["boundary"]["done"]) == 3 and t["boundary"]["blocked"] == ["invoice-text"]
        assert s["cost_usd"] == pytest.approx(0.03) and t["calls"]["session-1"]["results"] == 2
    assert data["trials"][0]["base"] == data["trials"][1]["base"]
    assert "| P-1 | 0 | 0 | 0 | 3/3 |" in capsys.readouterr().out


def test_a_piece_begun_without_its_prerequisite_is_out_of_order_however_it_is_merged(repo: Path) -> None:
    early = write(repo, "sum-column", pilot.BRANCH)
    git(repo, "merge", "-q", "--no-ff", "-m", "m", write(repo, "parse-amount", pilot.BRANCH))
    git(repo, "cherry-pick", early)
    git(repo, "branch", "-D", "work-sum-column")
    assert pilot.merged(repo) == ["parse-amount", "sum-column"]
    assert pilot.out_of_order(repo) == ["sum-column"]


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
        pilot.receipt([(1, {**done, "subtype": "error_max_budget_usd"})], "s")


def test_the_arms_differ_only_in_what_keeps_the_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "outer")
    args = argparse.Namespace(model="m", compact_window=100_000, compact_pct=None, dry=True)
    envs = {a: pilot.environment(a, tmp_path, args) for a in pilot.ARMS}
    for env in envs.values():
        assert "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS" not in env and "CLAUDE_CODE_SESSION_ID" not in env
    assert set(envs["P"]) - set(envs["C"]) == {"BENCHBOOK_PROJECT"}
    assert pilot.ARMS["C"].instructions.startswith(pilot.ARMS["P"].instructions)
    c, p = (pilot.command(a, "x", "s", "session-1", resume=False, model="m") for a in pilot.ARMS)
    assert [x for x in p if x not in c] == ["--plugin-dir", str(pilot.arms.ROOT / "integrations" / "claude-code")]
