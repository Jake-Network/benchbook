"""`benchbook plan`: the pieces a lead will hand to subagents (code/plan.py). Exit codes: 0 ok, 1 user error."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer

plan_app = typer.Typer(invoke_without_command=True,
                       help="The lead's plan: which pieces can start, wait, need you, or can be merged.")


@plan_app.callback()
def board(
    ctx: typer.Context,
    everything: Annotated[bool, typer.Option("--all", help="Merged and cancelled pieces too")] = False,
) -> None:
    """The pieces of the plan and what became of each, from the ledger and this checkout's HEAD.

    Nobody sets a state: a subagent's start and end, its report's re-run and the merge change it."""
    if ctx.invoked_subcommand is not None:
        return
    from ..code import plan
    from .main import emit, ledger

    lg = ledger(read_only=True)
    plan._require_code(lg)
    b = plan.board(lg, _repo(), everything=everything)
    items = b.items if everything else b.open
    emit({"open": len(b.open), "needs_you": b.count(plan.NEEDS_YOU), "merged": b.count(plan.MERGED),
          "head_known": b.head_known, "pieces": [vars(i) for i in items]}, plan.render(b, everything))


def _repo() -> Path | None:
    from ..checks.run import find_repo

    return find_repo(Path.cwd())


@plan_app.command("add")
def add() -> None:
    """Read pieces from stdin and put them in the plan (orchestrator or human).

    One piece a line: `name: goal | paths: src/auth/* | after: other-piece`. paths and after may be left out; lines
    indented below it are its requirements, in full: a later session has nothing else of the request. A piece already
    planned is replaced when it differs."""
    from ..code import plan
    from .main import die, emit, ledger

    if sys.stdin.isatty():
        die(f"plan add reads the pieces from stdin; {plan.FORMAT}")
    done = plan.add(ledger(), plan.parse(sys.stdin.read()), _repo())
    emit({"ok": True, "pieces": [vars(a) for a in done]},
         "\n".join(f"{a.change:<9}  {a.piece}  {a.task}" for a in done))


@plan_app.command("show")
def show(piece: Annotated[str, typer.Argument(help="The piece's name")]) -> None:
    """One piece of the plan with its requirements."""
    from ..code import plan
    from .main import emit, ledger

    data = plan.show(ledger(read_only=True), piece, _repo())
    emit(data, plan.render_card(data))


@plan_app.command("cancel")
def cancel(
    pieces: Annotated[list[str], typer.Argument(help="The pieces to take out of the plan")],
    reason: Annotated[str, typer.Option("--reason", "-m")] = "",
) -> None:
    """Take pieces out of the plan (orchestrator or human)."""
    from ..code import plan
    from .main import emit, ledger

    done = plan.cancel(ledger(), pieces, reason)
    emit({"ok": True, "cancelled": [{"piece": t.spec["piece"], "task": t.short_id} for t in done]},
         "\n".join(f"cancelled  {t.spec['piece']}  {t.short_id}" for t in done))
