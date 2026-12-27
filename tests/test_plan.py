"""The lead's plan (code/plan.py): the pieces it hands to subagents and what the ledger says became of them."""
from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import psycopg
import pytest

from benchbook import Ledger
from benchbook.code import plan
from benchbook.errors import BenchbookError, PermissionDenied, ValidationFailed
from benchbook.packs import load_pack
from tests.conftest import make_project
from tests.test_code_brief import _verify, attempt, git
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


# ---------------------------------------------------------------------------------------------- what became of a piece

PLAN = "a: goal of a\nb: goal of b | after: a\nc: goal of c"
FAILED = [["tests/test_expiry.py::test_expiry", "AssertionError"]]


class World:
    """A planned project with a checkout. Pieces' commits are made on branches, as subagents make them."""

    def __init__(self, db_url: str, project: str, repo: Path) -> None:
        self.db_url, self.project, self.repo = db_url, project, repo
        self.lead = agent(db_url, project)
        self.impl = agent(db_url, project, "impl-a", "worker")
        self.rerun = agent(db_url, project, "verifier", "harness")
        add(self.lead, PLAN)

    def commit(self, name: str) -> str:
        """A commit of its own on a branch of main."""
        git(self.repo, "checkout", "-qb", f"work-{name}", "main")
        (self.repo / f"{name}.py").write_text(name)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", name)
        sha = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "main")
        return sha

    def merge(self, sha: str) -> None:
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge", sha)

    def event(self, piece: str, event: str, who: str = "s1", minutes: int = 0, **detail: Any) -> None:
        with self.lead._conn() as conn:
            task = plan.open_cards(conn, self.project)[piece]
            self.lead._event(conn, task.id, event, {"agent": who, **detail})
        self.age("task_events", "id = (SELECT max(id) FROM benchbook.task_events)", minutes)

    def age(self, table: str, where: str, minutes: int) -> None:
        with psycopg.connect(self.db_url) as c:
            c.execute(f"ALTER TABLE benchbook.{table} DISABLE TRIGGER USER")  # history is append-only
            c.execute(f"UPDATE benchbook.{table} SET created_at = created_at - make_interval(mins => %s)"  # type: ignore[arg-type]
                      f" WHERE {where}", (minutes,))
            c.execute(f"ALTER TABLE benchbook.{table} ENABLE TRIGGER USER")

    def report(self, piece: str, sha: str) -> Any:
        return self.impl.propose_claim("completion", f"{piece} done at {sha}",
                                       payload={"piece": piece, "commit": sha}).id

    def ran(self, piece: str, sha: str, ok: bool = True) -> Any:
        """A report and its re-run, which decides nothing."""
        c = self.report(piece, sha)
        r = attempt(self.rerun, piece, status="ok" if ok else "fail", sha=sha, failed=None if ok else FAILED)
        self.rerun.link(r.experiment_id, "supports" if ok else "refutes", c)
        return c

    def see(self, piece: str, repo: bool = True) -> tuple[str, str]:
        b = plan.board(self.lead, self.repo if repo else None)
        i = next(i for i in b.items if i.piece == piece)
        return i.state, i.note


@pytest.fixture
def world(db_url: str, code: str, tmp_path: Path) -> World:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git(repo, "config", k, v)
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    return World(db_url, code, repo)


def test_nothing_started_is_ready_or_blocked(world: World) -> None:
    assert [world.see(p) for p in "abc"] == [("ready", ""), ("blocked", "after a"), ("ready", "")]


def test_running_until_the_same_subagent_ends(world: World) -> None:
    world.event("a", "launched", minutes=12)
    assert world.see("a") == ("running", "12m")
    world.event("a", "ended", "another", commit=None)  # paired by id, not by order
    assert world.see("a") == ("running", "12m")
    world.event("a", "ended", commit=None)
    assert world.see("a") == ("needs you", "subagent ended without DONE")


def test_an_end_recorded_before_its_start_still_ends_it(world: World) -> None:
    """A foreground subagent's SubagentStop comes before the PostToolUse that names its launch."""
    world.event("a", "ended", commit=None)
    world.event("a", "launched")
    assert world.see("a") == ("needs you", "subagent ended without DONE")


def test_a_subagent_that_never_ends_needs_the_lead(world: World) -> None:
    world.event("a", "launched", minutes=121)
    assert world.see("a") == ("needs you", "subagent has not ended for 2h")
    world.event("a", "launched", "s2")
    assert world.see("a") == ("running", "0m, attempt 2")
    world.event("a", "ended", "s2", commit=None)  # the first one, lost, is no longer what the lead waits for
    assert world.see("a") == ("needs you", "subagent ended without DONE, attempt 2")


def test_checking_until_the_re_run_reports(world: World) -> None:
    sha = world.commit("a")
    world.event("a", "launched", minutes=40)
    world.event("a", "ended", commit=sha[:12])
    assert world.see("a") == ("checking", f"re-run of {sha[:7]}, 0m")
    world.report("a", sha)
    assert world.see("a") == ("checking", f"re-run of {sha[:7]}, 0m")
    world.age("claims", f"payload ->> 'commit' = '{sha}'", 31)
    state, note = world.see("a")
    assert state == "needs you" and note.startswith(f"no re-run result of {sha[:7]} for 31m")


def test_a_re_run_that_never_reports_needs_the_lead(world: World) -> None:
    world.event("a", "launched", minutes=50)
    world.event("a", "ended", minutes=31, commit="a" * 40)
    state, note = world.see("a")
    assert state == "needs you" and note.startswith("no re-run result of aaaaaaa for 31m")


def test_a_failed_re_run_needs_the_lead_until_the_next_try(world: World) -> None:
    first, second = world.commit("a"), world.commit("a2")
    world.event("a", "launched")
    world.event("a", "ended", commit=first)
    world.ran("a", first, ok=False)
    state, note = world.see("a")
    assert state == "needs you" and note.startswith(f"re-run of {first[:7]} failed (unit:") and "test_expiry" in note
    world.event("a", "launched", "s2")
    assert world.see("a") == ("running", "0m, attempt 2")
    # the new commit's re-run is not in yet: the old failure is not the piece's state any more
    world.event("a", "ended", "s2", commit=second)
    assert world.see("a") == ("checking", f"re-run of {second[:7]}, 0m, attempt 2")


def test_an_undecided_pass_needs_the_lead_and_a_merge_settles_it(world: World) -> None:
    sha = world.commit("a")
    world.ran("a", sha)
    state, note = world.see("a")
    assert state == "needs you" and "passed, not decided" in note
    world.merge(sha)
    assert world.see("a") == ("merged", "")


def test_verified_is_to_merge_then_merged(world: World) -> None:
    sha = world.commit("a")
    _verify(world.db_url, world.project, "a", sha)
    assert world.see("a") == ("to merge", f"verified at {sha[:7]}")
    assert world.see("a", repo=False)[0] == "to merge"
    world.merge(sha)
    assert world.see("a") == ("merged", "")


def test_a_cherry_pick_counts_as_merged(world: World) -> None:
    sha = world.commit("a")
    _verify(world.db_url, world.project, "a", sha)
    git(world.repo, "commit", "-q", "--allow-empty", "-m", "moved on")
    git(world.repo, "cherry-pick", sha)
    assert world.see("a") == ("merged", "")


def test_a_follow_up_of_a_merged_piece_shows_again(world: World) -> None:
    sha, more = world.commit("a"), world.commit("a2")
    _verify(world.db_url, world.project, "a", sha)
    world.merge(sha)
    world.event("a", "ended", commit=more)
    assert world.see("a")[0] == "checking"


def test_a_retracted_report_needs_the_lead(world: World) -> None:
    sha = world.commit("a")
    world.event("a", "ended", commit=sha)
    agent(world.db_url, world.project, "human", "human").decide(world.report("a", sha), "retracted", "human", "wrong")
    assert world.see("a") == ("needs you", "its report was retracted")


def test_what_opens_a_later_piece(world: World) -> None:
    """A prerequisite counts when verified or merged; one that is verified only is not in the checkout yet."""
    sha = world.commit("a")
    world.ran("a", sha, ok=False)
    assert world.see("b") == ("blocked", "after a")
    world.merge(sha)  # a lead that merges against the verdict must not block the rest of its plan
    assert world.see("b") == ("ready", "") and world.see("a")[0] == "needs you"


def test_a_verified_prerequisite_is_merged_first(world: World) -> None:
    sha = world.commit("a")
    _verify(world.db_url, world.project, "a", sha)
    assert world.see("b") == ("ready", "merge a first, or branch from it")
    world.merge(sha)
    assert world.see("b") == ("ready", "")


def test_a_changed_card_keeps_its_history(world: World) -> None:
    world.event("a", "launched")
    add(world.lead, "a: another goal")
    assert world.see("a")[0] == "running"


def test_the_plan_agrees_with_status(world: World) -> None:
    from benchbook.code import status

    shas = {p: world.commit(p) for p in "abc"}
    _verify(world.db_url, world.project, "a", shas["a"])
    world.ran("b", shas["b"], ok=False)
    world.ran("c", shas["c"])
    states = {r["piece"]: r["state"] for r in status.pieces(world.lead)}
    assert states == {"a": "verified", "b": "rerun_mismatch", "c": "rerun_undecided"}
    assert [world.see(p)[0] for p in "abc"] == ["to merge", "needs you", "needs you"]
    world.merge(shas["c"])
    assert status.merged_undecided(world.lead, world.repo) == {"rerun_undecided": 1}
    assert world.see("c")[0] == "merged"


def test_the_listing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    sha = world.commit("c")
    _verify(world.db_url, world.project, "c", sha)
    world.event("a", "ended", commit=None)
    text = plan.render(plan.board(world.lead, world.repo)).splitlines()
    assert text[0] == "plan: 3 open, 1 needs you"
    assert [line.split("  ")[0].strip() for line in text[1:]] == ["needs you", "to merge", "blocked"]
    world.merge(sha)
    plan.cancel(world.lead, ["b"], "not needed")
    b = plan.board(world.lead, world.repo, everything=True)
    assert plan.render(b).splitlines()[0] == "plan: 1 open, 1 needs you, 1 merged, 1 cancelled"
    assert len(plan.render(b).splitlines()) == 2 and "not needed" in plan.render(b, everything=True)
    assert "merges are not known" in plan.render(plan.board(world.lead, None))
    monkeypatch.chdir(world.repo)
    rc, out = cli(world.project, "plan")
    assert rc == 0 and out["open"] == 1 and out["merged"] == 1 and out["pieces"][0]["state"] == "needs you"
    rc, out = cli(world.project, "plan", "--all")
    assert [p["state"] for p in out["pieces"]] == ["needs you", "merged", "cancelled"]


def test_an_empty_plan_says_how_to_start_one(db_url: str, code: str) -> None:
    assert plan.render(plan.board(agent(db_url, code), None)).startswith("plan: empty (benchbook plan add")
