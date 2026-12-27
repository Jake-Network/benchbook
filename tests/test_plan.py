"""The lead's plan (code/plan.py): the pieces it hands to subagents and what the ledger says became of them."""
from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from benchbook import Ledger
from benchbook.code import plan
from benchbook.errors import BenchbookError, PermissionDenied, ValidationFailed
from benchbook.packs import load_pack
from tests.conftest import make_project
from tests.writer import token_ledger

TEXT = """auth-refresh: Renew tokens before they expire | paths: src/auth/*, src/token.py
  Renew 60 seconds before expiry. When a renewal fails, keep the token and raise.

  Tests: tests/auth/test_refresh.py
auth-ui: Connect the login page | after: auth-refresh
search-index: Add a | b search
"""


@pytest.fixture
def code(db_url: str) -> str:
    d = load_pack("code").project_defaults
    return make_project(db_url, metric=d["metric"], direction=d["direction"], pack="code",
                        settings=dict(d["settings"]))


def agent(db_url: str, project: str, name: str = "lead", role: str = "orchestrator") -> Ledger:
    return Ledger.open(project=project, agent=name, role=role, database_url=db_url)


def add(lg: Ledger, text: str) -> list[str]:
    return [a.change for a in plan.add(lg, plan.parse(text))]


def names(lg: Ledger) -> list[str]:
    with lg._conn() as conn:
        return list(plan.open_cards(conn, lg.project_id))


# ---------------------------------------------------------------------------------------------- writing the plan

def test_parse_reads_goal_paths_order_and_conditions() -> None:
    a, b, c = plan.parse(TEXT)
    assert (a.piece, a.goal, a.paths, a.after) == (
        "auth-refresh", "Renew tokens before they expire", ["src/auth/*", "src/token.py"], [])
    assert a.detail == ("Renew 60 seconds before expiry. When a renewal fails, keep the token and raise.\n\n"
                        "Tests: tests/auth/test_refresh.py")
    assert (b.after, b.paths, b.detail) == (["auth-refresh"], [], "")
    assert c.goal == "Add a | b search"  # only paths: and after: are fields
    assert plan.parse("fix:a: goal")[0].piece == "fix:a"


@pytest.mark.parametrize(("text", "problem"), [
    ("", "no pieces given"),
    ("  indented first", "line 1: indented text before any piece"),
    ("just words", "is not `name: goal`"),
    ("a: one\na: two", "a: named twice"),
    ("a,b: goal", "no comma"),
    ("a: goal | after: b | after: c", "after is given twice"),
    ("a: paths: x", "no goal"),
    ("a: " + "x" * 301, "over 300 characters"),
])
def test_parse_refuses(text: str, problem: str) -> None:
    with pytest.raises(ValidationFailed) as e:
        plan.parse(text)
    assert problem in str(e.value)


def test_parse_reports_every_problem_at_once() -> None:
    with pytest.raises(ValidationFailed) as e:
        plan.parse("nonsense\nok: goal\nbad,name: goal")
    assert len(e.value.problems) == 2


def test_add_keeps_replaces_and_orders(db_url: str, code: str) -> None:
    lead = agent(db_url, code)
    assert add(lead, TEXT) == ["added"] * 3
    assert add(lead, TEXT) == ["unchanged"] * 3
    before = plan.show(lead, "auth-refresh")["task"]
    assert add(lead, "auth-refresh: Renew tokens early") == ["changed"]
    now = plan.show(lead, "auth-refresh")
    assert now["task"] != before and now["goal"] == "Renew tokens early" and now["detail"] == ""
    assert names(lead) == ["auth-refresh", "auth-ui", "search-index"]  # a changed card keeps its place
    assert lead.get_task(before).status == "cancelled"


@pytest.mark.parametrize(("text", "problem"), [
    ("x: goal | after: nowhere", "x: after nowhere, which is not in the plan"),
    ("x: goal | after: x", "cycle: x -> x"),
    ("x: goal | after: y\ny: goal | after: z\nz: goal | after: x", "after makes a cycle"),
    ("auth-refresh: goal | after: auth-ui", "after makes a cycle"),  # with a card already in the plan
])
def test_add_refuses_an_order_nobody_can_follow(db_url: str, code: str, text: str, problem: str) -> None:
    lead = agent(db_url, code)
    add(lead, TEXT)
    with pytest.raises(ValidationFailed) as e:
        add(lead, "fine: goal\n" + text)
    assert problem in str(e.value)
    assert names(lead) == ["auth-refresh", "auth-ui", "search-index"]  # nothing of it was written


def test_after_may_name_a_later_line_and_a_long_chain(db_url: str, code: str) -> None:
    lead = agent(db_url, code)
    assert add(lead, "b: goal | after: a\na: goal") == ["added"] * 2
    plan._check_order({str(i): plan.Card(str(i), "g", after=[str(i + 1)] if i < 3000 else [])
                       for i in range(3001)}, [])


def test_cancel(db_url: str, code: str) -> None:
    lead = agent(db_url, code)
    add(lead, TEXT)
    with pytest.raises(ValidationFailed, match="auth-ui comes after it"):
        plan.cancel(lead, ["auth-refresh"])
    with pytest.raises(ValidationFailed, match="nowhere: not in the plan"):
        plan.cancel(lead, ["search-index", "nowhere"])
    assert len(names(lead)) == 3
    assert [t.status for t in plan.cancel(lead, ["auth-refresh", "auth-ui"], "dropped")] == ["cancelled"] * 2
    assert names(lead) == ["search-index"]


def test_only_a_lead_changes_the_plan(db_url: str, code: str) -> None:
    lead, worker = agent(db_url, code), agent(db_url, code, "impl", "worker")
    add(lead, TEXT)
    for change in (lambda: add(worker, "x: goal"), lambda: plan.cancel(worker, ["search-index"])):
        with pytest.raises(PermissionDenied):
            change()
    assert plan.show(worker, "auth-ui")["after"] == ["auth-refresh"]  # anyone reads it


def test_a_worker_never_gets_a_card(db_url: str, code: str) -> None:
    lead, worker = agent(db_url, code), agent(db_url, code, "impl", "worker")
    add(lead, TEXT)
    assert worker.next_task() is None and worker.next_task(tags=["plan"]) is None
    with pytest.raises(BenchbookError):
        worker.claim_task(plan.show(lead, "search-index")["task"])
    assert lead.sql_internal("SELECT count(*) AS n FROM benchbook.v_open_tasks WHERE project_id = %s",
                             (code,))[0]["n"] == 0


def test_a_card_is_no_started_piece(db_url: str, code: str, tmp_path: Path) -> None:
    from benchbook.code import pieces

    lead = agent(db_url, code)
    add(lead, TEXT)
    assert pieces.held(lead) == []
    assert lead.brief(tags=["file:src/auth/"]).count("auth-refresh") <= 1  # at most the plan's own line


def test_a_token_lead_adds_changes_and_cancels(db_url: str, code: str) -> None:
    lead = token_ledger(db_url, code, "lead", "orchestrator")
    assert add(lead, TEXT) == ["added"] * 3
    assert add(lead, "search-index: Another goal") == ["changed"]
    plan.cancel(lead, ["search-index"])
    assert names(lead) == ["auth-refresh", "auth-ui"]
    with pytest.raises(PermissionDenied):
        add(token_ledger(db_url, code, "impl", "worker"), "x: goal")


def test_concurrent_adds_leave_one_card(db_url: str, code: str) -> None:
    leads = [agent(db_url, code, f"lead-{i}") for i in range(4)]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda lg: add(lg, f"same: goal of {lg.agent}"), leads))
    rows = leads[0].sql_internal("SELECT status FROM benchbook.tasks WHERE project_id = %s", (code,))
    assert sorted(r["status"] for r in rows) == ["cancelled"] * 3 + ["open"]


def test_other_packs_have_no_plan(lead: Ledger) -> None:
    with pytest.raises(BenchbookError, match="needs the code pack"):
        add(lead, "x: goal")


def cli(project: str, *args: str, stdin: str = "", agent_: str = "lead") -> Any:
    p = subprocess.run([sys.executable, "-m", "benchbook", "--json", "--project", project, "--agent", agent_, *args],
                       input=stdin, capture_output=True, text=True, timeout=60)
    return p.returncode, json.loads(p.stdout)


def test_cli_adds_shows_and_cancels(db_url: str, code: str) -> None:
    agent(db_url, code)
    rc, out = cli(code, "plan", "add", stdin=TEXT)
    assert rc == 0 and [p["change"] for p in out["pieces"]] == ["added"] * 3
    rc, out = cli(code, "plan", "show", "auth-refresh")
    assert rc == 0 and out["paths"] == ["src/auth/*", "src/token.py"] and "60 seconds" in out["detail"]
    rc, out = cli(code, "plan", "add", stdin="x: goal | after: nowhere")
    assert rc == 1 and out["problems"] == ["x: after nowhere, which is not in the plan"]
    rc, out = cli(code, "plan", "cancel", "auth-ui", "auth-refresh")
    assert rc == 0 and len(out["cancelled"]) == 2
