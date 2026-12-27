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
"""
from __future__ import annotations

import os
import re
import textwrap
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

import psycopg

from ..core import globs
from ..core.ids import short
from ..core.ledger import CARD_TAG, DECIDERS
from ..errors import BenchbookError, ValidationFailed

# events of a card; detail: agent, session, call (launching, launched, unanswered), commit (ended), at (_in_order)
from ..hooks.plan_events import ENDED, LAUNCHED, LAUNCHING, RESUMED, UNANSWERED
from .pieces import PIECE_LEASE, check_name
from .status import CHOSEN_STATES, status_params

if TYPE_CHECKING:
    from ..core.ledger import Ledger
    from ..core.models import Task
    from ..packs.code.brief import Patches

PLAN_TAG = CARD_TAG
IS_CARD = f"('{CARD_TAG}' = ANY(t.tags) AND t.max_attempts = 0 AND jsonb_typeof(t.spec -> 'piece') = 'string')"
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
              names: Sequence[str]) -> dict[str, list[tuple[Card, int, datetime]]]:
    """Every card each name has had, cancelled ones too, oldest first, with the event that wrote it and when."""
    from ..core.models import Task

    out: dict[str, list[tuple[Card, int, datetime]]] = {}
    for r in conn.execute(
            "SELECT t.*, e.id AS written_by, e.created_at AS written FROM benchbook.tasks t"
            " JOIN benchbook.task_events e ON e.task_id = t.id AND e.event = 'created'"
            f" WHERE t.project_id = %s AND {IS_CARD} AND t.spec ->> 'piece' = ANY(%s::text[]) ORDER BY e.id",
            (project, list(names))):
        by, at = r.pop("written_by"), r.pop("written")
        out.setdefault(str(r["spec"]["piece"]), []).append((Card.of(Task(**r)), by, at))
    return out


def _asks(c: Card) -> tuple[str, str]:
    """What the work is: paths and after say where and when."""
    return c.goal, c.detail


def _changed(versions: Sequence[tuple[Card, int, datetime]]) -> tuple[int, datetime] | None:
    """The event that made the piece ask what it asks now, and when; None when it never asked anything else."""
    last = None
    for (before, _, _), (card, by, at) in zip(versions, versions[1:], strict=False):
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
    """The session whose lead writes the card and its clock, as the hooks' events have them: a start recorded after
    the card changed is told from one of after the change."""
    from ..hooks import plan_events, session_notes

    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    notes = session_notes.notes_dir(session)
    if notes is None or not notes.is_dir():  # no hook has queued anything in this session
        return {}
    try:
        return {"session": session, "at": plan_events.now(notes)}
    except OSError:
        return {}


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
        more: dict[str, Any] = {key: data[key] for key in ("agent", "session", "call")
                                if isinstance(data.get(key), str)}
        if isinstance(at := data.get("at"), int):
            more["at"] = at
            if (waited := time.time_ns() - at) > LATE:
                more["late"] = waited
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
LATE = 2 * 60 * 10**9  # ns an event may wait before it says so (`late`); less may be a clock that steps
STARTS = (LAUNCHING, LAUNCHED, RESUMED)
CALL = "call:"  # stands before the id of an Agent call whose subagent is not known
OVERDUE = timedelta(seconds=PIECE_LEASE)  # a subagent without an end for this long is the lead's to look at
RERUN_WAIT = timedelta(minutes=30)  # a report without a re-run result for this long, too (an initial guess)

EVENTS = f"""
SELECT t.spec ->> 'piece' AS piece, e.id, e.event, e.detail, e.created_at
FROM benchbook.task_events e JOIN benchbook.tasks t ON t.id = e.task_id
WHERE t.project_id = %(project)s AND {IS_CARD} 
  AND e.event IN ('created', 'launching', 'launched', 'resumed', 'ended', 'unanswered')
  AND t.spec ->> 'piece' = ANY(%(names)s::text[])
ORDER BY e.id
"""
# Every report of the pieces, retracted ones too, with the check runs that are its evidence: whether the lead chose to
# make them (check verify; not reverify, which takes the pieces that failed) or the hook's automatic re-run did, and
# when that one's subagent had started. A superseded report reads as it stood (status.CHOSEN_STATES).
REPORTS = """
SELECT c.payload ->> 'piece' AS piece, c.payload ->> 'commit' AS commit, c.id, c.author, w.role AS author_role,
       c.payload ->> 'reported_by' AS reported_by, c.created_at, s.status = 'superseded' AS superseded,
       c.tags @> ARRAY['piece:' || (c.payload ->> 'piece'), 'commit:' || (c.payload ->> 'commit')] AS tagged,
       CASE WHEN s.status = 'superseded' THEN 'proposed' ELSE s.status END AS status, s.evidence_invalidated,
       s.decided_at, s.n_support, s.n_refute, coalesce((
         SELECT jsonb_agg(jsonb_build_object(
                  'at', l.created_at, 'by_hook', coalesce(e.trace_ref ->> 'source', '') = 'agent-result',
                  'by_lead', coalesce(a.role = ANY(%(leads)s::text[]), false)
                             AND coalesce(e.trace_ref ->> 'source', '') NOT IN ('agent-result', 'reverify'),
                  'started', e.trace_ref ->> 'started_at'))
         FROM benchbook.links l JOIN benchbook.experiments e ON e.project_id = l.project_id AND e.id = l.src_id
         LEFT JOIN benchbook.agents a ON a.project_id = e.project_id AND a.id = e.author
         WHERE l.project_id = c.project_id AND l.dst_id = c.id AND l.src_type = 'experiment'
           AND l.relation IN ('supports', 'refutes')), '[]') AS runs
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

    def by_lead(self) -> list[datetime]:
        """When the lead itself re-ran the checks of this commit."""
        return [t for r in self.runs if r["by_lead"] and (t := _time(r["at"])) is not None]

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
        REPORTS, {"project": project, "names": list(names), "leads": list(DECIDERS)})]


@dataclass
class _Try:
    """A subagent at work on a piece, from a launch or a resume to its end. One that goes on after its end is a new
    one of the same subagent."""

    who: str
    session: str | None
    start: datetime
    current: bool = True  # begun for what the card asks now
    end: datetime | None = None
    commit: str | None = None  # what it gave as done


@dataclass
class _Facts:
    """What the ledger has about one piece."""

    name: str
    tries: list[_Try] = field(default_factory=list)  # in the order they began
    unknown: list[_Try] = field(default_factory=list)  # ends of subagents whose launch by the lead no hook saw
    seen: list[datetime] = field(default_factory=list)
    reports: list[_Report] = field(default_factory=list)
    changed: datetime | None = None  # when the card began to ask what it asks now,
    changed_by: int | None = None  # and the event that says so (_changed)

    def read(self, rows: Sequence[dict[str, Any]]) -> None:
        """rows: the piece's EVENTS.

        A call (`launching`) goes by its subagent's id once the launch has named it. One that never was is a session cut
        off, or a call that was refused or interrupted: it stands for a subagent only while nothing was started for the
        piece after it and the lead has not had a new prompt (`unanswered`). A foreground subagent's end comes before
        the PostToolUse that names its launch, so a launch starts nothing that has ended."""
        rows = _in_order(rows)
        ran = {d["call"]: _who(r) for r in rows if r["event"] == LAUNCHED and (d := r["detail"]).get("call")}
        over = {r["detail"].get("call") for r in rows if r["event"] == UNANSWERED} - ran.keys()
        rows = [r for r in rows if r["event"] != UNANSWERED and not (
            r["event"] == LAUNCHING and r["detail"].get("call") in over)]
        starts = [i for i, r in enumerate(rows) if r["event"] in STARTS]
        current = self.changed_by is None
        own = {_who(r) for r in rows if r["event"] in (LAUNCHED, RESUMED)}
        open_: dict[str, _Try] = {}
        met: set[str] = set()
        for i, r in enumerate(rows):
            if r["event"] == CREATED:
                current = current or r["id"] == self.changed_by
                continue
            d, who, when = r["detail"], _who(r), r["when"]
            self.seen.append(when)
            if r["event"] == LAUNCHING:
                if d.get("call") not in ran and i != starts[-1]:
                    continue
                who = ran.get(d.get("call"), who)
                own.add(who)
            if r["event"] == ENDED:
                t = open_.pop(who, None)
                if t is None:
                    t = _Try(who, d.get("session"), when, current)
                    (self.tries if who in own else self.unknown).append(t)
                t.end, t.commit = when, d.get("commit")
            elif who not in open_ and (r["event"] == RESUMED or who not in met):
                open_[who] = t = _Try(who, d.get("session"), when, current)
                self.tries.append(t)
            met.add(who)

    @property
    def subagents(self) -> int:
        """How many the lead launched. A subagent's subagent may end with the piece's name in its prompt too, but the
        lead's hooks saw no launch of it."""
        return len({t.who for t in self.tries})

    def given(self, commit: str) -> bool:
        """Whether a subagent gave this commit as done."""
        return any(t.commit and commit.startswith(t.commit) for t in (*self.tries, *self.unknown))

    def by_lead(self, since: datetime | None) -> tuple[_Report, datetime] | None:
        """The report that is the lead's own word of after SINCE, and when it was: a commit it re-ran the checks of
        itself, or one that no subagent gave as done. It says more than a subagent that ended without a commit, or never
        ended: no hook sees a call refused or a subagent stopped. The automatic re-run of what a subagent gave is not
        that, however late it comes."""
        found = [(r, t) for r in self.reports if r.live
                 for t in (*r.by_lead(), *([] if self.given(r.commit) else [r.made]))
                 if since is None or t > since]
        return max(found, key=lambda x: x[1], default=None)

    def left_by(self, t: _Try) -> _Try | None:
        """What the subagent of a launch that was cut off gave as done. Its end was recorded under an id that only the
        end of the call would have tied to the launch."""
        ends = [u for u in self.unknown if u.commit and u.session == t.session and u.start >= t.start]
        return ends[-1] if ends and t.who.startswith(CALL) else None


def _in_order(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The events in the order they happened, each with `when`, by the ledger's clock.

    The ledger's order is right except for a hook's entry that was recorded late, after an outage or a failed try. Two
    things tell that, neither by comparing two clocks: how long the entry waited, by its own clock (`late`), and the
    order of a session's own events, whose time (`at`) only goes forward (plan_events.now). So an event happened no
    later than whatever its session recorded with a later `at`."""
    place: dict[int, tuple[int, datetime]] = {}
    sessions: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        place[r["id"]] = r["id"], r["created_at"]
        if isinstance(late := r["detail"].get("late"), int):
            then = r["created_at"] - timedelta(microseconds=late // 1000)
            place[r["id"]] = min((x["id"] for x in rows if x["created_at"] >= then), default=r["id"]), then
        if isinstance(r["detail"].get("at"), int) and r["detail"].get("session"):
            sessions.setdefault(str(r["detail"]["session"]), []).append(r)
    for own in sessions.values():
        first: tuple[int, datetime] | None = None
        for r in sorted(own, key=lambda r: r["detail"]["at"], reverse=True):
            place[r["id"]] = first = min(place[r["id"]], first or place[r["id"]])
    rows = [{**r, "when": place[r["id"]][1]} for r in rows]
    # one that was moved up comes before the event it was moved up to
    return sorted(rows, key=lambda r: (place[r["id"]][0], r["id"] == place[r["id"]][0], r["detail"].get("at") or 0))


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


def _choose(f: _Facts, now: datetime, here: str | None) -> _Choice:
    """here: the session at work."""
    last = f.tries[-1] if f.tries else None

    # A session that was cut off took its subagents with it and left no end. The next one cannot tell that from a
    # session still open beside it, so it is told whose the subagent is instead of being left to wait for it.
    def elsewhere(t: _Try) -> bool:
        return bool(here and t.session and t.session != here)

    working = [t for t in f.tries if t.end is None and not elsewhere(t) and now - t.start < OVERDUE]
    if working and f.by_lead(working[-1].start) is None:
        t = working[-1]
        # its session may be asking (after a refusal), or the subagent itself through `plan show`
        open_call = "; launch it again if the Agent call was refused or interrupted"
        return _Choice(RUNNING, _for(now - t.start) + (open_call if t.who.startswith(CALL) else ""))

    if last is None:  # reported without a launch the hooks saw: the newest report, a retracted one too
        every = [(r, t) for r in f.reports for t in ([r.made, *r.by_lead()] if r.live else [r.made])
                 if f.changed is None or t > f.changed]
        if not every:
            return _Choice()
        return _reported(f, max(every, key=lambda x: x[1])[0].commit, True, None, now)
    if (own := f.by_lead(last.end or last.start)) is not None:
        return _Choice(commit=own[0].commit, current=f.changed is None or own[1] > f.changed)
    current = last.current
    if last.end is None:
        if (left := f.left_by(last)) is None:
            if elsewhere(last):
                return _Choice(NEEDS_YOU, f"started {_for(now - last.start)} ago in another session. If that is gone: "
                                          "launch it again, or verify a commit it left (git worktree list): "
                                          + _by_hand(f.name, "SHA"))
            return _Choice(NEEDS_YOU, f"subagent has not ended for {_for(now - last.start)}")
        last = left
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
                                  + _by_hand(f.name, "SHA"))
    waited = now - (ended or now)  # its re-run has not recorded it yet
    if waited < RERUN_WAIT:
        return _Choice(CHECKING, f"re-run of {ref[:7]}, {_for(waited)}")
    return _Choice(NEEDS_YOU, f"no re-run result of {ref[:7]} for {_for(waited)} (benchbook status)")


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
        facts[name].changed_by, facts[name].changed = _changed(versions) or (None, None)
    events: dict[str, list[dict[str, Any]]] = {name: [] for name in names}
    last = None  # the session that started a subagent last
    for r in conn.execute(EVENTS, {"project": project, "names": list(names)}):
        events[r["piece"]].append(r)
        if r["event"] in STARTS:
            last = r["detail"].get("session") or last
    for name, rows in events.items():
        facts[name].read(rows)
    for report in _reports(conn, project, names):
        facts[report.piece].reports.append(report)
    # The session asking, in the hooks' environment and the Bash tool's (2.1.358). A person's terminal has none: there
    # the one that last started a subagent is the one at work.
    here = os.environ.get("CLAUDE_CODE_SESSION_ID") or last
    now: datetime = conn.execute("SELECT now() AS t").fetchone()["t"]
    return facts, {name: _choose(f, now, here) for name, f in facts.items()}, now


def chosen(lg: Ledger) -> dict[str, str]:
    """The commit that speaks for each piece of the plan that has one, for what re-runs pieces by name."""
    with lg._conn() as conn:
        if not (names := list(open_cards(conn, lg.project_id))):
            return {}
        return {name: c.commit for name, c in _choices(conn, lg.project_id, names)[1].items() if c.commit}


def report_for(lg: Ledger, piece: str, commit: str) -> tuple[str | None, str | None]:
    """(claim, reporter) a lead's verification of COMMIT is evidence for when it names neither: a planned piece's report
    of it that can be decided, else a new one (UNREPORTED). (None, None) for any other piece."""
    from ..checks.verify import UNREPORTED
    from ..core.ledger import reporter_of

    with lg._conn() as conn:
        if piece not in open_cards(conn, lg.project_id):
            return None, None
        for r in reversed(_reports(conn, lg.project_id, [piece])):
            who = reporter_of(r.row["author"], r.row["author_role"], r.row["reported_by"])
            if r.commit == commit and r.live and r.row["tagged"] and not r.row["superseded"] and who != lg.agent:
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
            if any(r.live and (f.changed is None or r.made > f.changed) and head.has(r.commit) for r in f.reports):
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
        live = [r.commit for r in f.reports if r.live]
        items.append(Item(name, task.short_id, cards[name].goal, state, note, f.subagents,
                          c.commit or (live[-1] if live else None),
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
