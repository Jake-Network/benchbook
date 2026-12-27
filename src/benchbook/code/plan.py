"""The lead's plan: the pieces it will hand to subagents, written once with `benchbook plan add`.

A card is a task tagged `plan` with spec {"piece", "detail", "paths", "after"}; its title is the goal. It adds no table
and no status. Two choices keep it apart from other tasks:

- max_attempts is 0, so next_task and v_open_tasks, which take tasks with attempts left, never hand a card to a worker.
- It does not carry the tags `piece` or `piece:<name>`: those find the tasks of `piece start` (path occupancy, the
  brief's scope), and a card nobody started is none of them.

`after` holds names, not task ids: a prerequisite counts once it is verified or merged, not when a worker says done, and
cards may name each other in any order. A changed card is cancelled and added again in one transaction, because a task's
title and spec do not change (guard_task); what happened to a piece is found by its name, so nothing is lost.

A card's state is not stored. board() works it out from the subagents' starts and ends (task_events `launched` and
`ended`, paired by subagent id: a wall clock that steps would pair them wrongly), the completions and their re-runs
(status.PIECE_STATES, as `benchbook status` counts them) and whether HEAD has the commit (the code brief's merge_mark
and MergedPasses). Those rules are called, not copied: status, the brief and the plan must not disagree about a
piece."""
from __future__ import annotations

import os
import re
import textwrap
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

import psycopg

from ..core import globs
from ..core.ids import short
from ..errors import BenchbookError, ValidationFailed

# events of a card; detail: agent (not launching), session, call (launching, launched), commit (ended)
from ..hooks.plan_events import ENDED, LAUNCHED, LAUNCHING, RESUMED
from .pieces import PIECE_LEASE, check_name
from .status import PIECE_STATES, status_params

if TYPE_CHECKING:
    from ..core.ledger import Ledger
    from ..core.models import Task
    from ..packs.code.brief import Patches

PLAN_TAG = "plan"
REPLACED = "replaced by plan add"
MAX_GOAL = 300
MAX_DETAIL = 8000
_HEAD = re.compile(r"(\S+?):\s+(.+)")
_FIELD = re.compile(r"\s*\|\s*(?=(?:paths|after)\s*:)", re.IGNORECASE)
_NO_FIELD = re.compile(r"\|\s*(?:paths?|after)\b[^|]*", re.IGNORECASE)  # what _FIELD leaves of a field written wrong
FORMAT = "write each piece as `name: goal | paths: a/*, b.py | after: other`, its requirements in full indented below"


@dataclass(frozen=True)
class Card:
    piece: str
    goal: str
    detail: str = ""
    paths: list[str] = field(default_factory=list)
    after: list[str] = field(default_factory=list)

    @classmethod
    def of(cls, task: Task) -> Card:
        s = task.spec
        return cls(str(s.get("piece")), task.title, str(s.get("detail") or ""), list(s.get("paths") or []),
                   list(s.get("after") or []))

    def spec(self) -> dict[str, Any]:
        return {"piece": self.piece, "detail": self.detail, "paths": self.paths, "after": self.after}


@dataclass(frozen=True)
class Added:
    piece: str
    task: str
    change: str  # added, changed or unchanged


def parse(text: str) -> list[Card]:
    """The cards in TEXT. Every problem is reported at once, so the lead corrects its input in one go."""
    blocks: list[tuple[int, str, list[str]]] = []
    problems: list[str] = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip() and not line[0].isspace():
            blocks.append((n, line.strip(), []))
        elif blocks:
            blocks[-1][2].append(line)
        elif line.strip():
            problems.append(f"line {n}: indented text before any piece; {FORMAT}")
    cards: list[Card] = []
    for n, head, body in blocks:
        try:
            cards.append(_card(head, body))
        except ValidationFailed as e:
            problems += [f"line {n}: {p}" for p in e.problems]
    seen: set[str] = set()
    for c in cards:
        if c.piece in seen:
            problems.append(f"{c.piece}: named twice")
        seen.add(c.piece)
    if not blocks and not problems:
        problems.append(f"no pieces given; {FORMAT}")
    if problems:
        raise ValidationFailed(problems)
    return cards


def _card(head: str, body: Sequence[str]) -> Card:
    m = _HEAD.fullmatch(head)
    if m is None:
        raise ValidationFailed([f"{head[:80]!r} is not `name: goal`; {FORMAT}"])
    piece = check_name(m[1])
    goal, *rest = _FIELD.split(m[2])
    values: dict[str, list[str]] = {}
    problems: list[str] = []
    if "," in piece:
        problems.append(f"{piece}: a name in a plan has no comma (after: separates names with one)")
    for part in (goal, *rest):
        if slip := _NO_FIELD.search(part):  # kept as text it would lose the order without a word
            problems.append(f"{piece}: {slip[0].strip()[:80]!r} is not a field; write `| paths: ...` or `| after: ...`")
    for part in rest:
        key, _, value = part.partition(":")
        key = key.strip().lower()
        if key in values:
            problems.append(f"{piece}: {key} is given twice")
        values[key] = list(dict.fromkeys(x.strip() for x in value.split(",") if x.strip()))
    goal = goal.strip()
    if not goal or goal.lower().startswith(("paths:", "after:")):
        problems.append(f"{piece}: no goal")
    if len(goal) > MAX_GOAL:
        problems.append(f"{piece}: the goal is over {MAX_GOAL} characters; put the requirements on indented lines")
    detail = textwrap.dedent("\n".join(body)).strip()
    if len(detail) > MAX_DETAIL:
        problems.append(f"{piece}: the requirements are over {MAX_DETAIL} characters")
    paths = values.get("paths", [])
    problems += [f"{piece}: paths: {p}" for p in globs.invalid_patterns(paths, max_length=500)]
    if problems:
        raise ValidationFailed(problems)
    return Card(piece, goal, detail, paths, values.get("after", []))


def _check_order(cards: dict[str, Card], given: Iterable[str]) -> None:
    """Refuse an `after` that names no card and a cycle, over the whole plan as it would be."""
    problems = [f"{name}: after {a}, which is not in the plan" for name in given for a in cards[name].after
                if a not in cards]
    if not problems:
        done: set[str] = set()
        for start in cards:  # depth first, without recursion: a plan may be one long chain
            path: list[str] = []
            stack: list[tuple[str, bool]] = [(start, False)]
            while stack and not problems:
                name, leaving = stack.pop()
                if leaving:
                    path.pop()
                    done.add(name)
                elif name in path:
                    problems.append("after makes a cycle: " + " -> ".join([*path[path.index(name):], name]))
                elif name not in done:
                    path.append(name)
                    stack += [(name, True), *((a, False) for a in cards[name].after if a in cards)]
    if problems:
        raise ValidationFailed(problems)


def _require_code(lg: Ledger) -> None:
    if lg.pack.name != "code":
        raise BenchbookError(f"a plan needs the code pack (benchbook init --pack code); {lg.project_id} uses "
                             f"{lg.pack.name}. Experiments are planned with benchbook task add")


def open_cards(conn: psycopg.Connection[Any], project: str) -> dict[str, Task]:
    """The plan's cards by piece name, in the order the pieces were first planned (a change keeps a piece's place)."""
    from ..core.models import Task

    rows = conn.execute(
        "SELECT t.*, (SELECT min(e.id) FROM benchbook.tasks o JOIN benchbook.task_events e ON e.task_id = o.id"
        " WHERE o.project_id = t.project_id AND %(tag)s = ANY(o.tags) AND o.spec ->> 'piece' = t.spec ->> 'piece')"
        " AS first FROM benchbook.tasks t WHERE t.project_id = %(p)s AND t.status = 'open' AND %(tag)s = ANY(t.tags)"
        " AND t.spec ? 'piece' ORDER BY first, t.id", {"p": project, "tag": PLAN_TAG}).fetchall()
    out: dict[str, Task] = {}
    for r in rows:
        r.pop("first")
        out[str(r["spec"]["piece"])] = Task(**r)
    return out


def _last_cards(conn: psycopg.Connection[Any], project: str, names: Sequence[str]) -> dict[str, Card]:
    """The newest card of each name, a cancelled one too."""
    from ..core.models import Task

    rows = conn.execute(
        "SELECT DISTINCT ON (t.spec ->> 'piece') t.* FROM benchbook.tasks t"
        " JOIN benchbook.task_events e ON e.task_id = t.id AND e.event = 'created'"
        " WHERE t.project_id = %s AND %s = ANY(t.tags) AND t.spec ->> 'piece' = ANY(%s::text[])"
        " ORDER BY t.spec ->> 'piece', e.id DESC", (project, PLAN_TAG, list(names))).fetchall()
    return {str(r["spec"]["piece"]): Card.of(Task(**r)) for r in rows}


def add(lg: Ledger, cards: Sequence[Card], repo: Path | None = None) -> list[Added]:
    """Put CARDS in the plan. A card as it already is stays; one that differs replaces the old. Nothing is written when
    any card is refused. The intent lock serialises it with every other plan change of the project.

    What happened to a piece is found by its name, so new work under the name of finished work would count as done
    before anyone started it. Such a card is refused; repo: the checkout that says what is merged."""
    _require_code(lg)
    lg._require_decider()
    with lg._intent_transaction() as conn:
        last = _last_cards(conn, lg.project_id, [c.piece for c in cards])
        new_work = {c.piece for c in cards if (old_card := last.get(c.piece)) is None
                    or (old_card.goal, old_card.detail) != (c.goal, c.detail)}
        current = open_cards(conn, lg.project_id)
        plan = {name: Card.of(t) for name, t in current.items()} | {c.piece: c for c in cards}
        _check_order(plan, [c.piece for c in cards])
        out = []
        for c in cards:
            old = current.get(c.piece)
            if old is not None and Card.of(old) == c:
                out.append(Added(c.piece, old.short_id, "unchanged"))
                continue
            if old is not None:
                lg._cancel_task(conn, old.id, REPLACED)
            tid = lg._create_task(conn, {"title": c.goal, "spec": c.spec(), "tags": [PLAN_TAG], "max_attempts": 0})
            out.append(Added(c.piece, short("task", tid), "added" if old is None else "changed"))
        done = [i for i in board(lg, repo, conn=conn).items if i.piece in new_work and i.state in (MERGED, TO_MERGE)] \
            if new_work else []
        if done:
            raise ValidationFailed([f"{i.piece}: already {i.note or i.state}, and what is added under its name would "
                                    "count as done; give the new work another name" for i in done])
        return out


def cancel(lg: Ledger, names: Sequence[str], reason: str = "") -> list[Task]:
    """Take NAMES out of the plan. Refused while a card that stays names one in `after`: it would wait for good."""
    _require_code(lg)
    lg._require_decider()
    with lg._intent_transaction() as conn:
        current = open_cards(conn, lg.project_id)
        names = list(dict.fromkeys(names))
        problems = [f"{n}: not in the plan" for n in names if n not in current]
        problems += [f"{n}: {name} comes after it; cancel both, or add {name} again without it" for n in names
                     for name, t in current.items() if name not in names and n in Card.of(t).after]
        if problems:
            raise ValidationFailed(problems)
        return [lg._cancel_task(conn, current[n].id, reason or "cancelled in the plan") for n in names]


def record_event(data: dict[str, Any], project: str, receipt: UUID) -> str:
    """A queued start or end (hooks/plan_events.py) as an event of the piece's card. Skipped without a card: a prompt
    may name a piece nobody planned."""
    from .. import config
    from ..core.ledger import Ledger
    from ..hooks import spooler

    kind, piece, agent, commit = data["kind"], data["piece"], data.get("agent"), data.get("commit")
    who = data.get("call") if kind == LAUNCHING else agent
    if kind not in (LAUNCHING, LAUNCHED, RESUMED, ENDED) or not isinstance(piece, str) or not isinstance(who, str):
        raise ValueError("invalid plan event")
    lg = Ledger.open(project=project, agent=config.default_agent("hook"), role="harness")
    if lg.token is not None:
        spooler.remember_writer(project, lg.agent)
    with lg._intent_transaction() as conn:
        card = open_cards(conn, project).get(piece)
        if card is None:
            return "skipped:not in the plan"
        if conn.execute("SELECT 1 FROM benchbook.task_events e JOIN benchbook.tasks t ON t.id = e.task_id"
                        " WHERE t.project_id = %s AND e.detail ->> 'receipt' = %s", (project, str(receipt))).fetchone():
            return "skipped:already recorded"  # the entry was not removed after it was recorded
        more = {key: data[key] for key in ("agent", "session", "call") if isinstance(data.get(key), str)}
        lg._event(conn, card.id, kind, {"receipt": str(receipt), **more,
                                        **({"commit": commit} if kind == ENDED else {})})
    return f"recorded:{kind}"


def now_ready(lg: Ledger, piece: str, repo: Path | None) -> list[Item]:
    """The planned pieces that can start and come after PIECE, which has just been verified."""
    with lg._conn() as conn:
        after = {name for name, t in open_cards(conn, lg.project_id).items() if piece in Card.of(t).after}
    return [i for i in board(lg, repo).items if i.piece in after and i.state == READY] if after else []


def show(lg: Ledger, piece: str, repo: Path | None = None) -> dict[str, Any]:
    """One card in full, with its state."""
    from ..core.results import snapshot

    _require_code(lg)
    with snapshot(lg) as conn:
        task = open_cards(conn, lg.project_id).get(piece)
        if task is None:
            raise BenchbookError(f"{piece} is not in the plan (benchbook plan)")
        i = next(i for i in board(lg, repo, conn=conn).items if i.piece == piece)
    c = Card.of(task)
    return {"piece": c.piece, "task": task.short_id, "goal": c.goal, "state": i.state, "note": i.note,
            "attempts": i.attempts, "commit": i.commit, "paths": c.paths, "after": c.after, "detail": c.detail}


def render_card(data: dict[str, Any]) -> str:
    lines = [f"{data['piece']}  {data['task']}  {data['goal']}",
             f"state: {data['state']}" + (f" ({data['note']})" if data["note"] else "")]
    lines += [f"{key}: {', '.join(data[key])}" for key in ("paths", "after") if data[key]]
    return "\n".join(lines + ([textwrap.indent(data["detail"], "  ")] if data["detail"] else []))


# ------------------------------------------------------------------------------------------ what became of the pieces

NEEDS_YOU, TO_MERGE, RUNNING, CHECKING = "needs you", "to merge", "running", "checking"
READY, BLOCKED = "ready", "blocked"
MERGED, CANCELLED = "merged", "cancelled"
STATES = (NEEDS_YOU, TO_MERGE, RUNNING, CHECKING, READY, BLOCKED, MERGED, CANCELLED)  # the order they are listed in
IN_FULL = "(a piece's requirements: benchbook plan show NAME)"  # for the lead that is about to hand one on
CALL = "call:"  # stands before the id of an Agent call whose subagent is not known
OVERDUE = timedelta(seconds=PIECE_LEASE)  # a subagent without an end for this long is the lead's to look at
RERUN_WAIT = timedelta(minutes=30)  # a report without a re-run result for this long, too (an initial guess)

EVENTS = """
SELECT t.spec ->> 'piece' AS piece, e.event, e.detail, e.created_at
FROM benchbook.task_events e JOIN benchbook.tasks t ON t.id = e.task_id
WHERE t.project_id = %(project)s AND 'plan' = ANY(t.tags) AND e.event IN ('launching', 'launched', 'resumed', 'ended')
  AND t.spec ->> 'piece' = ANY(%(names)s::text[])
ORDER BY e.id
"""
# Each piece at the commit and in the state benchbook status counts it.
REPORTS = PIECE_STATES + """
SELECT p.piece, p.state, l.commit, l.created_at AS reported_at, s.status, s.n_support, s.n_refute, f.metrics
FROM pieces p JOIN latest l USING (piece) LEFT JOIN refuted f USING (piece)
JOIN benchbook.v_claim_status s ON s.project_id = %(project)s AND s.id = l.id
WHERE p.piece = ANY(%(names)s::text[])
"""
# Every commit reported for a piece, whatever became of the report: a `DONE` of one of them is no longer waiting for its
# re-run to record it.
REPORTED_COMMITS = """
SELECT payload ->> 'piece' AS piece, array_agg(DISTINCT payload ->> 'commit') AS commits FROM benchbook.claims
WHERE project_id = %(project)s AND kind = 'completion' AND payload ->> 'commit' IS NOT NULL
  AND payload ->> 'piece' = ANY(%(names)s::text[])
GROUP BY 1
"""


@dataclass
class Item:
    """One piece of the plan and what became of it."""

    piece: str
    task: str
    goal: str
    state: str
    note: str = ""
    attempts: int = 0
    commit: str | None = None
    active_at: datetime | None = None  # the newest record about it


@dataclass
class Board:
    items: list[Item]  # in STATES order; merged and cancelled last
    head_known: bool  # False outside a checkout: nothing can be called merged there

    def count(self, state: str) -> int:
        return sum(i.state == state for i in self.items)

    @property
    def open(self) -> list[Item]:
        return [i for i in self.items if i.state not in (MERGED, CANCELLED)]


@dataclass
class _Facts:
    """What the ledger has about one piece."""

    events: list[tuple[str, str, str | None, datetime]] = field(default_factory=list)  # event, agent, commit, when
    sessions: dict[str, str] = field(default_factory=dict)  # agent: the session that launched or last resumed it
    report: dict[str, Any] | None = None
    commits: list[str] = field(default_factory=list)

    @classmethod
    def of(cls, rows: Sequence[dict[str, Any]]) -> _Facts:
        """rows: the piece's EVENTS. A call (`launching`) goes by its subagent's id once the launch has named it. One
        that never was is a session cut off, or a call that was refused or interrupted: it stands for a subagent only
        while nothing was started for the piece after it."""
        ran = {d["call"]: str(d["agent"]) for r in rows if r["event"] == LAUNCHED and (d := r["detail"]).get("call")}
        starts = [i for i, r in enumerate(rows) if r["event"] != ENDED]
        f = cls()
        for i, r in enumerate(rows):
            d = r["detail"]
            who = str(d.get("agent"))
            if r["event"] == LAUNCHING:
                if d["call"] not in ran and i != starts[-1]:
                    continue
                who = ran.get(d["call"], CALL + d["call"])
            f.events.append((r["event"], who, d.get("commit"), r["created_at"]))
            if d.get("session"):
                f.sessions[who] = str(d["session"])
        return f

    @property
    def subagents(self) -> list[str]:
        """The lead's own, in the order they were launched. A subagent's subagent may end with the piece's name in its
        prompt too, but the lead's hooks saw no launch of it."""
        return list(dict.fromkeys(who for event, who, _, _ in self.events if event != ENDED))

    @property
    def ends(self) -> list[tuple[str | None, datetime]]:
        own = self.subagents
        return [(commit, at) for event, who, commit, at in self.events if event == ENDED and who in own]

    @property
    def running(self) -> list[tuple[str, datetime]]:
        """The subagents without an end since they last went on. A launch can be recorded after the end (a foreground
        subagent), so only a resume starts one that has ended."""
        since: dict[str, datetime | None] = {}
        for event, who, _, at in self.events:
            if event == ENDED:
                since[who] = None
            elif event == RESUMED or who not in since:
                since[who] = at
        return [(who, start) for who in self.subagents if (start := since[who]) is not None]

    def by_hand(self, since: datetime) -> bool:
        """Whether the piece's report is the lead's own work of after SINCE: a commit no subagent gave as done, which it
        verified itself. It then says more than a subagent that ended without one, or never ended. A re-run of an
        earlier subagent's commit is not that: it can be recorded when the next one has already started."""
        r = self.report
        return r is not None and r["reported_at"] > since and not any(
            commit and str(r["commit"]).startswith(commit) for event, _, commit, _ in self.events if event == ENDED)

    @property
    def unreported(self) -> str | None:
        """The commit the last subagent to end gave as done, while no completion of the piece names it: its re-run has
        not recorded it yet, so the older report's result says nothing about it."""
        ref, at = self.ends[-1] if self.ends else (None, None)
        if ref is None or at is None or any(c.startswith(ref) for c in self.commits) or self.by_hand(at):
            return None
        return ref


def board(lg: Ledger, repo: Path | None, *, conn: Any = None, patches: Patches | None = None,
          history: Sequence[str] | None = None, everything: bool = False) -> Board:
    """The plan as the ledger and the checkout at REPO have it now. everything: cancelled cards too. conn: a transaction
    to read in; patches, history (merged_commits): the brief's, which shares its git calls and their time budget."""
    from ..core.results import snapshot
    from ..packs.code.brief import RERUN_ATTEMPTS, MergedPasses, merge_mark, merged_commits
    from ..packs.code.brief import Patches as NewPatches

    if conn is None:
        with snapshot(lg) as own:
            return board(lg, repo, conn=own, patches=patches, history=history, everything=everything)
    tasks = open_cards(conn, lg.project_id)
    cancelled = _cancelled(conn, lg.project_id, tasks) if everything else []
    if not tasks:
        return Board(cancelled, repo is not None)
    cards = {name: Card.of(t) for name, t in tasks.items()}
    params = {**status_params(conn, lg.project_id), "names": list(tasks)}
    events: dict[str, list[dict[str, Any]]] = {name: [] for name in tasks}
    latest: str | None = None
    for r in conn.execute(EVENTS, params):
        events[r["piece"]].append(r)
        if r["event"] != ENDED and r["detail"].get("session"):
            latest = str(r["detail"]["session"])
    facts = {name: _Facts.of(rows) for name, rows in events.items()}
    # The session asking, in the hooks' environment and the Bash tool's (2.1.358). A person's terminal has none: there
    # the one that last started a subagent is the one at work.
    here = os.environ.get("CLAUDE_CODE_SESSION_ID") or latest
    for r in conn.execute(REPORTS, params):
        facts[r["piece"]].report = r
    for r in conn.execute(REPORTED_COMMITS, params):
        facts[r["piece"]].commits = r["commits"]
    now: datetime = conn.execute("SELECT now() AS t").fetchone()["t"]

    reports = {name: f.report for name, f in facts.items() if f.report is not None}
    attempts: dict[str, list[dict[str, Any]]] = {}
    in_head: set[str] = set()  # pieces whose reported commit HEAD has
    passed: set[str] = set()  # of those, the ones with nothing left to decide
    if undecided := [n for n, r in reports.items() if r["state"] == "rerun_undecided"]:
        for a in conn.execute(RERUN_ATTEMPTS, (lg.project_id, undecided, [reports[n]["commit"] for n in undecided])):
            if reports[a["piece"]]["commit"] == a["commit"]:
                attempts.setdefault(a["piece"], []).append(a["metrics"] or {})
    if history is None:
        history = merged_commits(repo) if repo is not None and reports else []
    if repo is not None and history:
        patches = patches or NewPatches(repo)
        rule = MergedPasses(repo, patches, history) if undecided else None
        for name, r in reports.items():
            if r["commit"] in history or merge_mark(repo, r["commit"], patches) or _same_files(patches, r["commit"]):
                in_head.add(name)
            if r["state"] == "verified" and name in in_head or rule is not None and rule(r, attempts.get(name, [])):
                passed.add(name)

    # What a later piece waits for: a merge without a verdict counts too, or a lead that merges first would block it.
    met = in_head | {n for n, r in reports.items() if r["state"] == "verified"}

    def waiting(name: str) -> tuple[list[str], list[str]]:
        after = cards[name].after
        return [a for a in after if a not in met], [a for a in after if a in met and a not in in_head]

    items = []
    for name, task in tasks.items():
        f = facts[name]
        state, note = _state(f, now, here, name in passed, attempts.get(name, []), partial(waiting, name))
        times = [task.created_at, *(at for *_, at in f.events), *([f.report["reported_at"]] if f.report else [])]
        tries = len(f.subagents)
        if tries > 1 and state in (NEEDS_YOU, RUNNING, CHECKING):
            note += f", attempt {tries}"
        items.append(Item(name, task.short_id, cards[name].goal, state, note, tries,
                          f.report["commit"] if f.report else None, max(times)))
    items.sort(key=lambda i: STATES.index(i.state))  # stable: within a state, the plan's order
    return Board(items + cancelled, bool(history) if reports else repo is not None)


def _same_files(patches: Patches, commit: str) -> bool:
    """Whether HEAD has every file the commit's branch changed as the commit has it: a squash, which leaves neither the
    commit nor its patches. Once a later commit changes one of them this no longer holds (docs/code-plan.md)."""
    base = patches._run("merge-base", "HEAD", commit)
    changed = patches._run("diff", "--name-only", "--no-renames", "-z", base.strip(), commit) if base else None
    files = [f":(literal){name}" for name in (changed or "").split("\0") if name]
    return bool(files) and patches._run("diff", "--name-only", "--no-renames", commit, "HEAD", "--", *files) == ""


def _state(f: _Facts, now: datetime, here: str | None, merged: bool, attempts: list[dict[str, Any]],
           waiting: Callable[[], tuple[list[str], list[str]]]) -> tuple[str, str]:
    """(state, note) of one piece: the first rule that holds. here: the session at work."""
    from ..packs.code.brief import clip, rerun_reason

    alive = f.running
    # A session that was cut off took its subagents with it and left no end. The next one cannot tell that from a
    # session still open beside it, so it is told whose the subagent is instead of being left to wait for it.
    elsewhere = bool(alive and here and f.sessions.get(alive[-1][0], here) != here)
    r = f.report
    # Its start is behind the piece: the lead did the work itself, or a commit the gone session's subagent left has been
    # reported since, by its hook too.
    settled = bool(alive) and r is not None and (
        f.by_hand(alive[-1][1]) or elsewhere and r["reported_at"] > alive[-1][1])
    if alive and not elsewhere and not settled and now - alive[-1][1] < OVERDUE:
        # its session may be asking (after a refusal), or the subagent itself through `plan show`
        open_call = "; launch it again if the Agent call was refused or interrupted"
        return RUNNING, _for(now - alive[-1][1]) + (open_call if alive[-1][0].startswith(CALL) else "")
    if f.unreported:
        waited = now - f.ends[-1][1]
        if waited < RERUN_WAIT:
            return CHECKING, f"re-run of {f.unreported[:7]}, {_for(waited)}"
        return NEEDS_YOU, f"no re-run result of {f.unreported[:7]} for {_for(waited)} (benchbook status)"
    if merged:
        return MERGED, ""
    if alive and alive[-1][0] == f.subagents[-1] and not settled:
        if elsewhere:
            return NEEDS_YOU, (f"started {_for(now - alive[-1][1])} ago in another session. If that is gone: launch it "
                               "again, or benchbook check verify a commit it left (git worktree list)")
        return NEEDS_YOU, f"subagent has not ended for {_for(now - alive[-1][1])}"
    if f.ends and not f.ends[-1][0] and not settled and not f.by_hand(f.ends[-1][1]):
        return NEEDS_YOU, "subagent ended without DONE"
    if r is None:
        if f.ends:  # its commit was reported, and no report of it stands
            return NEEDS_YOU, "its report was retracted"
        missing, unmerged = waiting()
        if missing:
            return BLOCKED, "after " + ", ".join(missing)
        return READY, f"merge {', '.join(unmerged)} first, or branch from it" if unmerged else ""
    at = str(r["commit"])[:7]
    if r["state"] == "verified":
        return TO_MERGE, f"verified at {at}"
    if r["state"] == "reported_only":
        waited = now - r["reported_at"]
        if waited < RERUN_WAIT:
            return CHECKING, f"re-run of {at}, {_for(waited)}"
        return NEEDS_YOU, f"no re-run result of {at} for {_for(waited)} (benchbook check verify)"
    if r["state"] == "rerun_undecided":
        return NEEDS_YOU, f"re-run of {at}: {rerun_reason(r['status'], attempts)}"
    if r["state"] == "rerun_base":
        return NEEDS_YOU, f"re-run of {at} fails at its base too"
    if r["state"] == "rerun_environment":
        return NEEDS_YOU, f"re-run of {at} failed, environment suspected (benchbook check reverify)"
    signature = (r["metrics"] or {}).get("failure_signature")
    if r["metrics"] is None:
        return NEEDS_YOU, f"re-runs of {at} disagree"
    return NEEDS_YOU, f"re-run of {at} failed" + (f" ({clip(signature, 100)})" if signature else "")


def _for(d: timedelta) -> str:
    minutes = max(0, int(d.total_seconds())) // 60
    return f"{minutes}m" if minutes < 60 else f"{minutes // 60}h" if minutes < 2880 else f"{minutes // 1440}d"


def _cancelled(conn: Any, project: str, tasks: dict[str, Task]) -> list[Item]:
    """The cards a lead took out, not those a changed card replaced."""
    rows = conn.execute(
        "SELECT DISTINCT ON (t.spec ->> 'piece') t.spec ->> 'piece' AS piece, t.id, t.title,"
        " e.detail ->> 'reason' AS why, e.created_at"
        " FROM benchbook.tasks t JOIN benchbook.task_events e ON e.task_id = t.id AND e.event = 'cancelled'"
        " WHERE t.project_id = %s AND 'plan' = ANY(t.tags) AND e.detail ->> 'reason' IS DISTINCT FROM %s"
        " ORDER BY t.spec ->> 'piece', e.id DESC", (project, REPLACED)).fetchall()
    return [Item(r["piece"], short("task", r["id"]), r["title"], CANCELLED, r["why"] or "", active_at=r["created_at"])
            for r in rows if r["piece"] not in tasks]


def item_line(i: Item, width: int = 0) -> str:
    return f"{i.piece:<{width}}  {i.task}  {i.note or i.goal}".rstrip()


def render(b: Board, everything: bool = False) -> str:
    counts = [f"{len(b.open)} open", *([f"{n} need{'s' if n == 1 else ''} you"] if (n := b.count(NEEDS_YOU)) else []),
              *(f"{n} {s}" for s in (MERGED, CANCELLED) if (n := b.count(s)))]
    if not b.items:
        return "plan: empty (benchbook plan add reads the pieces from stdin)"
    head = "plan: " + ", ".join(counts) + ("" if b.head_known else " (not in a checkout: merges are not known)")
    items = b.items if everything else b.open
    width = max((len(i.piece) for i in items), default=0)
    lines = [head, *(f"{i.state:<9}  {item_line(i, width)}" for i in items)]
    if any(i.state in (READY, BLOCKED) for i in items):
        lines.append(IN_FULL)
    return "\n".join(lines)
