"""`benchbook plan`: the pieces a lead will hand to subagents (code/plan.py). Exit codes: 0 ok, 1 user error."""
from __future__ import annotations

import sys
from typing import Annotated

import typer

plan_app = typer.Typer(no_args_is_help=True, help="The lead's plan: the pieces to hand out, and their order.")


@plan_app.command("add")
def add() -> None:
    """Read pieces from stdin and put them in the plan (orchestrator or human).

    One piece a line: `name: goal | paths: src/auth/* | after: other-piece`. paths and after may be left out; lines
    indented below it are its completion conditions. A piece already planned is replaced when it differs."""
    from ..code import plan
    from .main import die, emit, ledger

    if sys.stdin.isatty():
        die(f"plan add reads the pieces from stdin; {plan.FORMAT}")
    done = plan.add(ledger(), plan.parse(sys.stdin.read()))
    emit({"ok": True, "pieces": [vars(a) for a in done]},
         "\n".join(f"{a.change:<9}  {a.piece}  {a.task}" for a in done))


@plan_app.command("show")
def show(piece: Annotated[str, typer.Argument(help="The piece's name")]) -> None:
    """One piece of the plan with its completion conditions."""
    from ..code import plan
    from .main import emit, ledger

    data = plan.show(ledger(read_only=True), piece)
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
