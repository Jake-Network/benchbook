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
from benchbook.core import lookup
from benchbook.errors import BenchbookError, PermissionDenied, ValidationFailed
from benchbook.hooks import plan_events, spooler
from benchbook.packs import load_pack
from tests.conftest import CONFIG, make_project, make_repo, piece
from tests.test_boundary_hooks import context, env, fixture, run  # noqa: F401 - env is a fixture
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
    ("a: | after: b", "no goal"),
    ("a: goal | after b", "is not a field"),
    ("a: goal | path: x.py", "is not a field"),
    ("a: goal | paths: x.py | after b", "is not a field"),
])
def test_parse_refuses(text: str, problem: str) -> None:
    with pytest.raises(ValidationFailed) as e:
        plan.parse(text)
    assert problem in str(e.value)


@pytest.mark.parametrize("line", ["a: goal| after: b", "a: goal |After: b", "a: goal | AFTER : b"])
def test_a_slip_in_a_field_does_not_lose_the_order(line: str) -> None:
    """Review of the plan: each of these was a card without `after`, listed as ready."""
    [card] = plan.parse(line)
    assert (card.goal, card.after) == ("goal", ["b"])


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


def test_a_card_is_no_started_piece(db_url: str, code: str) -> None:
    from benchbook.code import pieces

    lead = agent(db_url, code)
    add(lead, TEXT)
    assert pieces.held(lead) == []
    assert "Occupied paths (0 of 0 live pieces)" in lead.brief(tags=["file:src/auth/"])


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
    task = Ledger.open(project=code, agent="lead", role="orchestrator").get(out["task"])
    assert "in full: benchbook plan show auth-refresh" in lookup.render(task)  # a card's id is what the listing shows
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

    def word(self, sha: str, claim: Any, ok: bool = True) -> Any:
        """The lead's own check verify of a commit that is reported, as it records one."""
        begun = plan.begin(self.lead, "a", sha, True)
        run = self.lead.record_experiment({"piece": "a", "checks": ["unit"]}, {"checks_passed": int(ok),
                                          "checks_total": 1}, code_ref=sha, trace_ref=begun)
        self.lead.link(run.id, "supports" if ok else "refutes", claim)
        return run.id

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


def test_an_end_without_a_launch_is_not_the_leads(world: World) -> None:
    """A subagent's own subagent may have the piece's name in its prompt; the lead's hooks saw no launch of it."""
    world.event("a", "ended", "nested", commit=None)
    assert world.see("a") == ("ready", "")


def test_a_resumed_subagent_runs_again(world: World) -> None:
    world.event("a", "launched", minutes=300)
    world.event("a", "ended", minutes=290, commit=None)
    world.event("a", "resumed")
    assert world.see("a") == ("running", "0m")  # the same try, so no second attempt
    world.event("a", "ended", commit="a" * 40)
    assert world.see("a")[0] == "checking"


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


def test_a_squash_counts_as_merged_while_its_files_are_the_same(world: World) -> None:
    """Review of the plan: a squash of two commits has neither of them nor their patches."""
    git(world.repo, "checkout", "-qb", "two", "main")
    for n in ("1", "2"):
        (world.repo / "a.py").write_text(n)
        git(world.repo, "add", "-A")
        git(world.repo, "commit", "-qm", n)
    sha = git(world.repo, "rev-parse", "HEAD")
    git(world.repo, "checkout", "-q", "main")
    git(world.repo, "commit", "-q", "--allow-empty", "-m", "moved on")
    _verify(world.db_url, world.project, "a", sha)
    assert world.see("a")[0] == "to merge"
    git(world.repo, "merge", "-q", "--squash", "two")
    git(world.repo, "commit", "-qm", "a (#1)")
    assert world.see("a") == ("merged", "") and world.see("b") == ("ready", "")


@pytest.mark.parametrize("ended", [None, "f" * 40])
def test_what_the_lead_verifies_itself_replaces_a_subagents_end(world: World, ended: str | None) -> None:
    """Review of the plan: the subagent ended without DONE, or named a commit that is not there, and the lead verified
    the right one by hand. The piece stayed with the lead for good, merged or not."""
    sha = world.commit("a")
    world.event("a", "launched", minutes=5)
    world.event("a", "ended", minutes=2, commit=ended)
    assert world.see("a")[0] == ("checking" if ended else "needs you")
    _verify(world.db_url, world.project, "a", sha)
    assert world.see("a") == ("to merge", f"verified at {sha[:7]}")
    world.merge(sha)
    assert world.see("a") == ("merged", "")
    world.event("a", "launched", "s2")
    assert world.see("a") == ("running", "0m, attempt 2")


@pytest.mark.parametrize("event", ["launching", "launched"])
def test_what_the_lead_does_itself_ends_a_start_without_an_end(world: World, event: str) -> None:
    """Review of the plan: a refused Agent call, or a stopped subagent, ran on for two hours in a merged piece."""
    sha = world.commit("a")
    world.event("a", event, minutes=25, call="toolu_1")
    assert world.see("a")[0] == "running"
    claim = _verify(world.db_url, world.project, "a", sha)
    assert world.see("a")[0] == "running"  # someone else's report and re-run
    world.word(sha, claim)
    assert world.see("a") == ("to merge", f"verified at {sha[:7]}")
    world.merge(sha)
    assert world.see("a") == ("merged", "")


def test_a_late_re_run_of_the_last_try_does_not_stand_for_the_next(world: World) -> None:
    sha = world.commit("a")
    world.event("a", "launched", minutes=9)
    world.event("a", "ended", minutes=8, commit=sha[:12])
    world.event("a", "launched", "s2", minutes=5)
    _verify(world.db_url, world.project, "a", sha)  # the first try's, recorded after the second had started
    assert world.see("a") == ("running", "5m, attempt 2")
    world.event("a", "ended", "s2", minutes=1, commit=None)
    assert world.see("a") == ("needs you", "subagent ended without DONE, attempt 2")


@pytest.mark.parametrize("merged", [False, True])
def test_new_work_under_a_finished_name_is_refused(world: World, merged: bool) -> None:
    """Review of the plan: the new card took the old one's verdict, and the new work was gone from the plan."""
    sha = world.commit("a")
    _verify(world.db_url, world.project, "a", sha)
    if merged:
        world.merge(sha)
    said = "already merged" if merged else f"already verified at {sha[:7]}"
    for text in ("a: goal of a, and refunds", "a: goal of a\n  refunds too"):
        with pytest.raises(ValidationFailed, match=f"a: {said}.*another name"):
            plan.add(world.lead, plan.parse("new: goal\n" + text), world.repo)
    assert names(world.lead) == ["a", "b", "c"]
    assert plan.show(world.lead, "a")["goal"] == "goal of a"
    assert [x.change for x in plan.add(world.lead, plan.parse("a: goal of a | paths: a.py"), world.repo)] == ["changed"]
    plan.cancel(world.lead, ["b", "a"])
    with pytest.raises(ValidationFailed, match="another name"):  # nor by way of a cancel
        plan.add(world.lead, plan.parse("a: something else"), world.repo)
    assert [x.change for x in plan.add(world.lead, plan.parse("a: goal of a"), world.repo)] == ["added"]


# External review of PR #85: a piece's state is that of its last try, for what the card asks now.

@pytest.mark.parametrize("text", ["a: another goal", "a: goal of a\n  and refunds"])
@pytest.mark.parametrize("hidden_by", ["running", "checking", "ended"])
def test_finished_work_is_found_behind_a_later_try(world: World, text: str, hidden_by: str) -> None:
    """1: `running` hid the verdict from the check for new work, which then took it when the try had ended."""
    _verify(world.db_url, world.project, "a", sha := world.commit("a"))
    world.merge(sha)
    world.event("a", "launched")
    if hidden_by != "running":
        world.event("a", "ended", commit=None if hidden_by == "ended" else "e" * 40)
    with pytest.raises(ValidationFailed, match="another name"):
        plan.add(world.lead, plan.parse(text), world.repo)
    assert plan.show(world.lead, "a")["goal"] == "goal of a"


@pytest.mark.parametrize("text", ["a: another goal", "a: goal of a\n  and refunds"])
@pytest.mark.parametrize("known", [True, False])
def test_a_result_of_before_the_card_changed_is_not_the_new_works(world: World, text: str, known: bool) -> None:
    """1: the re-run under way when the requirements change is of the old ones. known: the subagent's start and end."""
    sha = world.commit("a")
    if known:
        world.event("a", "launched")
        world.event("a", "ended", commit=sha)
    claim = world.report("a", sha)
    assert world.see("a")[0] == "checking"
    assert add(world.lead, text) == ["changed"]
    run = attempt(world.rerun, "a", status="ok", sha=sha)
    world.rerun.link(run.experiment_id, "supports", claim)
    human = agent(world.db_url, world.project, "human", "human")
    for status in ("supported", "verified"):
        human.decide(claim, status, "human", "re-run passed", [run.experiment_id])
    state, note = world.see("a")
    assert (state, "before the card changed" in note) == (("needs you", True) if known else ("ready", False))
    assert world.see("b") == ("blocked", "after a")
    world.merge(sha)
    assert world.see("a")[0] == state and world.see("b")[0] == "blocked"
    world.word(sha, claim)  # the lead checks it against the card as it is now
    assert world.see("a") == ("merged", "") and world.see("b") == ("ready", "")


# Our own review of those fixes.

@pytest.mark.parametrize("how", ["cherry-pick", "squash"])
@pytest.mark.parametrize("ended", [True, False])
def test_a_follow_up_does_not_take_the_merged_work_back(world: World, how: str, ended: bool) -> None:
    _verify(world.db_url, world.project, "a", sha := world.commit("a"))
    (world.repo / "other.py").write_text("x")
    git(world.repo, "add", "-A")
    git(world.repo, "commit", "-qm", "other")
    git(world.repo, *(["cherry-pick", sha] if how == "cherry-pick" else ["merge", "-q", "--squash", sha]))
    if how == "squash":
        git(world.repo, "commit", "-qm", "squash")
    assert world.see("a")[0] == "merged" and world.see("b") == ("ready", "")
    world.event("a", "launched")
    if ended:
        world.event("a", "ended", commit=None)
    assert world.see("a")[0] == ("needs you" if ended else "running") and world.see("b") == ("ready", "")


def test_a_merged_pass_stays_merged_when_its_report_is_superseded(world: World) -> None:
    first, second = world.commit("a"), world.commit("a2")
    for who, sha in (("s1", first), ("s2", second)):
        world.event("a", "launched", who)
        world.event("a", "ended", who, commit=sha)
    passed = world.ran("a", second, ok=True)
    world.merge(second)
    assert world.see("a") == ("merged", "")
    world.lead.supersede_open(_verify(world.db_url, world.project, "a", first), [passed], "reported again")
    assert world.see("a") == ("merged", "")
    with pytest.raises(ValidationFailed, match="another name"):
        plan.add(world.lead, plan.parse("a: another goal"), world.repo)


def test_work_whose_verdict_was_taken_back_is_not_finished(world: World) -> None:
    sha = world.commit("a")
    _verify(world.db_url, world.project, "a", sha)
    with pytest.raises(ValidationFailed, match="another name"):
        plan.add(world.lead, plan.parse("a: another goal"), world.repo)
    [run] = world.lead.sql_internal("SELECT id FROM benchbook.experiments WHERE project_id = %s", (world.project,))
    agent(world.db_url, world.project, "human", "human").decide(run["id"], "invalidated", "human", "wrong machine")
    assert add(world.lead, "a: another goal") == ["changed"]


@pytest.mark.parametrize("behind", [60, -60])
def test_the_clocks_of_two_machines_need_not_agree(world: World, behind: int) -> None:
    """Between them, and a third that changed the card, the order is the ledger's; a clock a minute off changed it."""
    import time

    at = time.time_ns() - behind * 10**9
    add(world.lead, "a: another goal")
    sha = world.commit("a")
    world.event("a", "launched", "lost", session="before", clock="one", at=at + 100 * 10**9)
    world.event("a", "launched", "s2", session="now", clock="two", at=at)
    world.event("a", "ended", "s2", session="now", clock="two", at=at + 1, commit=sha)
    _verify(world.db_url, world.project, "a", sha)
    assert world.see("a") == ("to merge", f"verified at {sha[:7]}")


def test_a_reverify_is_of_the_last_try_and_no_choice_of_the_leads(world: World) -> None:
    from benchbook.checks import reverify

    first, second = world.commit("a"), world.commit("a2")
    for who, sha in (("s1", first), ("s2", second)):
        world.event("a", "launched", who)
        world.event("a", "ended", who, commit=sha)
    world.ran("a", second, ok=False)
    claim = world.ran("a", first, ok=False)  # recorded last
    [target] = reverify.targets(world.lead, pieces=["a"]).targets
    assert target.commit == second
    run = world.lead.record_experiment({"piece": "a", "checks": ["unit"]},
                                       {"checks_passed": 1, "checks_total": 1}, run_status="ok", code_ref=first,
                                       trace_ref={"source": "reverify"})
    world.lead.link(run.id, "supports", claim)
    assert world.see("a")[1].startswith(f"re-run of {second[:7]} failed")


def _check(world: World, commit: str, *, who: str = "lead", role: str = "orchestrator", ok: bool = True,
           name: str = "a", **options: Any) -> Any:
    """check verify through its function, with one declared check that passes or whose [verify] prepare fails."""
    from benchbook.checks import verify

    config = '[checks.unit]\ncmd = "true"\n[guard]\nbase = "main"\n' + (
        "" if ok else '[verify]\nprepare = "false"\n')
    (world.repo / ".benchbook").mkdir(exist_ok=True)
    (world.repo / ".benchbook" / "config.toml").write_text(config)
    git(world.repo, "add", "-A", "-f")
    git(world.repo, "commit", "-qm", "checks", "--allow-empty")
    git(world.repo, "checkout", "-qB", f"checked-{commit[:7]}", commit)
    git(world.repo, "merge", "-q", "-m", "with checks", "main")
    sha = git(world.repo, "rev-parse", "HEAD")
    git(world.repo, "checkout", "-q", "main")
    return sha, verify.verify(agent(world.db_url, world.project, who, role), name, sha, repo=world.repo, base="main",
                              **options)


@pytest.mark.parametrize(("who", "role", "options"), [("ci", "harness", {}), ("impl-a", "worker", {}),
                                                      ("lead", "orchestrator", {"decide": False})])
def test_only_the_leads_verification_is_its_word(world: World, who: str, role: str, options: dict[str, Any]) -> None:
    world.event("a", "launched")
    _, (_, rec) = _check(world, world.commit("a"), who=who, role=role, **options)
    assert rec.claim_id is None and world.see("a") == ("running", "0m")


def test_a_verification_that_judged_nothing_changes_nothing(world: World) -> None:
    first = world.commit("a")
    world.event("a", "launched")
    world.event("a", "ended", commit=first)
    _verify(world.db_url, world.project, "a", first)
    _, (v, rec) = _check(world, world.commit("a2"), ok=False)
    assert v.environment and rec.claim_id is None
    assert world.see("a") == ("to merge", f"verified at {first[:7]}") and world.see("b")[0] == "ready"


def test_a_report_without_tags_can_be_verified(world: World) -> None:
    sha, _ = _check(world, world.commit("a"), who="ci", role="harness")
    world.event("a", "launched")
    world.event("a", "ended", commit=sha)
    world.report("a", sha)  # its payload names the piece, its tags do not
    _, (_, rec) = _check(world, sha)
    assert rec.claim_id is not None


def test_a_reverify_decides_a_superseded_last_try(world: World) -> None:
    from benchbook.checks import reverify

    first = world.commit("a")
    world.event("a", "launched", "s1")
    world.event("a", "ended", "s1", commit=first)
    second, _ = _check(world, world.commit("a2"), who="ci", role="harness")
    world.event("a", "launched", "s2")
    world.event("a", "ended", "s2", commit=second)
    old = world.impl.propose_claim("completion", f"a done at {second}", payload={"piece": "a", "commit": second},
                                   tags=["piece:a", f"commit:{second}"]).id
    world.lead.supersede_open(_verify(world.db_url, world.project, "a", first), [old], "reported again")
    sel = reverify.targets(world.lead, pieces=["a"])
    [result] = list(reverify.run(world.lead, world.repo, sel.targets, invalidate=True))
    assert result.passed and result.rec is not None and result.rec.claim_id != old
    assert result.rec.claim_id is not None and world.lead.claim_status(result.rec.claim_id) == "proposed"


def test_an_end_recorded_after_an_outage_keeps_its_time(world: World) -> None:
    sha = world.commit("a")
    world.event("a", "launched", minutes=30)
    _verify(world.db_url, world.project, "a", sha)  # by the lead, after the end that is not recorded yet
    [claim] = world.lead.sql_internal("SELECT id FROM benchbook.claims WHERE project_id = %s AND kind = 'completion'",
                                      (world.project,))
    world.word(sha, claim["id"])
    world.event("a", "ended", commit=None, session="s", at=1, late=10 * 60 * 10**9)
    assert world.see("a") == ("to merge", f"verified at {sha[:7]}")


def test_a_start_recorded_after_a_change_it_came_before(world: World) -> None:
    sha = world.commit("a")
    add(world.lead, "a: another goal")
    world.event("a", "launched", session="s", at=1, late=10 * 60 * 10**9)
    world.event("a", "ended", session="s", at=2, commit=sha)
    _verify(world.db_url, world.project, "a", sha)
    assert "before the card changed" in world.see("a")[1]


def test_head_is_asked_once_a_commit_and_only_where_it_matters(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    same = plan._Head._same_files
    monkeypatch.setattr(plan._Head, "_same_files", lambda self, commit: asked.append(commit) or same(self, commit))
    old = {}
    for name in ("a", "c"):
        for n in range(3):
            world.ran(name, sha := world.commit(f"{name}{n}"))
            old[sha] = name
        world.event(name, "launched")
    world.see("a")
    assert len(asked) == len(set(asked)) == 3 and {old[c] for c in asked} == {"a"}  # nothing comes after c


def test_a_change_of_paths_or_order_keeps_the_result(world: World) -> None:
    sha = world.commit("c")
    world.event("c", "launched")
    world.event("c", "ended", commit=sha)
    _verify(world.db_url, world.project, "c", sha)
    assert add(world.lead, "c: goal of c | paths: c.py | after: a") == ["changed"]
    assert world.see("c") == ("to merge", f"verified at {sha[:7]}")


@pytest.mark.parametrize("known", [True, False])
def test_a_retracted_newest_report_does_not_bring_the_last_one_back(world: World, known: bool) -> None:
    """2: the follow-up's report was retracted and the piece read `merged` again."""
    first, second = world.commit("a"), world.commit("a2")
    _verify(world.db_url, world.project, "a", first)
    world.merge(first)
    if known:
        world.event("a", "launched")
        world.event("a", "ended", commit=second)
    claim = world.report("a", second)
    assert world.see("a")[0] == "checking"
    agent(world.db_url, world.project, "human", "human").decide(claim, "retracted", "human", "wrong")
    state, note = world.see("a")
    assert state == "needs you" and note.startswith("its report was retracted")
    assert world.see("b") == ("ready", "")  # what it builds on is in HEAD all the same


def test_a_late_verdict_of_an_earlier_try_does_not_replace_the_last_ones(world: World) -> None:
    """2: the second try had failed, the first one's re-run came in after it, and the piece read `to merge`."""
    first, second = world.commit("a"), world.commit("a2")
    for who, sha in (("s1", first), ("s2", second)):
        world.event("a", "launched", who)
        world.event("a", "ended", who, commit=sha)
    world.ran("a", second, ok=False)
    _verify(world.db_url, world.project, "a", first)
    state, note = world.see("a")
    assert state == "needs you" and note.startswith(f"re-run of {second[:7]} failed")
    assert world.see("b") == ("blocked", "after a")
    [claim] = world.lead.sql_internal("SELECT id FROM benchbook.claims WHERE project_id = %s"
                                      " AND payload ->> 'commit' = %s", (world.project, first))
    world.word(first, claim["id"])  # unless the lead goes back to it
    assert world.see("a") == ("to merge", f"verified at {first[:7]}")


def test_a_verdict_the_ledger_has_superseded_is_still_the_last_tries(world: World) -> None:
    first, second = world.commit("a"), world.commit("a2")
    for who, sha in (("s1", first), ("s2", second)):
        world.event("a", "launched", who)
        world.event("a", "ended", who, commit=sha)
    failed = world.ran("a", second, ok=False)
    world.lead.supersede_open(_verify(world.db_url, world.project, "a", first), [failed], "reported again")
    assert world.see("a")[1].startswith(f"re-run of {second[:7]} failed")


def test_an_earlier_sessions_lost_subagent_does_not_hide_the_last_tries_end(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """7: what settled the lost one settled the last one's end too."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "now")
    sha = world.commit("a")
    world.event("a", "launched", "lost", minutes=60, session="before")
    world.event("a", "launched", "s2", minutes=30, session="now")
    world.event("a", "ended", "s2", minutes=20, commit=sha)
    _verify(world.db_url, world.project, "a", sha)
    assert world.see("a") == ("to merge", f"verified at {sha[:7]}")
    world.event("a", "resumed", "s2", session="now")
    world.event("a", "ended", "s2", commit=None, session="now")
    assert world.see("a") == ("needs you", "subagent ended without DONE, attempt 2")


@pytest.mark.parametrize("cancel", ["ledger", "cli"])
def test_a_card_is_cancelled_only_in_the_plan(world: World, cancel: str) -> None:
    """3: `task cancel` took a card out that another still came after, which then waited for good."""
    task = plan.show(world.lead, "a")["task"]
    if cancel == "ledger":
        with pytest.raises(BenchbookError, match="benchbook plan cancel a"):
            world.lead.cancel_task(task, "x")
    else:
        rc, out = cli(world.project, "task", "cancel", task)
        assert rc == 1 and "benchbook plan cancel a" in json.dumps(out)
    assert names(world.lead) == ["a", "b", "c"]


def test_a_task_that_happens_to_be_tagged_plan_is_no_card(world: World) -> None:
    """4: such a task was listed as a card, and a cancelled one without a piece broke `plan --all`."""
    ids = world.lead.create_tasks([{"title": "Misc", "tags": ["plan"], "spec": {"piece": "misc"}},
                                   {"title": "Plain", "tags": ["plan"]}])
    assert names(world.lead) == ["a", "b", "c"]
    for i in ids:
        world.lead.cancel_task(i, "not now")
    b = plan.board(world.lead, world.repo, everything=True)
    assert [i.piece for i in b.items] == ["a", "c", "b"] and "misc" not in plan.render(b, everything=True)
    for made in (lambda: world.lead.create_tasks([{"title": "x", "tags": [plan.PLAN_TAG], "spec": {"piece": "x"}}]),
                 lambda: world.lead.create_intent("x", {"piece": "x"}, [plan.PLAN_TAG])):
        with pytest.raises(ValidationFailed, match="benchbook plan add"):
            made()


def test_a_reason_does_not_hide_a_cancelled_card(world: World) -> None:
    add(world.lead, "c: another goal")
    plan.cancel(world.lead, ["c"], "replaced by plan add")
    items = plan.board(world.lead, world.repo, everything=True).items
    assert [(i.piece, i.goal) for i in items if i.state == "cancelled"] == [("c", "another goal")]


def test_a_follow_up_of_a_merged_piece_shows_again(world: World) -> None:
    sha, more = world.commit("a"), world.commit("a2")
    _verify(world.db_url, world.project, "a", sha)
    world.merge(sha)
    world.event("a", "launched")
    world.event("a", "ended", commit=more)
    assert world.see("a")[0] == "checking"


def test_a_retracted_report_needs_the_lead(world: World) -> None:
    sha = world.commit("a")
    world.event("a", "launched")
    world.event("a", "ended", commit=sha)
    agent(world.db_url, world.project, "human", "human").decide(world.report("a", sha), "retracted", "human", "wrong")
    assert world.see("a")[1].startswith("its report was retracted: launch it again")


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
    world.event("a", "launched")
    world.event("a", "ended", commit=None)
    text = plan.render(plan.board(world.lead, world.repo)).splitlines()
    assert text[0] == "plan: 3 open, 1 needs you"
    assert [line.split("  ")[0].strip() for line in text[1:-1]] == ["needs you", "to merge", "blocked"]
    assert text[-1] == plan.IN_FULL  # a lead that hands b on needs more than its goal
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


# The second external review of PR #85.

def _again(world: World, sha: str, *, who: str = "lead", role: str = "orchestrator", name: str = "a",
           **options: Any) -> Any:
    """check verify of a commit _check made, which declares its checks."""
    from benchbook.checks import verify

    return verify.verify(agent(world.db_url, world.project, who, role), name, sha, repo=world.repo, base="main",
                         **options)[1]


def _decided(world: World, target: Any, status: str) -> None:
    agent(world.db_url, world.project, "human", "human").decide(target, status, "human", "wrong")


@pytest.mark.parametrize("tried", [True, False])
def test_a_change_during_the_leads_verification_is_not_what_it_verified(world: World, monkeypatch: pytest.MonkeyPatch,
                                                                       tried: bool) -> None:
    """1: the card changed while the checks ran, and the run counted for what it asks now."""
    from benchbook.checks import rerun

    if tried:
        world.event("a", "launched")
        world.event("a", "ended", commit=None)
    real = rerun.run_checks

    def changed(*args: Any, **more: Any) -> Any:
        assert add(world.lead, "a: something different") == ["changed"]
        return real(*args, **more)

    with monkeypatch.context() as m:
        m.setattr(rerun, "run_checks", changed)
        sha, _ = _check(world, world.commit("a"))
    state, note = world.see("a")
    assert state == "needs you" and "before the card changed" in note and world.see("b") == ("blocked", "after a")
    world.merge(sha)
    assert world.see("a")[0] == "needs you" and world.see("b") == ("blocked", "after a")
    _again(world, sha)
    assert world.see("a") == ("merged", "") and world.see("b") == ("ready", "")


def test_a_merge_of_what_was_begun_before_the_change_opens_nothing(world: World) -> None:
    """2: the report was made after the change, so its merge counted, though its subagent had started before it."""
    sha = world.commit("a")
    world.event("a", "launched")
    assert add(world.lead, "a: something different") == ["changed"]
    assert (world.see("a")[0], world.see("b")[0]) == ("running", "blocked")
    world.event("a", "ended", commit=sha)
    _verify(world.db_url, world.project, "a", sha)
    assert (world.see("a")[0], world.see("b")[0]) == ("needs you", "blocked")
    world.merge(sha)
    assert (world.see("a")[0], world.see("b")[0]) == ("needs you", "blocked")
    world.event("a", "launched", "s2")
    assert (world.see("a")[0], world.see("b")[0]) == ("running", "blocked")


@pytest.mark.parametrize("run", ["no decision", "of the claim", "of another piece"])
def test_a_link_does_not_make_the_leads_word(world: World, run: str) -> None:
    """3: a worker linked a run the lead had recorded for something else to an earlier report, which then stood for
    the piece."""
    sha, (_, first) = _check(world, world.commit("a"))
    assert world.see("a")[0] == "to merge"
    if run == "of another piece":
        other, (_, rec) = _check(world, world.commit("c"), name="c")
        world.event("a", "launched", "s2")
    else:
        if run == "no decision":
            rec = _again(world, sha, decide=False)
            assert rec.claim_id is None
        world.event("a", "launched", "s2")
        if run == "of the claim":
            rec = _again(world, sha, claim=str(first.claim_id), decide=False)
    assert world.see("a")[0] == "running"
    if run != "of the claim":
        world.impl.link(rec.experiment_id, "supports", first.claim_id)
    assert world.see("a") == ("running", "0m") and world.see("b") == ("blocked", "after a")


def test_a_choice_goes_with_the_run_it_was_made_by(world: World) -> None:
    """3: the lead went back to the first commit, then found that run invalid. The last try speaks again."""
    first, _ = _check(world, world.commit("a"), who="ci", role="harness")
    second = world.commit("a2")
    for who, sha in (("s1", first), ("s2", second)):
        world.event("a", "launched", who)
        world.event("a", "ended", who, commit=sha)
    _verify(world.db_url, world.project, "a", first)
    world.ran("a", second, ok=False)
    rec = _again(world, first)
    assert world.see("a") == ("to merge", f"verified at {first[:7]}")
    _decided(world, rec.experiment_id, "invalidated")
    assert world.see("a")[1].startswith(f"re-run of {second[:7]} failed")


def test_a_choice_stands_by_the_reverify_that_replaced_its_run(world: World) -> None:
    """The lead chose the commit; that its run then met a broken environment does not take the choice back."""
    sha = world.commit("a")
    world.event("a", "launched")
    world.event("a", "ended", commit=None)
    claim = world.report("a", sha)
    failed = world.word(sha, claim, ok=False)
    assert world.see("a")[1].startswith(f"re-run of {sha[:7]}") or world.see("a")[1].startswith("re-runs of")
    again = world.lead.record_experiment({"piece": "a", "checks": ["unit"]}, {"checks_passed": 1, "checks_total": 1},
                                         code_ref=sha, trace_ref={"source": "reverify"})
    world.lead.link(again.id, "supports", claim)
    world.lead.decide(failed, "invalidated", "environment", "the database was down")
    assert sha[:7] in world.see("a")[1] and "without DONE" not in world.see("a")[1]


def test_a_change_during_someone_elses_verification(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """1: CI's run of before the change makes the report after it."""
    from benchbook.checks import rerun

    real = rerun.run_checks

    def changed(*args: Any, **more: Any) -> Any:
        add(world.lead, "a: something different")
        return real(*args, **more)

    monkeypatch.setattr(rerun, "run_checks", changed)
    sha, (_, rec) = _check(world, world.commit("a"), who="ci", role="harness", reported_by="impl-a")
    assert rec.claim_id is not None and world.see("a") == ("ready", "")
    world.merge(sha)
    assert world.see("b") == ("blocked", "after a")


@pytest.mark.parametrize("retracted", [True, False])
def test_a_reverify_does_not_take_an_earlier_commit(world: World, retracted: bool) -> None:
    """5: while nothing of the last try can be re-run, reverify and the JSON named the first try's commit."""
    from benchbook.checks import reverify

    first, second = world.commit("a"), world.commit("a2")
    world.event("a", "launched")
    world.event("a", "ended", commit=first)
    world.ran("a", first, ok=False)
    assert [t.commit for t in reverify.targets(world.lead, ["rerun_mismatch"]).targets] == [first]
    world.event("a", "launched", "s2")
    world.event("a", "ended", "s2", commit=second)
    if retracted:
        _decided(world, world.report("a", second), "retracted")
    assert world.see("a")[0] == ("needs you" if retracted else "checking")
    assert plan.show(world.lead, "a", world.repo)["commit"] == second
    assert reverify.targets(world.lead, ["rerun_mismatch"]).targets == []
    with pytest.raises(BenchbookError, match="benchbook plan"):
        reverify.targets(world.lead, pieces=["a"])


@pytest.mark.parametrize("status", ["retracted", "superseded"])
def test_a_verification_after_a_retraction_decides(world: World, status: str) -> None:
    """6: the plan's own command reused the retracted claim, which nothing can decide any more."""
    sha, (_, first) = _check(world, world.commit("a"))
    if status == "retracted":
        _decided(world, first.claim_id, status)
        assert world.see("a")[1].startswith("its report was retracted")
    else:
        world.lead.decide(first.claim_id, status, "human", "x")
    rec = _again(world, sha)
    assert rec.claim_id != first.claim_id and rec.outcome.decision == "verified"
    assert world.see("a") == ("to merge", f"verified at {sha[:7]}")


def test_the_session_at_work_is_the_one_that_started_last(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """8: a terminal took the session whose start was recorded last, a retried one of a session that is gone."""
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    world.event("c", "launched", "n1", session="new", minutes=2)
    world.event("a", "launched", "o1", session="old", late=10 * 60 * 10**9)
    assert world.see("c") == ("running", "2m")
    assert world.see("a")[0] == "needs you" and "another session" in world.see("a")[1]


@pytest.mark.parametrize("done", [True, False])
def test_the_last_try_speaks_while_an_earlier_one_works(world: World, done: bool) -> None:
    """9: two subagents at work on one piece hid the last one's result until the first ended."""
    sha = world.commit("a")
    world.event("a", "launched", "s1")
    world.event("a", "launched", "s2")
    assert world.see("a") == ("running", "0m, attempt 2")
    world.event("a", "ended", "s2", commit=sha if done else None)
    if done:
        _verify(world.db_url, world.project, "a", sha)
    state, note = world.see("a")
    assert note.endswith("an earlier subagent has not ended")
    assert state == ("to merge" if done else "needs you") and world.see("b")[0] == ("ready" if done else "blocked")


# Our own review of those fixes.

@pytest.mark.parametrize("how", ["running", "interrupted"])
def test_a_verification_that_has_not_passed_opens_nothing(world: World, monkeypatch: pytest.MonkeyPatch,
                                                          how: str) -> None:
    from benchbook.checks import rerun

    real, seen = rerun.run_checks, []

    def changed(*args: Any, **more: Any) -> Any:
        add(world.lead, "a: something different")
        return real(*args, **more)

    def looked(*args: Any, **more: Any) -> Any:
        seen.append((world.see("a")[0], world.see("b")[0]))
        if how == "interrupted":
            raise BenchbookError("stopped")
        return real(*args, **more)

    with monkeypatch.context() as m:
        m.setattr(rerun, "run_checks", changed)
        sha, _ = _check(world, world.commit("a"))
        world.merge(sha)
        m.setattr(rerun, "run_checks", looked)
        if how == "interrupted":
            with pytest.raises(BenchbookError, match="stopped"):
                _again(world, sha)
            assert (world.see("a")[0], world.see("b")[0]) == ("needs you", "blocked")
        else:
            _again(world, sha)
            assert (world.see("a")[0], world.see("b")[0]) == ("merged", "ready")
    assert seen == [("needs you", "blocked")]


def test_an_end_without_done_does_not_take_back_what_the_lead_verified(world: World) -> None:
    sha = world.commit("a")
    world.event("a", "launched")
    claim = world.report("a", sha)
    begun = plan.begin(world.lead, "a", sha, True)
    world.event("a", "ended", commit=None)  # while the lead's checks run
    run = world.lead.record_experiment({"piece": "a", "checks": ["unit"]}, {"checks_passed": 1, "checks_total": 1},
                                       code_ref=sha, trace_ref=begun)
    world.lead.link(run.id, "supports", claim)
    assert world.see("a")[1].startswith(f"re-run of {sha[:7]}")
    world.event("a", "ended", commit=None)  # once more, though nothing said that it went on
    assert world.see("a")[1].startswith(f"re-run of {sha[:7]}")
    world.event("a", "launched", "s2")
    assert world.see("a")[0] == "running"


@pytest.mark.parametrize("tried", [True, False])
def test_a_later_report_of_the_commit_the_lead_verified_too_early(world: World, monkeypatch: pytest.MonkeyPatch,
                                                                 tried: bool) -> None:
    from benchbook.checks import rerun

    if tried:
        world.event("a", "launched")
        world.event("a", "ended", commit=None)
    real = rerun.run_checks

    def changed(*args: Any, **more: Any) -> Any:
        add(world.lead, "a: something different")
        return real(*args, **more)

    with monkeypatch.context() as m:
        m.setattr(rerun, "run_checks", changed)
        sha, _ = _check(world, world.commit("a"))
    assert world.see("a")[0] == "needs you"
    _again(world, sha, who="ci", role="harness", reported_by="impl-a")  # reported again, against the card as it is
    assert world.see("a") == ("to merge", f"verified at {sha[:7]}") and world.see("b")[0] == "ready"


@pytest.mark.parametrize("oracle", ["environment", "human"])
@pytest.mark.parametrize("reported", [True, False])
def test_a_commit_whose_verification_was_invalidated_can_be_verified_again(world: World, oracle: str,
                                                                          reported: bool) -> None:
    """The report stayed verified by the invalid run, so a new one agreed with it and decided nothing."""
    sha, (_, rec) = _check(world, world.commit("a"), reported_by="impl-a" if reported else None)
    assert world.see("a")[0] == "to merge"
    agent(world.db_url, world.project, "human", "human").decide(rec.experiment_id, "invalidated", oracle, "not valid")
    assert world.see("a")[0] != "to merge" and world.see("b")[0] == "blocked"
    _again(world, sha)
    assert world.see("a") == ("to merge", f"verified at {sha[:7]}") and world.see("b")[0] == "ready"


def test_a_second_end_of_an_earlier_subagent_is_not_the_last_try(world: World) -> None:
    first, second = world.commit("a"), world.commit("a2")
    world.event("a", "launched", "s1")
    world.event("a", "ended", "s1", commit=None)
    world.word(first, _verify(world.db_url, world.project, "a", first))
    assert world.see("a")[0] == "to merge"
    world.event("a", "launched", "s2")
    world.event("a", "ended", "s1", commit=None)
    assert world.see("a")[0] == "running"
    world.event("a", "ended", "s2", commit=second)
    world.event("a", "ended", "s1", commit=None)
    assert world.see("a") == ("checking", f"re-run of {second[:7]}, 0m, attempt 2")


def test_a_start_that_looks_late_stays_after_the_change_it_followed(world: World,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """The machine's time was behind when the hook ran, so the entry seemed to have waited for hours."""
    from benchbook.hooks.plan_events import now

    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    sha = world.commit("a")
    assert add(world.lead, "a: something different") == ["changed"]
    world.event("a", "launched", session="s", late=4 * 3600 * 10**9, **now())
    assert world.see("a") == ("running", "0m")
    world.event("a", "ended", session="s", commit=sha, **now())
    _verify(world.db_url, world.project, "a", sha)
    assert world.see("a") == ("to merge", f"verified at {sha[:7]}")


def test_a_choice_found_wrong_does_not_stand_by_a_reverify(world: World) -> None:
    sha = world.commit("a")
    world.event("a", "launched")
    claim = world.report("a", sha)
    world.event("a", "ended", commit=None)
    chosen = world.word(sha, claim)
    again = world.lead.record_experiment({"piece": "a", "checks": ["unit"]}, {"checks_passed": 1, "checks_total": 1},
                                         code_ref=sha, trace_ref={"source": "reverify"})
    world.lead.link(again.id, "supports", claim)
    assert sha[:7] in world.see("a")[1]
    _decided(world, chosen, "invalidated")
    assert world.see("a") == ("needs you", "subagent ended without DONE")


def test_a_task_that_only_has_the_cards_tag_is_cancelled_as_one(world: World) -> None:
    """The tag was free before it was reserved; such a task was refused with `benchbook plan cancel None`."""
    with world.lead._conn() as conn:
        ids = [world.lead._create_task(conn, {"title": "Old", "tags": [plan.PLAN_TAG], "spec": spec})
               for spec in ({}, {"piece": "a"})]
    for i in ids:
        assert world.lead.cancel_task(i, "not now").status == "cancelled"
        assert "plan show" not in lookup.render(world.lead.get(str(i)))
    assert names(world.lead) == ["a", "b", "c"]


# ------------------------------------------------------------------------------------- starts and ends, from the hooks

AGENT = "ae785e1382aca2ff8"  # the subagent of the background fixtures


class Session:
    """One Claude Code session of a lead, as the inputs its hooks get (tests/fixtures/hooks, recorded from 2.1.358)."""

    def __init__(self, lead: Ledger, repo: Path, root: Path, capsys: pytest.CaptureFixture[str],
                 monkeypatch: pytest.MonkeyPatch) -> None:
        self.lead, self.repo, self.capsys, self.monkeypatch = lead, repo, capsys, monkeypatch
        self.transcript = root / "transcripts" / "s-plan.jsonl"
        self.of_agent = root / "transcripts" / "s-plan" / "subagents" / f"agent-{AGENT}.jsonl"
        self.of_agent.parent.mkdir(parents=True)

    def data(self, name: str, **changes: Any) -> dict[str, Any]:
        return {**fixture(name, self.repo), "session_id": "s-plan", "transcript_path": str(self.transcript), **changes}

    def wrote(self, prompt: str) -> None:
        rows = [{"type": "attachment"}, {"type": "user", "message": {"role": "user", "content": prompt}},
                {"type": "user", "message": {"role": "user", "content": "piece: other"}}]
        self.of_agent.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def hook(self, data: dict[str, Any], event: str = "agent-result") -> str:
        return run(event, data, self.capsys, self.monkeypatch)

    def launch(self, prompt: str, **changes: Any) -> str:
        data = self.data("post_tool_use_agent_async.json", **changes)
        data["tool_input"]["prompt"] = data["tool_response"]["prompt"] = prompt
        return self.hook(data)

    def call(self, prompt: str, call: str = "toolu_1", **changes: Any) -> str:
        """PreToolUse: the lead asks for a subagent."""
        data = self.data("pre_tool_use_agent.json", tool_use_id=call, **changes)
        data["tool_input"]["prompt"] = prompt
        return self.hook(data, "agent-start")

    def returned(self, prompt: str, report: str, call: str = "toolu_1") -> str:
        """PostToolUse of a foreground subagent, after its SubagentStop."""
        data = self.data("post_tool_use_agent.json", tool_use_id=call)
        data["tool_input"]["prompt"], data["tool_response"]["agentId"] = prompt, AGENT
        data["tool_response"]["content"][0]["text"] = report
        return self.hook(data)

    def stop(self, report: str, **changes: Any) -> str:
        return self.hook(self.data("subagent_stop_background.json", last_assistant_message=report,
                                   agent_transcript_path=str(self.of_agent), **changes))

    def queued(self) -> list[dict[str, Any]]:
        return [json.loads(p.read_text()) for p in spooler._spool_dir().glob("*.json")]

    def settle(self) -> None:
        summary = spooler.replay_now(spooler._spool_dir())
        assert summary.ok, summary

    def see(self, name: str) -> tuple[str, str]:
        i = next(i for i in plan.board(self.lead, self.repo).items if i.piece == name)
        return i.state, i.note


@pytest.fixture
def session(db_url: str, code: str, env: Path, capsys: pytest.CaptureFixture[str],  # noqa: F811
            monkeypatch: pytest.MonkeyPatch) -> Session:
    monkeypatch.setattr(spooler, "start_processor", lambda *args: None)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-plan")
    repo = make_repo(env / "repo", CONFIG.replace('project = "ignored"', f'project = "{code}"'))
    lead = agent(db_url, code)
    add(lead, "media-upload: goal\nnext: goal | after: media-upload")
    return Session(lead, repo, env, capsys, monkeypatch)


def test_a_subagent_of_a_session_that_is_gone_is_not_waited_for(session: Session) -> None:
    session.launch("piece: media-upload\nImplement it.")
    session.settle()
    assert session.see("media-upload")[0] == "running"
    session.monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-next")  # the first was cut off: nothing recorded an end
    state, note = session.see("media-upload")
    assert state == "needs you" and note.startswith("started 0m ago in another session")
    assert session.see("next") == ("blocked", "after media-upload")
    session.launch("piece: media-upload\nImplement it.", session_id="s-next",
                   tool_response={"status": "async_launched", "agentId": "b" * 17})
    session.settle()
    assert session.see("media-upload") == ("running", "0m, attempt 2")
    session.monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")  # a person's terminal: whose it is does not matter
    assert session.see("media-upload")[0] == "running"


def test_a_terminal_does_not_count_a_subagent_an_earlier_session_left(session: Session) -> None:
    """Seen in the pilot: every piece merged, and `benchbook plan` in a terminal called five of them running."""
    prompt = "piece: media-upload\nImplement it."
    session.launch(prompt)
    session.launch(prompt, session_id="s-next", tool_response={"status": "async_launched", "agentId": "b" * 17})
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    session.wrote(prompt)
    session.stop(f"DONE {sha}", session_id="s-next", agent_id="b" * 17)
    session.settle()
    for here in ("s-next", None):
        if here is None:
            session.monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
        else:
            session.monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", here)
        assert session.see("media-upload") == ("to merge", f"verified at {sha[:7]}")


def test_a_background_subagent_runs_and_ends(session: Session) -> None:
    prompt = "Implement the upload.\npiece: media-upload\nReport DONE <sha>. secret detail"
    session.launch(prompt)
    [entry] = session.queued()
    assert entry["event"] == plan_events.EVENT and "secret" not in json.dumps(entry)
    assert isinstance(entry["data"].pop("at"), int) and entry["data"].pop("clock") and entry["data"].pop("seq")
    assert entry["data"] == {"kind": "launched", "piece": "media-upload", "agent": AGENT, "session": "s-plan",
                             "call": "toolu_01FxzGLp9zqU42GTDHvTeRU9"}
    session.settle()
    assert session.see("media-upload") == ("running", "0m")
    session.wrote(prompt)
    session.stop("I need to know which bucket to use.")
    session.settle()
    assert session.see("media-upload") == ("needs you", "subagent ended without DONE")


def test_a_resumed_subagent_is_seen_again(session: Session) -> None:
    prompt = "piece: media-upload\nImplement it."
    session.launch(prompt)
    session.wrote(prompt)
    session.stop("Which bucket?")
    session.settle()
    message = session.data("post_tool_use_send_message.json")
    message["tool_response"]["resumedAgentId"] = AGENT
    session.hook(message, "notes")  # the hook that runs for every tool but Bash and Agent
    session.settle()
    assert session.see("media-upload") == ("running", "0m")
    del message["tool_response"]["resumedAgentId"]  # sent to one that is still running
    session.hook(message, "notes")
    assert session.queued() == []


def test_a_foreground_subagent_ends_before_its_launch_is_known(session: Session) -> None:
    """2.1.358: SubagentStop, then PostToolUse with the result. The launch must not leave it running."""
    prompt = "piece: media-upload\nImplement it."
    session.wrote(prompt)
    session.stop("I stopped.")
    session.settle()
    assert session.see("media-upload")[0] == "ready"  # nothing says yet that the lead launched it
    data = session.data("post_tool_use_agent.json")
    data["tool_input"]["prompt"], data["tool_response"]["agentId"] = prompt, AGENT
    data["tool_response"]["content"][0]["text"] = "I stopped."
    session.hook(data)
    session.settle()
    assert session.see("media-upload") == ("needs you", "subagent ended without DONE")


def test_a_foreground_subagent_of_a_session_cut_off_was_started(session: Session) -> None:
    """Seen in the pilot: only PostToolUse recorded a launch, and it never came, so the next session read `ready`."""
    prompt = "piece: media-upload\nImplement it."
    assert session.call(prompt) == ""
    [entry] = session.queued()
    assert isinstance(entry["data"].pop("at"), int) and entry["data"].pop("clock") and entry["data"].pop("seq")
    assert entry["data"] == {"kind": "launching", "piece": "media-upload", "agent": None, "session": "s-plan",
                             "call": "toolu_1"}
    session.settle()
    state, note = session.see("media-upload")
    assert state == "running" and note.startswith("0m; launch it again if")
    session.monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-next")
    assert session.see("media-upload")[0] == "needs you" and "another session" in session.see("media-upload")[1]
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    session.wrote(prompt)
    session.stop(f"DONE {sha}")  # its end was still recorded: nothing is left to look at
    session.settle()
    assert session.see("media-upload") == ("to merge", f"verified at {sha[:7]}")


def test_a_call_and_its_launch_are_one_attempt(session: Session) -> None:
    prompt = "piece: media-upload\nImplement it."
    session.call(prompt)
    session.wrote(prompt)
    session.stop("I stopped.")
    session.returned(prompt, "I stopped.")
    session.settle()
    assert session.see("media-upload") == ("needs you", "subagent ended without DONE")
    session.call(prompt, "toolu_2")
    session.launch(prompt, tool_use_id="toolu_2", tool_response={"status": "async_launched", "agentId": "b" * 17})
    session.settle()
    assert session.see("media-upload") == ("running", "0m, attempt 2")


def test_a_refused_call_does_not_hold_the_piece(session: Session) -> None:
    prompt = "piece: media-upload\nImplement it."
    session.call(prompt)  # refused: no hook says so
    session.call(prompt, "toolu_2")
    session.wrote(prompt)
    session.stop("I stopped.")
    session.returned(prompt, "I stopped.", "toolu_2")
    session.settle()
    assert session.see("media-upload") == ("needs you", "subagent ended without DONE")
    session.call(prompt, "toolu_3", agent_id="a-worker", agent_type="general-purpose")  # a subagent's own
    assert session.queued() == []


@pytest.mark.parametrize("report", ["DONE", "I stopped."])
@pytest.mark.parametrize("agent_id", [True, False])
def test_a_foreground_subagent_whose_transcript_comes_late(session: Session, report: str, agent_id: bool) -> None:
    """External review of PR #85, 5: SubagentStop could not read the piece, so the report was re-run under its branch's
    name and again under the piece's, and nothing recorded the end."""
    sha = piece(session.repo, "branch-one", {"impl.txt": "fixed\n"})
    prompt, text = "piece: media-upload\nImplement it.", f"DONE {sha}" if report == "DONE" else report
    session.call(prompt)
    session.stop(text)  # no transcript yet
    session.wrote(prompt)
    data = session.data("post_tool_use_agent.json", tool_use_id="toolu_1")
    data["tool_input"]["prompt"], data["tool_response"]["agentId"] = prompt, AGENT
    data["tool_response"]["content"][0]["text"] = text
    if not agent_id:  # undocumented: the call's own id has to do
        del data["tool_response"]["agentId"]
    session.hook(data)
    assert {e["data"]["piece"] for e in session.queued()} == {"media-upload"}
    kinds = [e["data"].get("kind") for e in session.queued() if e["event"] == "plan-event"]
    assert "ended" in kinds
    session.settle()
    assert session.see("media-upload") == (("to merge", f"verified at {sha[:7]}") if report == "DONE" else
                                           ("needs you", "subagent ended without DONE"))


@pytest.mark.parametrize("reported", [True, False])
def test_the_command_the_plan_names_settles_the_piece(session: Session, reported: bool) -> None:
    """`check verify` without --reported-by left a run that belonged to no report, so nothing changed."""
    prompt = "piece: media-upload\nImplement it."
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    session.launch(prompt)
    session.settle()
    if reported:
        assert add(session.lead, "media-upload: another goal") == ["changed"]
    session.wrote(prompt)
    session.stop(f"DONE {sha}" if reported else "I ran out of turns.")
    session.settle()
    state, note = session.see("media-upload")
    assert state == "needs you"
    if reported:
        assert f"benchbook --agent lead check verify media-upload {sha[:7]}" in note
    p = subprocess.run([sys.executable, "-m", "benchbook", "--project", session.lead.project_id, "--agent", "lead",
                        "check", "verify", "media-upload", sha], cwd=session.repo, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    assert session.see("media-upload") == ("to merge", f"verified at {sha[:7]}")
    assert session.see("next")[0] == "ready"


def test_a_refused_follow_up_is_over_at_the_next_prompt(session: Session) -> None:
    prompt = "piece: media-upload\nImplement it."
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    session.launch(prompt)
    session.wrote(prompt)
    session.stop(f"DONE {sha}")
    session.settle()
    session.call(prompt, "toolu_2")
    session.settle()
    assert session.see("media-upload")[0] == "running"
    session.hook(session.data("user_prompt_submit.json"), "notes")
    session.settle()
    assert session.see("media-upload") == ("to merge", f"verified at {sha[:7]}")
    session.hook(session.data("user_prompt_submit.json"), "notes")
    assert session.queued() == []


def test_a_held_report_outlives_its_session(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    sha = piece(session.repo, "branch-one", {"impl.txt": "fixed\n"})
    session.call("piece: media-upload\nImplement it.")
    session.stop(f"DONE {sha}")
    start = session.data("session_start_startup.json", session_id="s-next")
    session.hook(start, "session-start")
    assert [e["event"] for e in session.queued()] == ["plan-event"]  # that session may still be at work
    real = time.time_ns
    monkeypatch.setattr(time, "time_ns", lambda: real() + 600 * 10**9)
    session.hook(start, "session-start")
    assert [e["data"]["piece"] for e in session.queued() if e["event"] == "verify-request"] == ["branch-one"]


@pytest.mark.parametrize("other", ["project", "ledger", "nowhere"])
def test_a_session_takes_only_what_its_own_project_left(session: Session, monkeypatch: pytest.MonkeyPatch,
                                                        tmp_path: Path, other: str) -> None:
    import time

    sha = piece(session.repo, "branch-one", {"impl.txt": "fixed\n"})
    session.call("piece: media-upload\nImplement it.")
    session.stop(f"DONE {sha}")
    real = time.time_ns
    monkeypatch.setattr(time, "time_ns", lambda: real() + 600 * 10**9)
    start = session.data("session_start_startup.json", session_id="s-next")
    with monkeypatch.context() as m:
        if other == "project":
            m.setenv("BENCHBOOK_PROJECT", "another")
        elif other == "ledger":
            m.setattr(spooler, "_spool_dir", lambda: tmp_path / "another")
        else:
            start["cwd"] = str(tmp_path)
        session.hook(start, "session-start")
    assert not (tmp_path / "another").exists()
    assert not [e for e in session.queued() if e["event"] == "verify-request"]
    session.hook(session.data("session_start_startup.json", session_id="s-next"), "session-start")
    assert [e["data"]["piece"] for e in session.queued() if e["event"] == "verify-request"] == ["branch-one"]


def test_a_held_report_stays_until_it_is_queued(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from benchbook.checks import verify_requests

    sha = piece(session.repo, "branch-one", {"impl.txt": "fixed\n"})
    session.call("piece: media-upload\nImplement it.")
    session.stop(f"DONE {sha}")
    with monkeypatch.context() as m:
        m.setattr(verify_requests, "enqueue", lambda data: 1 / 0)
        session.hook(session.data("user_prompt_submit.json"), "notes")
    assert not [e for e in session.queued() if e["event"] == "verify-request"]
    session.hook(session.data("user_prompt_submit.json"), "notes")
    assert [e["data"]["piece"] for e in session.queued() if e["event"] == "verify-request"] == ["branch-one"]


def test_a_report_held_for_a_call_is_not_lost(session: Session) -> None:
    """A subagent of no piece ends, its transcript late too, while a planned call that was refused looks open."""
    sha = piece(session.repo, "branch-one", {"impl.txt": "fixed\n"})
    session.call("piece: media-upload\nImplement it.")
    session.stop(f"DONE {sha}")
    assert [e["event"] for e in session.queued()] == ["plan-event"]
    session.wrote("Look at the upload.")
    session.hook(session.data("user_prompt_submit.json"), "notes")  # the turn is over: no call is open any more
    assert [e["data"]["piece"] for e in session.queued() if e["event"] == "verify-request"] == ["branch-one"]
    session.hook(session.data("user_prompt_submit.json"), "notes")
    assert sorted(e["data"].get("kind", e["event"]) for e in session.queued()) == [
        "launching", "unanswered", "verify-request"]


def test_a_retried_entry_keeps_its_place(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """External review of PR #85, 6: an end that was recorded after the resume it came before ended that too."""
    prompt = "piece: media-upload\nImplement it."
    session.launch(prompt)
    session.settle()
    session.wrote(prompt)
    session.stop("Which bucket?")
    [held] = spooler._spool_dir().glob("*.json")
    kept = held.read_text()
    held.unlink()  # the ledger was away for this one
    message = session.data("post_tool_use_send_message.json")
    message["tool_response"]["resumedAgentId"] = AGENT
    session.hook(message, "notes")
    session.settle()
    held.write_text(kept)
    session.settle()
    assert session.see("media-upload") == ("running", "0m")


def test_a_clock_that_steps_back_keeps_the_order(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    real = time.time_ns
    prompt = "piece: media-upload\nImplement it."
    session.launch(prompt)
    session.wrote(prompt)
    monkeypatch.setattr(time, "time_ns", lambda: real() - 54 * 10**9)
    session.stop("Which bucket?")
    session.settle()
    assert session.see("media-upload") == ("needs you", "subagent ended without DONE")


@pytest.mark.parametrize("how", ["background", "foreground", "late transcript"])
def test_the_re_run_is_the_launched_pieces(session: Session, how: str) -> None:
    """The worktree's branch has a name of its own: without the launch, the re-run would be of another piece than the
    card, and in the foreground the two events of one report would each verify a different one."""
    sha = piece(session.repo, "worktree-agent-1", {"impl.txt": "fixed\n"})
    prompt, report = "piece: media-upload\nImplement it.", f"Implemented.\nDONE {sha}"
    if how != "foreground":
        session.launch(prompt)
    if how != "late transcript":
        session.wrote(prompt)
    session.stop(report)
    if how == "foreground":
        data = session.data("post_tool_use_agent.json")
        data["tool_input"]["prompt"], data["tool_response"]["agentId"] = prompt, AGENT
        data["tool_response"]["content"][0]["text"] = report
        session.hook(data)
    entries = session.queued()
    assert sorted((e["event"], e["data"].get("kind"), e["data"]["piece"]) for e in entries) == [
        ("plan-event", "ended", "media-upload"), ("plan-event", "launched", "media-upload"),
        ("verify-request", None, "media-upload")]
    session.settle()
    assert session.see("media-upload") == ("to merge", f"verified at {sha[:7]}")
    assert session.see("next") == ("ready", "merge media-upload first, or branch from it")


def test_the_reports_own_piece_comes_before_the_launchs(session: Session) -> None:
    from benchbook.checks.verify_requests import reported_piece

    sha = piece(session.repo, "branch-name", {"impl.txt": "fixed\n"})
    assert reported_piece(session.repo, sha, f"piece: named\nDONE {sha}", "launched") == "named"
    assert reported_piece(session.repo, sha, f"DONE {sha}", "launched") == "launched"
    assert reported_piece(session.repo, sha, f"DONE {sha}") == "branch-name"


@pytest.mark.parametrize("prompt", ["Look into the failure.", "Report with `piece: media-upload` in it.",
                                    "piece: media-upload\npiece: next\nDo both."])
def test_a_subagent_of_no_one_piece_queues_nothing(session: Session, prompt: str) -> None:
    session.launch(prompt)
    session.wrote(prompt)
    session.stop("Nothing found.")
    assert not spooler._spool_dir().exists() or session.queued() == []


def test_a_subagents_own_launch_and_a_compaction_queue_nothing(session: Session) -> None:
    session.launch("piece: media-upload\nHelp me.", agent_id="a-worker", agent_type="general-purpose")
    session.wrote("piece: media-upload\nImplement it.")
    session.stop("<summary>...</summary>", agent_type="")
    assert not spooler._spool_dir().exists() or session.queued() == []


def test_an_unplanned_piece_leaves_no_event_and_an_entry_counts_once(session: Session, db_url: str) -> None:
    session.launch("piece: unplanned\nImplement it.")
    session.settle()
    session.launch("piece: media-upload\nImplement it.")
    [entry] = session.queued()
    session.settle()
    spooler._write_spool(spooler._spool_dir(), entry)  # recorded, then the processor died before removing it
    session.settle()
    rows = session.lead.sql_internal("SELECT event FROM benchbook.task_events WHERE project_id = %s"
                                     " AND event = 'launched'", (session.lead.project_id,))
    assert len(rows) == 1


def test_a_plan_event_that_fails_does_not_stop_the_re_run(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    session.wrote("piece: media-upload\nImplement it.")

    def broken(*args: Any) -> Any:
        raise RuntimeError("injected")

    monkeypatch.setattr(plan_events, "_event", broken)
    session.stop(f"DONE {sha}")
    assert [e["event"] for e in session.queued()] == ["verify-request"]


def test_a_finding_is_the_launched_pieces(session: Session) -> None:
    """The re-run and the findings of one report are of one piece (PR #4 issue 3)."""
    from benchbook.hooks.subagent import _reported_piece

    sha = piece(session.repo, "worktree-agent-1", {"impl.txt": "fixed\n"})
    session.wrote("piece: media-upload\nImplement it.")
    data = session.data("subagent_stop_background.json", agent_transcript_path=str(session.of_agent))
    assert _reported_piece(session.repo, f"DONE {sha}", data) == "media-upload"


def test_a_launch_without_a_piece_imports_nothing_for_the_plan(tmp_path: Path) -> None:
    """Every Agent call pays for the hook. Most have no piece."""
    data = json.dumps(fixture("post_tool_use_agent_async.json", tmp_path))
    script = ("import io, sys\nfrom benchbook.hooks import boundary\n"
              f"sys.stdin = io.StringIO({data!r})\nboundary.main('agent-result')\n"
              "print(*[m for m in sys.modules if m.startswith('benchbook.')])")
    p = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, cwd=tmp_path, timeout=60)
    assert p.returncode == 0, p.stderr
    loaded = {m.removeprefix("benchbook.") for m in p.stdout.split()}
    assert not loaded & {"hooks.citations", "hooks.spooler", "code.findings", "checks.run", "code.plan"}, loaded


# The second external review of PR #85.

def test_a_start_another_session_changed_the_card_after(session: Session) -> None:
    """1: the start waited in the spool while another session changed the card, and was read as one of after it."""
    prompt = "piece: media-upload\nImplement it."
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    session.launch(prompt)
    session.monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-other")
    assert add(session.lead, "media-upload: another goal") == ["changed"]
    session.monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-plan")
    session.settle()
    session.wrote(prompt)
    session.stop(f"DONE {sha}")
    session.settle()
    state, note = session.see("media-upload")
    assert state == "needs you" and "before the card changed" in note
    assert session.see("next") == ("blocked", "after media-upload")


@pytest.mark.parametrize("other", ["project", "ledger"])
@pytest.mark.parametrize("by", ["prompt", "return"])
def test_a_held_report_is_not_given_to_another_project(session: Session, monkeypatch: pytest.MonkeyPatch,
                                                       tmp_path: Path, other: str, by: str) -> None:
    """4: the session went on in another project or as another writer, which took what the first had put aside."""
    sha = piece(session.repo, "branch-one", {"impl.txt": "fixed\n"})
    prompt = "piece: media-upload\nImplement it."
    session.call(prompt)
    session.stop(f"DONE {sha}")
    before = session.queued()
    with monkeypatch.context() as m:
        if other == "project":
            m.setenv("BENCHBOOK_PROJECT", "another")
        else:
            m.setattr(spooler, "_spool_dir", lambda: tmp_path / "another")
        if by == "prompt":
            session.hook(session.data("user_prompt_submit.json"), "notes")
            assert session.queued() == (before if other == "project" else [])
        else:
            session.call(prompt, "toolu_9")
            data = session.data("post_tool_use_agent.json", tool_use_id="toolu_9")
            data["tool_input"]["prompt"] = prompt  # without its agent's id: matched by what it says
            data["tool_response"].pop("agentId", None)
            data["tool_response"]["content"][0]["text"] = f"DONE {sha}"
            session.hook(data)
    now = [e for e in session.queued() if e["project"] == session.lead.project_id]
    assert now == before
    session.hook(session.data("user_prompt_submit.json"), "notes")
    mine = [e for e in session.queued() if e["project"] == session.lead.project_id]
    assert sorted(e["data"].get("kind", e["event"]) for e in mine) == ["launching", "unanswered", "verify-request"]


def test_a_clock_that_was_far_ahead_is_not_waited_for(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """The machine's clock was a day ahead when a hook ran, then set right."""
    import time

    sha = piece(session.repo, "branch-one", {"impl.txt": "fixed\n"})
    real, day = time.time_ns, 86400 * 10**9
    with monkeypatch.context() as m:
        m.setattr(time, "time_ns", lambda: real() + day)
        session.call("piece: media-upload\nImplement it.")
        session.stop(f"DONE {sha}")
        ahead = plan_events.now()
    after = plan_events.now()
    assert (after["clock"], after["seq"]) == (ahead["clock"], ahead["seq"] + 1)
    assert abs(after["at"] - real()) < 60 * 10**9
    start = session.data("session_start_startup.json", session_id="s-next")
    with monkeypatch.context() as m:
        m.setattr(spooler, "_write_spool", lambda *a, **k: 1 / 0)
        session.hook(start, "session-start")  # a failed try is no reason to drop it
    session.hook(start, "session-start")
    assert [e["data"]["piece"] for e in session.queued() if e["event"] == "verify-request"] == ["branch-one"]


def test_a_report_held_while_the_clock_was_behind_is_not_dropped(session: Session,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    sha = piece(session.repo, "branch-one", {"impl.txt": "fixed\n"})
    real = time.time_ns
    with monkeypatch.context() as m:
        m.setattr(time, "time_ns", lambda: real() - 2 * 86400 * 10**9)
        session.call("piece: media-upload\nImplement it.")
        session.stop(f"DONE {sha}")
    start = session.data("session_start_startup.json", session_id="s-next")
    with monkeypatch.context() as m:
        m.setattr(spooler, "_write_spool", lambda *a, **k: 1 / 0)
        session.hook(start, "session-start")
    session.hook(start, "session-start")
    assert [e["data"]["piece"] for e in session.queued() if e["event"] == "verify-request"] == ["branch-one"]


def test_a_start_from_when_the_clock_was_ahead_keeps_its_place(session: Session,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    prompt = "piece: media-upload\nImplement it."
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    real = time.time_ns
    with monkeypatch.context() as m:
        m.setattr(time, "time_ns", lambda: real() + 86400 * 10**9)
        session.launch(prompt)
    assert add(session.lead, "media-upload: another goal") == ["changed"]
    session.settle()  # recorded after the change it came before
    session.wrote(prompt)
    session.stop(f"DONE {sha}")
    session.settle()
    assert session.see("media-upload")[0] == "needs you" and session.see("next")[0] == "blocked"


def test_a_returned_calls_report_is_matched_as_the_re_run_reads_it(session: Session) -> None:
    """7: without the agent's id the texts were compared as they came; one newline more made two reports of one."""
    sha = piece(session.repo, "branch-one", {"impl.txt": "fixed\n"})
    prompt = "piece: media-upload\nImplement it."
    session.call(prompt)
    session.stop(f"DONE {sha}\n")  # no transcript yet
    data = session.data("post_tool_use_agent.json", tool_use_id="toolu_1")
    data["tool_input"]["prompt"] = prompt
    data["tool_response"].pop("agentId", None)
    data["tool_response"]["content"][0]["text"] = f"DONE {sha}"
    session.hook(data)
    assert [e["data"]["piece"] for e in session.queued() if e["event"] == "verify-request"] == ["media-upload"]


def test_an_end_the_spool_refused_is_recorded_by_the_return(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """7: the end left its mark before it was queued, so the return of the call did not record it again."""
    prompt = "piece: media-upload\nImplement it."

    def full(*args: Any, **more: Any) -> None:
        raise OSError("No space left on device")

    session.call(prompt)
    session.wrote(prompt)
    with monkeypatch.context() as m:
        m.setattr(spooler, "_write_spool", full)
        session.stop("I stopped.")
    session.returned(prompt, "I stopped.")
    session.settle()
    assert session.see("media-upload") == ("needs you", "subagent ended without DONE")


@pytest.mark.parametrize("by", ["prompt", "return"])
def test_a_held_end_the_spool_refused_is_tried_again(session: Session, monkeypatch: pytest.MonkeyPatch,
                                                     by: str) -> None:
    prompt = "piece: media-upload\nImplement it."

    def full(*args: Any, **more: Any) -> None:
        raise OSError("No space left on device")

    session.call(prompt)
    session.stop("I stopped.")
    session.wrote(prompt)
    with monkeypatch.context() as m:
        m.setattr(spooler, "_write_spool", full)
        if by == "prompt":
            session.hook(session.data("user_prompt_submit.json"), "notes")
        else:
            session.returned(prompt, "I stopped.")
    session.hook(session.data("user_prompt_submit.json"), "notes")
    assert [e["data"]["kind"] for e in session.queued()].count("ended") == 1


# --------------------------------------------------------------------------------------------------------- the brief

def _plan_lines(brief: str) -> list[str]:
    head, _, rest = brief.partition("\n## Plan ")
    return rest.split("\n\n")[0].splitlines()[1:] if rest else []


def test_the_plan_is_the_briefs_first_section_even_alone(world: World) -> None:
    from benchbook.hooks import boundary

    world.event("a", "launched")
    world.event("a", "ended", commit=None)
    brief = world.lead.brief(repo=world.repo)
    assert not boundary.is_empty(brief)
    titles = [line for line in brief.splitlines() if line.startswith("## ")]
    assert titles[0] == "## Plan (3 of 3 open)"
    assert [line.split(" (t:")[0] for line in _plan_lines(brief)] == ["- needs you: a", "- ready: c", "- blocked: b",
                                                                          plan.IN_FULL]
    # a branch's scope does not narrow it, and the summary after a compaction starts with it
    scoped = world.lead.brief(repo=world.repo, tags=["file:elsewhere/"])
    assert len(_plan_lines(scoped)) == 4
    kept = boundary.compact_paragraph(scoped)
    assert "Plan: needs you: a" in kept and "blocked: b" in kept


def test_the_budget_trims_the_plan_last(world: World) -> None:
    for i in range(8):
        world.impl.propose_claim("observation", f"Finding {i} " + "x" * 100, tags=["out-of-scope"])
    seen = []
    for budget in (4000, 300, 250, 200, 170, 150):
        try:
            brief = world.lead.brief(budget_tokens=budget, repo=world.repo)
        except ValidationFailed:  # too small for the header and footer
            break
        seen.append((brief.count('"Finding '), sum(line.startswith("- ") for line in _plan_lines(brief))))
    assert seen[0] == (8, 3) and (0, 3) in seen  # every other line goes before the plan's first
    assert all(shown == 3 for findings, shown in seen if findings)


def test_a_worker_and_a_project_without_a_plan_see_none(world: World, db_url: str) -> None:
    assert _plan_lines(world.impl.brief(repo=world.repo)) == []
    plan.cancel(world.lead, ["a", "b", "c"])
    assert "## Plan" not in world.lead.brief(repo=world.repo)


def test_a_quiet_plan_is_counted_and_a_long_one_is_not(world: World) -> None:
    days = 4 * 24 * 60
    ours = f"project_id = '{world.project}'"
    world.age("tasks", ours, days)
    world.event("c", "launched", minutes=days)
    world.event("c", "ended", minutes=days, commit=None)
    brief = world.lead.brief(repo=world.repo)
    assert _plan_lines(brief) == ["(3 older than 3 days: benchbook plan)"]
    world.event("a", "launched")  # the plan goes on: what nobody started is still its work, c is an old matter
    assert [line.split(" (t:")[0] for line in _plan_lines(world.lead.brief(repo=world.repo))] == [
        "- running: a", "- blocked: b", plan.IN_FULL, "(1 older than 3 days: benchbook plan)"]


def test_a_verdict_of_now_makes_an_old_plan_current(world: World) -> None:
    """External review of PR #85, 8: only the report's age counted, and the title said 0 of 0 open."""
    days = 4 * 24 * 60
    sha = world.commit("a")
    claim = world.report("a", sha)
    world.age("tasks", f"project_id = '{world.project}'", days)
    world.age("claims", f"project_id = '{world.project}'", days)
    assert "## Plan (0 of 3 open)" in world.lead.brief(repo=world.repo)
    run = attempt(world.rerun, "a", status="ok", sha=sha)
    human = agent(world.db_url, world.project, "human", "human")
    for status in ("supported", "verified"):
        human.decide(claim, status, "human", "re-run passed", [run.experiment_id])
    brief = world.lead.brief(repo=world.repo)
    assert "## Plan (3 of 3 open)" in brief
    assert [line.split(" (t:")[0] for line in _plan_lines(brief)] == ["- to merge: a", "- ready: b", "- ready: c",
                                                                          plan.IN_FULL]


def test_a_finished_plan_says_so_for_a_while(world: World) -> None:
    plan.cancel(world.lead, ["b", "c"])
    sha = world.commit("a")
    _verify(world.db_url, world.project, "a", sha)
    world.merge(sha)
    assert _plan_lines(world.lead.brief(repo=world.repo)) == ["- every piece is merged (1)"]


def test_the_session_start_teaches_the_plan(session: Session) -> None:
    given = context(session.hook(session.data("session_start_startup.json"), "session-start"))
    assert "plan add" in given and "`piece: <name>`" in given
    assert "a later session has only the card" in given  # the first pilot's cards named the functions and no signature
    assert "## Plan (2 of 2 open)" in given and len(given) <= 6000


# ------------------------------------------------------------------------------------------------- what can start now

def test_a_verified_piece_announces_the_next_once(session: Session) -> None:
    from benchbook.hooks import merge_gate

    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    session.launch("piece: media-upload\nImplement it.")
    session.wrote("piece: media-upload\nImplement it.")
    session.stop(f"DONE {sha}")
    session.settle()
    gate = merge_gate.decide({"session_id": "s-plan", "cwd": str(session.repo), "tool_name": "Bash",
                              "tool_input": {"command": "git merge --no-ff media-upload"}}, wait=1)
    assert gate is not None and "permissionDecision" not in gate["hookSpecificOutput"]  # the verdict still reads clean
    prompt = session.data("user_prompt_submit.json")
    given = context(session.hook(prompt, "notes"), "UserPromptSubmit")
    assert given.endswith("benchbook plan: now ready: next (merge media-upload first, or branch from it)")
    session.stop(f"DONE {sha}")  # the same report again
    session.settle()
    assert "now ready" not in session.hook(prompt, "notes")


def test_the_announcement_follows_the_verdict(session: Session) -> None:
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    session.wrote("piece: media-upload\nImplement it.")
    session.stop(f"DONE {sha}")
    session.settle()
    given = context(session.hook(session.data("user_prompt_submit.json"), "notes"), "UserPromptSubmit")
    assert given.index("re-run passed") < given.index("now ready: next")


def test_merged_is_read_where_the_lead_merges(session: Session, tmp_path: Path) -> None:
    """2.1.358: the SubagentStop of a subagent with its own worktree has that worktree as cwd."""
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    own = tmp_path / "agent-worktree"
    git(session.repo, "worktree", "add", "-q", str(own), "media-upload")
    session.wrote("piece: media-upload\nImplement it.")
    session.stop(f"DONE {sha}", cwd=str(own))
    session.settle()
    given = context(session.hook(session.data("user_prompt_submit.json"), "notes"), "UserPromptSubmit")
    assert "now ready: next (merge media-upload first" in given


def test_nothing_is_announced_for_a_failure_or_a_piece_that_still_waits(session: Session) -> None:
    add(session.lead, "other: goal\nnext: goal | after: media-upload, other")
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    bad = piece(session.repo, "other", {"impl.txt": "broken\n"})
    for name, commit in (("media-upload", sha), ("other", bad)):
        session.wrote(f"piece: {name}\nImplement it.")
        session.stop(f"DONE {commit}")
        session.settle()
    given = context(session.hook(session.data("user_prompt_submit.json"), "notes"), "UserPromptSubmit")
    assert "re-run passed" in given and "re-run failed" in given and "now ready" not in given


def test_an_announcement_that_fails_keeps_the_verdict(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: Any) -> Any:
        raise RuntimeError("injected")

    monkeypatch.setattr(plan, "now_ready", broken)
    sha = piece(session.repo, "media-upload", {"impl.txt": "fixed\n"})
    session.wrote("piece: media-upload\nImplement it.")
    session.stop(f"DONE {sha}")
    session.settle()
    given = context(session.hook(session.data("user_prompt_submit.json"), "notes"), "UserPromptSubmit")
    assert "re-run passed" in given
