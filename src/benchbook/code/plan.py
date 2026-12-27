"""The lead's plan: the pieces it will hand to subagents, written once with `benchbook plan add`.

A card is a task tagged CARD_TAG with spec {"piece", "detail", "paths", "after"}; its title is the goal. It adds no
table and no status. IS_CARD is the one test for a card, in every query, and the tag is reserved (Ledger.create_tasks).
Two choices keep it apart from other tasks:

- max_attempts is 0, so next_task and v_open_tasks, which take tasks with attempts left, never hand a card to a worker.
- It does not carry the tags `piece` or `piece:<name>`: those find the tasks of `piece start` (path occupancy, the
  brief's scope), and a card nobody started is none of them.

`after` holds names, not task ids: a prerequisite counts once it is verified or merged, not when a worker says done, and
cards may name each other in any order. A changed card is cancelled and added again in one transaction, because a task's
title and spec do not change (guard_task); what happened to a piece is found by its name, so nothing is lost.

A card's state is not stored. board() works it out in two steps. _choose picks the one commit that speaks for the piece:
the one its last try gave as done, or one the lead verified itself since. Then that commit's reports and re-runs are
judged by the rules of `benchbook status` (status.CHOSEN_STATES) and looked up in HEAD by the code brief's (merge_mark,
MergedPasses). So the verdict of an earlier try, however late it comes, never stands for a later one, and a verdict of
before the card's requirements changed never for the new ones.

What a piece of work was begun for, and what the lead chose, are events of the card like its changes: a subagent's start
(plan_events) and the start of the lead's own verification (begin). Their place among the card's changes tells both. A
report, a link or a decision made later changes neither.
"""
from __future__ import annotations

import os
import re
import textwrap
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

import psycopg

from ..core import globs
from ..core.ids import short
from ..core.ledger import CARD_TAG, DECIDERS, IS_CARD, UNREPORTED
from ..errors import BenchbookError, ValidationFailed

# events of a card; detail: agent, session, call (launching, launched, unanswered), commit (ended), at, clock
# and seq (_in_order)
from ..hooks.plan_events import ENDED, LAUNCHED, LAUNCHING, RESUMED, UNANSWERED
from .pieces import PIECE_LEASE, check_name
from .status import CHOSEN_STATES, status_params

if TYPE_CHECKING:
    from ..core.ledger import Ledger
    from ..core.models import Task
    from ..packs.code.brief import Patches

PLAN_TAG = CARD_TAG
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
        f" WHERE o.project_id = t.project_id AND {IS_CARD.replace('t.', 'o.')}"
        " AND o.spec ->> 'piece' = t.spec ->> 'piece') AS first"
        f" FROM benchbook.tasks t WHERE t.project_id = %s AND t.status = 'open' AND {IS_CARD} ORDER BY first, t.id",
        (project,)).fetchall()
    out: dict[str, Task] = {}
    for r in rows:
        r.pop("first")
        out[str(r["spec"]["piece"])] = Task(**r)
    return out


def _versions(conn: psycopg.Connection[Any], project: str,
              names: Sequence[str]) -> dict[str, list[tuple[Card, int, datetime, UUID]]]:
    """Every card each name has had, cancelled ones too, oldest first, with the event that wrote it, when, and its
    id."""
    from ..core.models import Task

    out: dict[str, list[tuple[Card, int, datetime, UUID]]] = {}
    for r in conn.execute(
            "SELECT t.*, e.id AS written_by, e.created_at AS written FROM benchbook.tasks t"
            " JOIN benchbook.task_events e ON e.task_id = t.id AND e.event = 'created'"
            f" WHERE t.project_id = %s AND {IS_CARD} AND t.spec ->> 'piece' = ANY(%s::text[]) ORDER BY e.id",
            (project, list(names))):
        by, at = r.pop("written_by"), r.pop("written")
        out.setdefault(str(r["spec"]["piece"]), []).append((Card.of(Task(**r)), by, at, r["id"]))
    return out


def _asks(c: Card) -> tuple[str, str]:
    """What the work is: paths and after say where and when."""
    return c.goal, c.detail


def _changed(versions: Sequence[tuple[Card, int, datetime, UUID]]) -> tuple[int, datetime] | None:
    """The event that made the piece ask what it asks now, and when; None when it never asked anything else."""
    last = None
    for (before, *_), (card, by, at, _) in zip(versions, versions[1:], strict=False):
        if _asks(before) != _asks(card):
            last = by, at
    return last


def _finished(lg: Ledger, conn: Any, names: Sequence[str], repo: Path | None) -> dict[str, str]:
    """How the work of NAMES was finished, of those that ever had some that stands: read from the reports, since a later
    try hides it from the piece's state."""
    from ..packs.code.brief import RERUN_ATTEMPTS, MergedPasses, merged_commits
    from ..packs.code.brief import Patches as NewPatches

    reports = [r for r in _reports(conn, lg.project_id, names) if r.live]
    history = merged_commits(repo) if repo is not None and reports else []
    head = _Head(repo, NewPatches(repo), history) if repo is not None and history else None
    rule = MergedPasses(head.repo, head.patches, history) if head is not None else None
    attempts: dict[tuple[str, str], list[dict[str, Any]]] = {}
    if rule is not None:
        for a in conn.execute(RERUN_ATTEMPTS, (lg.project_id, [r.piece for r in reports], [r.commit for r in reports])):
            attempts.setdefault((a["piece"], a["commit"]), []).append(a["metrics"] or {})
    out: dict[str, str] = {}
    for r in reports:
        if r.row["status"] == "verified" and not r.row["evidence_invalidated"]:
            out[r.piece] = "merged" if head is not None and head.has(r.commit) else f"verified at {r.commit[:7]}"
        elif rule is not None and rule(r.row, attempts.get((r.piece, r.commit), [])):
            out[r.piece] = "merged"
    return out


def add(lg: Ledger, cards: Sequence[Card], repo: Path | None = None) -> list[Added]:
    """Put CARDS in the plan. A card as it already is stays; one that differs replaces the old. Nothing is written when
    any card is refused. The intent lock serialises it with every other plan change of the project.

    What happened to a piece is found by its name, so new work under the name of finished work would count as done
    before anyone started it. Such a card is refused; repo: the checkout that says what is merged."""
    _require_code(lg)
    lg._require_decider()
    with lg._intent_transaction() as conn:
        versions = _versions(conn, lg.project_id, [c.piece for c in cards])
        new_work = [c.piece for c in cards if c.piece not in versions or _asks(versions[c.piece][-1][0]) != _asks(c)]
        if done := _finished(lg, conn, new_work, repo) if new_work else {}:
            raise ValidationFailed([f"{name}: already {how}, and what is added under its name would count as done; "
                                    "give the new work another name" for name, how in done.items()])
        written = _written()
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
                lg._cancel_task(conn, old.id, REPLACED, replaced=True)
            tid = lg._create_task(conn, {"title": c.goal, "spec": c.spec(), "tags": [PLAN_TAG], "max_attempts": 0},
                                  detail=written)
            out.append(Added(c.piece, short("task", tid), "added" if old is None else "changed"))
        return out


def _written() -> dict[str, Any]:
    """The session at work and the machine's clock, as the hooks' events have them: a start recorded after the card
    changed is told from one of after the change."""
    from ..hooks import plan_events

    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    try:
        return {**({"session": session} if session else {}), **plan_events.now()}
    except OSError:
        return {}


def begin(lg: Ledger, piece: str, commit: str, word: bool) -> dict[str, Any]:
    """A check verify of COMMIT starts. What its run keeps in trace_ref: the card as it is now, and with word (the
    lead's own, which decides) the event that says so. {} for a piece that is not in the plan.

    The event is the lead's choice of the commit, made for what the card asks at this moment; it counts while a run
    that names it stands (WORDS). Neither can be read later from the run: it ends after the card may have changed, and
    anyone can link it to any report."""
    if not word:
        with lg._conn() as conn:
            card = open_cards(conn, lg.project_id).get(piece)
        return {} if card is None else {"card": str(card.id)}
    with lg._intent_transaction() as conn:
        if (card := open_cards(conn, lg.project_id).get(piece)) is None:
            return {}
        return {"card": str(card.id), VERIFYING: lg._event(conn, card.id, VERIFYING, {"commit": commit, **_written()})}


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

    kind, piece, commit = data["kind"], data["piece"], data.get("commit")
    who = data.get("call") if kind in (LAUNCHING, UNANSWERED) else data.get("agent") or data.get("call")
    known = kind in (LAUNCHING, LAUNCHED, RESUMED, ENDED, UNANSWERED)
    if not known or not isinstance(piece, str) or not isinstance(who, str):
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
        more: dict[str, Any] = {key: data[key] for key in ("agent", "session", "call", "clock")
                                if isinstance(data.get(key), str)}
        if isinstance(at := data.get("at"), int):
            more["at"] = at
            if (waited := time.time_ns() - at) > LATE:
                more["late"] = waited
        if isinstance(seq := data.get("seq"), int):
            more["seq"] = seq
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
CREATED = "created"  # the event of every task; a card's says since when the piece asks what it asks
VERIFYING = "verifying"  # the lead's own check verify of a commit has started (begin)
LATE = 2 * 60 * 10**9  # ns an event may wait before it says so (`late`); less may be a clock that steps
STARTS = (LAUNCHING, LAUNCHED, RESUMED)
DIRECT = (CREATED, VERIFYING)  # written by a command itself, not through the spool
CALL = "call:"  # stands before the id of an Agent call whose subagent is not known
OVERDUE = timedelta(seconds=PIECE_LEASE)  # a subagent without an end for this long is the lead's to look at
RERUN_WAIT = timedelta(minutes=30)  # a report without a re-run result for this long, too (an initial guess)

EVENTS = f"""
SELECT t.spec ->> 'piece' AS piece, e.id, e.event, e.detail, e.created_at
FROM benchbook.task_events e JOIN benchbook.tasks t ON t.id = e.task_id
WHERE t.project_id = %(project)s AND {IS_CARD}
  AND e.event IN ('created', 'launching', 'launched', 'resumed', 'ended', 'unanswered', 'verifying')
  AND t.spec ->> 'piece' = ANY(%(names)s::text[])
ORDER BY e.id
"""
# The VERIFYING events with a run that stands: a decider's, of the event's piece and commit, that judged the commit and
# was not invalidated since. One found to be only the environment's fault stands by the reverify that replaced it.
WORDS = """
SELECT e.trace_ref ->> 'verifying' AS event, e.config ->> 'piece' AS piece, e.code_ref AS commit
FROM benchbook.experiments e JOIN benchbook.agents a ON a.project_id = e.project_id AND a.id = e.author
WHERE e.project_id = %(project)s AND e.trace_ref ->> 'verifying' IS NOT NULL AND e.run_status = 'ok'
  AND e.config ->> 'piece' = ANY(%(names)s::text[]) AND a.role = ANY(%(leads)s::text[])
  AND EXISTS (
    SELECT 1 FROM benchbook.experiments_valid v
    JOIN benchbook.agents b ON b.project_id = v.project_id AND b.id = v.author
    WHERE v.project_id = e.project_id AND (v.id = e.id OR (
      v.trace_ref ->> 'source' = 'reverify' AND v.created_at > e.created_at AND v.run_status = 'ok'
      AND v.code_ref = e.code_ref AND v.config ->> 'piece' = e.config ->> 'piece'
      AND b.role = ANY(%(leads)s::text[]) AND NOT EXISTS (
        SELECT 1 FROM benchbook.decisions d WHERE d.project_id = e.project_id AND d.target_type = 'experiment'
          AND d.target_id = e.id AND d.new_status = 'invalidated' AND d.oracle <> 'environment'))))
"""
# Every report of the pieces, retracted ones too, with the check runs of its commit that are its evidence: whether the
# hook's automatic re-run made them, when that one's subagent had started, and the card as it was when they began. A
# superseded report reads as it stood (status.CHOSEN_STATES).
REPORTS = """
SELECT c.payload ->> 'piece' AS piece, c.payload ->> 'commit' AS commit, c.id, c.author, w.role AS author_role,
       c.payload ->> 'reported_by' AS reported_by, c.created_at, s.status = 'superseded' AS superseded,
       c.tags @> ARRAY['piece:' || (c.payload ->> 'piece'), 'commit:' || (c.payload ->> 'commit')] AS tagged,
       CASE WHEN s.status = 'superseded' THEN 'proposed' ELSE s.status END AS status, s.evidence_invalidated,
       s.decided_at, s.n_support, s.n_refute, coalesce((
         SELECT jsonb_agg(jsonb_build_object(
                  'at', l.created_at, 'by_hook', coalesce(e.trace_ref ->> 'source', '') = 'agent-result',
                  'started', e.trace_ref ->> 'started_at', 'card', e.trace_ref ->> 'card'))
         FROM benchbook.links l JOIN benchbook.experiments e ON e.project_id = l.project_id AND e.id = l.src_id
         WHERE l.project_id = c.project_id AND l.dst_id = c.id AND l.src_type = 'experiment'
           AND l.relation IN ('supports', 'refutes') AND e.code_ref = c.payload ->> 'commit'
           AND e.config ->> 'piece' = c.payload ->> 'piece'), '[]') AS runs
FROM benchbook.claims c JOIN benchbook.v_claim_status s ON s.project_id = c.project_id AND s.id = c.id
LEFT JOIN benchbook.agents w ON w.project_id = c.project_id AND w.id = c.author
WHERE c.project_id = %(project)s AND c.kind = 'completion' AND c.payload ->> 'commit' IS NOT NULL
  AND c.payload ->> 'piece' = ANY(%(names)s::text[])
ORDER BY c.created_at, c.id
"""
# The chosen commit of each piece, in the state benchbook status would count it in.
JUDGED = CHOSEN_STATES + """
SELECT p.piece, p.state, l.commit, l.created_at AS reported_at, s.n_support, s.n_refute, f.metrics,
       CASE WHEN s.status = 'superseded' THEN 'proposed' ELSE s.status END AS status
FROM pieces p JOIN latest l USING (piece) LEFT JOIN refuted f USING (piece)
JOIN benchbook.v_claim_status s ON s.project_id = %(project)s AND s.id = l.id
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


@dataclass(frozen=True)
class _Report:
    """One completion of a piece."""

    piece: str
    commit: str
    row: dict[str, Any]
    runs: list[dict[str, Any]]

    @property
    def live(self) -> bool:
        return bool(self.row["status"] != "retracted")

    @property
    def made(self) -> datetime:
        """When the work was reported: for one only the hook recorded, when its subagent had started, which is what
        tells an earlier try's from a later one's."""
        starts = [_time(r["started"]) for r in self.runs if r["by_hook"]]
        created: datetime = self.row["created_at"]
        return min([created, *(t for t in starts if t is not None)])

    @property
    def own(self) -> bool:
        """Whether it only stands for a verification of the lead's: nobody reported the commit."""
        return bool(self.reporter == UNREPORTED)

    @property
    def reporter(self) -> str:
        from ..core.ledger import reporter_of

        return reporter_of(self.row["author"], self.row["author_role"], self.row["reported_by"])

    def times(self) -> list[datetime]:
        every = [self.row["created_at"], self.row["decided_at"], *(_time(r["at"]) for r in self.runs)]
        return [t for t in every if t is not None]


def _time(v: Any) -> datetime | None:
    try:
        t = datetime.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None
    return t if t is None or t.tzinfo else t.replace(tzinfo=UTC)


def _reports(conn: Any, project: str, names: Sequence[str]) -> list[_Report]:
    return [_Report(r["piece"], r["commit"], r, r["runs"]) for r in conn.execute(
        REPORTS, {"project": project, "names": list(names)})]


@dataclass
class _Try:
    """A subagent at work on a piece, from a launch or a resume to its end. One that goes on after its end is a new
    one of the same subagent."""

    who: str
    session: str | None
    start: datetime
    began_at: int  # its first event's place among the piece's (_in_order),
    place: int  # and its last one's
    current: bool = True  # begun for what the card asks now
    began: bool = True  # False when only its end was recorded: what it was begun for is not known from that
    end: datetime | None = None
    commit: str | None = None  # what it gave as done
    gave: set[str] = field(default_factory=set)  # and gave before, when it ended more than once


@dataclass(frozen=True)
class _Word:
    """The lead's own choice of a commit: a check verify of it that stands."""

    commit: str
    when: datetime
    place: int
    current: bool  # as _Try's


@dataclass
class _Facts:
    """What the ledger has about one piece."""

    name: str
    tries: list[_Try] = field(default_factory=list)  # in the order they began
    unknown: list[_Try] = field(default_factory=list)  # ends of subagents whose launch by the lead no hook saw
    seen: list[datetime] = field(default_factory=list)
    words: list[_Word] = field(default_factory=list)
    reports: list[_Report] = field(default_factory=list)
    changed: datetime | None = None  # when the card began to ask what it asks now,
    changed_by: int | None = None  # the event that says so (_changed),
    before: frozenset[str] = frozenset()  # and the cards of before

    def read(self, rows: Sequence[dict[str, Any]], standing: set[tuple[str, str]]) -> None:
        """rows: the piece's EVENTS, in order. standing: the event and commit of each of WORDS.

        A call (`launching`) goes by its subagent's id once the launch has named it. One that never was is a session cut
        off, or a call that was refused or interrupted: it stands for a subagent only while nothing was started for the
        piece after it and the lead has not had a new prompt (`unanswered`). A foreground subagent's end comes before
        the PostToolUse that names its launch, so a launch starts nothing that has ended."""
        ran = {d["call"]: _who(r) for r in rows if r["event"] == LAUNCHED and (d := r["detail"]).get("call")}
        over = {r["detail"].get("call") for r in rows if r["event"] == UNANSWERED} - ran.keys()
        rows = [r for r in rows if r["event"] != UNANSWERED and not (
            r["event"] == LAUNCHING and r["detail"].get("call") in over)]
        starts = [i for i, r in enumerate(rows) if r["event"] in STARTS]
        current = self.changed_by is None
        own = {_who(r) for r in rows if r["event"] in (LAUNCHED, RESUMED)}
        open_: dict[str, _Try] = {}
        met: dict[str, _Try] = {}  # each subagent's newest
        for i, r in enumerate(rows):
            if r["event"] == CREATED:
                current = current or r["id"] == self.changed_by
                continue
            d, who, when = r["detail"], _who(r), r["when"]
            if r["event"] == VERIFYING:
                commit = str(d.get("commit"))
                if (str(r["id"]), commit) in standing:
                    self.words.append(_Word(commit, when, i, current))
                    self.seen.append(when)
                continue
            self.seen.append(when)
            if r["event"] == LAUNCHING:
                if d.get("call") not in ran and i != starts[-1]:
                    continue
                who = ran.get(d.get("call"), who)
                own.add(who)
            if r["event"] == ENDED:
                open_.pop(who, None)
                if (t := met.get(who)) is None:
                    t = met[who] = _Try(who, d.get("session"), when, i, i, current, began=False)
                    (self.tries if who in own else self.unknown).append(t)
                # ended once more though nothing said it went on: still the same try, and no newer than it was
                t.end, t.commit, t.place = when, d.get("commit"), i
                t.gave |= {t.commit} if t.commit else set()
            elif who not in open_ and (r["event"] == RESUMED or who not in met):
                open_[who] = met[who] = t = _Try(who, d.get("session"), when, i, i, current)
                self.tries.append(t)

    @property
    def subagents(self) -> int:
        """How many the lead launched. A subagent's subagent may end with the piece's name in its prompt too, but the
        lead's hooks saw no launch of it."""
        return len({t.who for t in self.tries})

    def gave(self, commit: str) -> list[_Try]:
        """The subagents that gave this commit as done."""
        return [t for t in (*self.tries, *self.unknown) if any(commit.startswith(c) for c in t.gave)]

    def is_current(self, r: _Report) -> bool:
        """Whether the work a report is of was begun for what the card asks now. The start of the subagent that gave it
        says so, or a verification of the lead's; only for a report of neither is it the report's own time."""
        if self.changed is None:
            return True
        later = r.made > self.changed
        if any(w.current for w in self.words if w.commit == r.commit):
            return True
        if given := self.gave(r.commit):
            return any(t.current and (t.began or later) for t in given)
        if r.own:  # it stands for a verification, and none that stands is for what the card asks now
            return False
        cards = {x["card"] for x in r.runs if x["card"]}
        return later and not (cards and cards <= self.before)

    def word(self, after: int) -> tuple[_Word, _Report] | None:
        """The lead's own word of after that place, and a report of the commit that it can be judged by. It says more
        than a subagent that ended without a commit, or never ended: no hook sees a call refused or a subagent stopped.
        A run of anyone else, the automatic one of what a subagent gave too, is not that, whatever it is linked to."""
        for w in sorted(self.words, key=lambda w: w.place, reverse=True):
            if w.place > after and (of := [r for r in self.reports if r.live and r.commit == w.commit]):
                return w, of[-1]
        return None

    def choice(self, w: _Word) -> _Choice:
        """The lead's. One made before the card changed is made good by a report of the commit that is of after it."""
        return _Choice(commit=w.commit, current=w.current or any(
            r.live and self.is_current(r) for r in self.reports if r.commit == w.commit))

    def loose(self, since: datetime) -> _Report | None:
        """The newest report made after SINCE of a commit that no subagent the hooks saw gave as done."""
        return max((r for r in self.reports if r.live and not r.own and r.made > since and not self.gave(r.commit)),
                   key=lambda r: r.made, default=None)

    def left_by(self, t: _Try) -> _Try | None:
        """What the subagent of a launch that was cut off gave as done. Its end was recorded under an id that only the
        end of the call would have tied to the launch."""
        ends = [u for u in self.unknown if u.commit and u.session == t.session and u.start >= t.start]
        return ends[-1] if ends and t.who.startswith(CALL) else None


def _in_order(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The events in the order they happened, each with `when`, by the ledger's clock.

    What a command writes itself (DIRECT) is in the ledger when it happens and keeps its place. A hook's entry waits in
    the spool while other things are recorded, or is tried again after an outage. Two things tell where it belongs. The
    events of one machine are numbered as they happen, whatever the session (`seq` of `clock`, plan_events.now): it
    comes after every command with a lower number and before every event with a higher one. And it says how long it
    waited, by its machine's time, when that was long (`late`): all there is between two machines, and never more than
    the numbers say, since that time can be wrong."""
    # (the event it is at, whether before, at or after it, when)
    places: dict[int, tuple[int, int, datetime]] = {}
    clocks: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        places[r["id"]] = r["id"], 1, r["created_at"]
        if isinstance(late := r["detail"].get("late"), int):
            then = r["created_at"] - timedelta(microseconds=late // 1000)
            at = min((x["id"] for x in rows if x["created_at"] >= then), default=r["id"])
            places[r["id"]] = at, int(at == r["id"]), then
        if isinstance(r["detail"].get("seq"), int) and r["detail"].get("clock"):
            clocks.setdefault(str(r["detail"]["clock"]), []).append(r)
    for own in clocks.values():
        own.sort(key=lambda r: r["detail"]["seq"])
        after: tuple[int, int, datetime] | None = None
        for r in own:
            if r["event"] in DIRECT:
                after = r["id"], 2, r["created_at"]
            elif after is not None:
                places[r["id"]] = max(places[r["id"]], after)
        before: tuple[int, int, datetime] | None = None
        for r in reversed(own):
            if r["event"] in DIRECT:
                before = r["id"], 0, r["created_at"]
            else:
                places[r["id"]] = before = min(places[r["id"]], before or places[r["id"]])
    return sorted(({**r, "when": places[r["id"]][2]} for r in rows),
                  key=lambda r: (*places[r["id"]][:2], r["detail"].get("seq") or 0, r["id"]))


def _who(row: dict[str, Any]) -> str:
    d = row["detail"]
    return str(d["agent"]) if d.get("agent") else CALL + str(d.get("call"))


@dataclass(frozen=True)
class _Choice:
    """What speaks for a piece: a commit, or a state no commit decides."""

    state: str = ""
    note: str = ""
    commit: str = ""
    current: bool = True  # the work was begun for what the card asks now
    ref: str = ""  # the commit the state is about when nothing of it can be judged, as it was given
    beside: bool = False  # an earlier subagent of this session has not ended


def _choose(f: _Facts, now: datetime, here: str | None) -> _Choice:
    """here: the session at work."""
    # A session that was cut off took its subagents with it and left no end. The next one cannot tell that from a
    # session still open beside it, so it is told whose the subagent is instead of being left to wait for it.
    def elsewhere(t: _Try) -> bool:
        return bool(here and t.session and t.session != here)

    def working(t: _Try) -> bool:
        return t.end is None and not elsewhere(t) and now - t.start < OVERDUE

    if not f.tries:  # verified by the lead, or reported without a launch the hooks saw: the newest of these
        own = f.word(-1)
        every = [r for r in f.reports if f.is_current(r) and (own is None or r.made > own[0].when and not r.own
                                                              and r.commit != own[0].commit)]
        if every:
            return _reported(f, max(every, key=lambda r: r.made).commit, True, None, now)
        return f.choice(own[0]) if own is not None else _Choice()
    last = f.tries[-1]
    choice = _of_last(f, last, elsewhere(last), working(last), now)
    return replace(choice, beside=any(working(t) for t in f.tries[:-1]))


def _of_last(f: _Facts, last: _Try, elsewhere: bool, working: bool, now: datetime) -> _Choice:
    """What speaks for a piece whose last try is this one: whatever an earlier one does, still at work or not."""
    own = f.word(last.place if last.commit else last.began_at)  # an end without DONE says less than what the lead ran
    if own is None and working:
        # its session may be asking (after a refusal), or the subagent itself through `plan show`
        open_call = "; launch it again if the Agent call was refused or interrupted"
        return _Choice(RUNNING, _for(now - last.start) + (open_call if last.who.startswith(CALL) else ""))
    loose = f.loose(last.end or last.start)
    if own is not None and (loose is None or loose.commit == own[0].commit or own[0].when >= loose.made):
        return f.choice(own[0])
    if loose is not None:
        return _Choice(commit=loose.commit, current=f.is_current(loose))
    current = last.current
    if last.end is None:
        if (left := f.left_by(last)) is None:
            if elsewhere:
                return _Choice(NEEDS_YOU, f"started {_for(now - last.start)} ago in another session. If that is gone: "
                                          "launch it again, or verify a commit it left (git worktree list): "
                                          + _by_hand(f.name, "SHA"))
            return _Choice(NEEDS_YOU, f"subagent has not ended for {_for(now - last.start)}")
        last = left
    elif not last.began and f.changed is not None:  # only its end is known: its report says when it had started
        current = current and all(r.made > f.changed for r in f.reports if last.commit
                                  and r.commit.startswith(last.commit))
    if not last.commit:
        return _Choice(NEEDS_YOU, "subagent ended without DONE")
    return _reported(f, last.commit, current, last.end, now)


def _by_hand(piece: str, commit: str) -> str:
    """The lead's own verification: another role's run decides nothing, and is not taken as the lead's word."""
    return f"benchbook --agent lead check verify {piece} {commit}"


def _reported(f: _Facts, ref: str, current: bool, ended: datetime | None, now: datetime) -> _Choice:
    """The choice of a commit that was given as done at ENDED, by what became of its reports."""
    reports = [r for r in f.reports if r.commit.startswith(ref)]
    if live := [r for r in reports if r.live]:
        return _Choice(commit=live[-1].commit, current=current)
    if reports:
        return _Choice(NEEDS_YOU, "its report was retracted: launch it again, or verify the commit that holds: "
                                  + _by_hand(f.name, "SHA"), ref=reports[-1].commit)
    waited = now - (ended or now)  # its re-run has not recorded it yet
    if waited < RERUN_WAIT:
        return _Choice(CHECKING, f"re-run of {ref[:7]}, {_for(waited)}", ref=ref)
    return _Choice(NEEDS_YOU, f"no re-run result of {ref[:7]} for {_for(waited)} (benchbook status)", ref=ref)


@dataclass
class _Head:
    """What the checkout's HEAD has. history: merged_commits."""

    repo: Path
    patches: Patches
    history: Sequence[str]
    known: dict[str, bool] = field(default_factory=dict)

    def has(self, commit: str) -> bool:
        """The commit, its patches (a cherry-pick), or its files as they were (a squash)."""
        from ..packs.code.brief import merge_mark

        if commit not in self.known:
            self.known[commit] = commit in self.history or bool(
                merge_mark(self.repo, commit, self.patches)) or self._same_files(commit)
        return self.known[commit]

    def _same_files(self, commit: str) -> bool:
        """Whether HEAD has every file the commit's branch changed as the commit has it: a squash, which leaves neither
        the commit nor its patches. Once a later commit changes one of them this no longer holds (docs/code-plan.md)."""
        run = self.patches._run
        base = run("merge-base", "HEAD", commit)
        changed = run("diff", "--name-only", "--no-renames", "-z", base.strip(), commit) if base else None
        files = [f":(literal){name}" for name in (changed or "").split("\0") if name]
        return bool(files) and run("diff", "--name-only", "--no-renames", commit, "HEAD", "--", *files) == ""


def _choices(conn: Any, project: str,
             names: Sequence[str]) -> tuple[dict[str, _Facts], dict[str, _Choice], datetime]:
    """What the ledger has about each piece and what speaks for it, now."""
    facts = {name: _Facts(name) for name in names}
    for name, versions in _versions(conn, project, names).items():
        if (change := _changed(versions)) is not None:
            f = facts[name]
            f.changed_by, f.changed = change
            f.before = frozenset(str(card_id) for _, by, _, card_id in versions if by < change[0])
    events: dict[str, list[dict[str, Any]]] = {name: [] for name in names}
    last = None  # the session that started a subagent last
    # all pieces' together: which session is at work, and what waited, show between pieces too
    for r in _in_order(conn.execute(EVENTS, {"project": project, "names": list(names)}).fetchall()):
        events[r["piece"]].append(r)
        if r["event"] in STARTS:
            last = r["detail"].get("session") or last
    standing: dict[str, set[tuple[str, str]]] = {}
    if any(r["event"] == VERIFYING for rows in events.values() for r in rows):
        for w in conn.execute(WORDS, {"project": project, "names": list(names), "leads": list(DECIDERS)}):
            standing.setdefault(w["piece"], set()).add((w["event"], w["commit"]))
    for name, rows in events.items():
        facts[name].read(rows, standing.get(name, set()))
    for report in _reports(conn, project, names):
        facts[report.piece].reports.append(report)
    # The session asking, in the hooks' environment and the Bash tool's (2.1.358). A person's terminal has none: there
    # the one that last started a subagent is the one at work.
    here = os.environ.get("CLAUDE_CODE_SESSION_ID") or last
    now: datetime = conn.execute("SELECT now() AS t").fetchone()["t"]
    return facts, {name: _choose(f, now, here) for name, f in facts.items()}, now


def chosen(lg: Ledger) -> dict[str, str | None]:
    """The commit that speaks for each piece of the plan, for what re-runs pieces by name; None for one that has
    nothing to re-run now, whatever an earlier try of it left."""
    with lg._conn() as conn:
        if not (names := list(open_cards(conn, lg.project_id))):
            return {}
        return {name: c.commit or None for name, c in _choices(conn, lg.project_id, names)[1].items()}


def report_for(lg: Ledger, piece: str, commit: str) -> tuple[str | None, str | None]:
    """(claim, reporter) a lead's verification of COMMIT is evidence for when it names neither: a planned piece's report
    of it that can be decided, else a new one (UNREPORTED). One verified by a run that was invalidated since cannot: a
    new run agrees with it and decides nothing. (None, None) for any other piece."""
    with lg._conn() as conn:
        if piece not in open_cards(conn, lg.project_id):
            return None, None
        for r in reversed(_reports(conn, lg.project_id, [piece])):
            if (r.commit == commit and r.live and r.row["tagged"] and not r.row["superseded"]
                    and not (r.row["status"] == "verified" and r.row["evidence_invalidated"])
                    and r.reporter != lg.agent):
                return str(r.row["id"]), None
    return None, UNREPORTED


def board(lg: Ledger, repo: Path | None, *, conn: Any = None, patches: Patches | None = None,
          history: Sequence[str] | None = None, everything: bool = False) -> Board:
    """The plan as the ledger and the checkout at REPO have it now. everything: cancelled cards too. conn: a transaction
    to read in; patches, history (merged_commits): the brief's, which shares its git calls and their time budget."""
    from ..core.results import snapshot
    from ..packs.code.brief import RERUN_ATTEMPTS, MergedPasses, merged_commits
    from ..packs.code.brief import Patches as NewPatches

    if conn is None:
        with snapshot(lg) as own:
            return board(lg, repo, conn=own, patches=patches, history=history, everything=everything)
    tasks = open_cards(conn, lg.project_id)
    cancelled = _cancelled(conn, lg.project_id, tasks) if everything else []
    if not tasks:
        return Board(cancelled, repo is not None)
    cards = {name: Card.of(t) for name, t in tasks.items()}
    names = list(tasks)
    facts, choices, now = _choices(conn, lg.project_id, names)
    chosen = {name: c.commit for name, c in choices.items() if c.commit}
    params = {**status_params(conn, lg.project_id), "names": list(chosen), "commits": list(chosen.values())}
    judged = {r["piece"]: r for r in conn.execute(JUDGED, params)} if chosen else {}
    attempts: dict[str, list[dict[str, Any]]] = {}
    if undecided := [n for n, r in judged.items() if r["state"] == "rerun_undecided"]:
        for a in conn.execute(RERUN_ATTEMPTS, (lg.project_id, undecided, [chosen[n] for n in undecided])):
            if chosen[a["piece"]] == a["commit"]:
                attempts.setdefault(a["piece"], []).append(a["metrics"] or {})

    reported = any(f.reports for f in facts.values())
    if history is None:
        history = merged_commits(repo) if repo is not None and reported else []
    in_head: set[str] = set()  # pieces whose chosen commit HEAD has
    landed: set[str] = set()  # pieces of which HEAD has a commit made for what the card asks now
    passed: set[str] = set()  # pieces whose chosen commit is merged with nothing left to decide
    if repo is not None and history:
        head = _Head(repo, patches or NewPatches(repo), history)
        rule = MergedPasses(repo, head.patches, history) if undecided else None
        in_head = {name for name in judged if head.has(chosen[name])}
        landed = {name for name in in_head if choices[name].current}
        # a follow-up takes nothing back that a later piece builds on; asked last, since each may take several git calls
        for name in {a for c in cards.values() for a in c.after} & facts.keys() - landed:
            f = facts[name]
            if any(r.live and f.is_current(r) and head.has(r.commit) for r in f.reports):
                landed.add(name)
        for name, r in judged.items():
            if r["state"] == "verified" and name in in_head or rule is not None and rule(r, attempts.get(name, [])):
                passed.add(name)

    # What a later piece waits for: a merge without a verdict counts too, or a lead that merges first would block it.
    met = landed | {n for n, r in judged.items() if r["state"] == "verified" and choices[n].current}

    items = []
    for name, task in tasks.items():
        f, c = facts[name], choices[name]
        if c.state:
            state, note = c.state, c.note
        elif not c.commit:
            missing = [a for a in cards[name].after if a not in met]
            unmerged = [a for a in cards[name].after if a in met and a not in landed]
            state, note = (BLOCKED, "after " + ", ".join(missing)) if missing else (
                READY, f"merge {', '.join(unmerged)} first, or branch from it" if unmerged else "")
        else:
            state, note = _verdict(name, judged[name], now, name in passed, c.current, attempts.get(name, []))
        if f.subagents > 1 and state in (NEEDS_YOU, RUNNING, CHECKING):
            note += f", attempt {f.subagents}"
        if c.beside and state in (NEEDS_YOU, TO_MERGE, CHECKING):
            note += "; an earlier subagent has not ended"
        items.append(Item(name, task.short_id, cards[name].goal, state, note, f.subagents,
                          c.commit or c.ref or None,
                          max([task.created_at, *f.seen, *(t for r in f.reports for t in r.times())])))
    items.sort(key=lambda i: STATES.index(i.state))  # stable: within a state, the plan's order
    return Board(items + cancelled, bool(history) if reported else repo is not None)


def _verdict(piece: str, r: dict[str, Any], now: datetime, merged: bool, current: bool,
             attempts: list[dict[str, Any]]) -> tuple[str, str]:
    """(state, note) of a piece by its chosen commit's reports. merged: into HEAD, with nothing left to decide."""
    from ..packs.code.brief import clip, rerun_reason

    at = str(r["commit"])[:7]
    if merged and current:
        return MERGED, ""
    if r["state"] == "verified" or merged:
        if current:
            return TO_MERGE, f"verified at {at}"
        return NEEDS_YOU, (f"{at} passed, but was begun before the card changed: launch it again, or if it does what "
                           f"the card asks now, {_by_hand(piece, at)}")
    if r["state"] == "reported_only":
        waited = now - r["reported_at"]
        if waited < RERUN_WAIT:
            return CHECKING, f"re-run of {at}, {_for(waited)}"
        return NEEDS_YOU, f"no re-run result of {at} for {_for(waited)} ({_by_hand(piece, at)})"
    if r["state"] == "rerun_undecided":
        return NEEDS_YOU, f"re-run of {at}: {rerun_reason(r['status'], attempts)}"
    if r["state"] == "rerun_base":
        return NEEDS_YOU, f"re-run of {at} fails at its base too"
    if r["state"] == "rerun_environment":
        return NEEDS_YOU, f"re-run of {at} failed, environment suspected (benchbook check reverify --piece {piece})"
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
        f" WHERE t.project_id = %s AND {IS_CARD} AND NOT e.detail ? 'replaced'"
        " ORDER BY t.spec ->> 'piece', e.id DESC", (project,)).fetchall()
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
