"""The lead's plan: the pieces it will hand to subagents, written once with `benchbook plan add`.

A card is a task tagged `plan` with spec {"piece", "detail", "paths", "after"}; its title is the goal. It adds no table
and no status. Two choices keep it apart from other tasks:

- max_attempts is 0, so next_task and v_open_tasks, which take tasks with attempts left, never hand a card to a worker.
- It does not carry the tags `piece` or `piece:<name>`: those find the tasks of `piece start` (path occupancy, the
  brief's scope), and a card nobody started is none of them.

`after` holds names, not task ids: a prerequisite counts once it is verified or merged, not when a worker says done, and
cards may name each other in any order. A changed card is cancelled and added again in one transaction, because a task's
title and spec do not change (guard_task); what happened to a piece is found by its name, so nothing is lost."""
from __future__ import annotations

import re
import textwrap
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import psycopg

from ..core import globs
from ..core.ids import short
from ..errors import BenchbookError, ValidationFailed
from .pieces import check_name

if TYPE_CHECKING:
    from ..core.ledger import Ledger
    from ..core.models import Task

PLAN_TAG = "plan"
REPLACED = "replaced by plan add"
MAX_GOAL = 300
MAX_DETAIL = 8000
_HEAD = re.compile(r"(\S+?):\s+(.+)")
_FIELD = re.compile(r"\s+\|\s*(?=(?:paths|after):)")
FORMAT = "write each piece as `name: goal | paths: a/*, b.py | after: other`, its completion conditions indented below"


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
    for part in rest:
        key, _, value = part.partition(":")
        if key in values:
            problems.append(f"{piece}: {key} is given twice")
        values[key] = list(dict.fromkeys(x.strip() for x in value.split(",") if x.strip()))
    goal = goal.strip()
    if not goal or goal.startswith(("paths:", "after:")):
        problems.append(f"{piece}: no goal")
    if len(goal) > MAX_GOAL:
        problems.append(f"{piece}: the goal is over {MAX_GOAL} characters; put the conditions on indented lines")
    detail = textwrap.dedent("\n".join(body)).strip()
    if len(detail) > MAX_DETAIL:
        problems.append(f"{piece}: the completion conditions are over {MAX_DETAIL} characters")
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


def add(lg: Ledger, cards: Sequence[Card]) -> list[Added]:
    """Put CARDS in the plan. A card as it already is stays; one that differs replaces the old. Nothing is written when
    any card is refused. The intent lock serialises it with every other plan change of the project."""
    _require_code(lg)
    lg._require_decider()
    with lg._intent_transaction() as conn:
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


def show(lg: Ledger, piece: str) -> dict[str, Any]:
    _require_code(lg)
    with lg._conn() as conn:
        task = open_cards(conn, lg.project_id).get(piece)
    if task is None:
        raise BenchbookError(f"{piece} is not in the plan (benchbook plan)")
    c = Card.of(task)
    return {"piece": c.piece, "task": task.short_id, "goal": c.goal, "paths": c.paths, "after": c.after,
            "detail": c.detail}


def render_card(data: dict[str, Any]) -> str:
    lines = [f"{data['piece']}  {data['task']}  {data['goal']}"]
    lines += [f"{key}: {', '.join(data[key])}" for key in ("paths", "after") if data[key]]
    return "\n".join(lines + ([textwrap.indent(data["detail"], "  ")] if data["detail"] else []))
