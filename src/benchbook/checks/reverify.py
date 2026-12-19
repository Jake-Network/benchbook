"""`benchbook check reverify` (work order 6, W3): once a service is back, re-run the pieces whose re-run failed and
finish what can be finished with one command. Each piece's latest reported commit is re-run (check verify, recorded
without a decision); with --invalidate-environment a lead's run also invalidates the failed runs of a piece that passes
now when the failure was shared (environment suspected, or GROUP_PIECES pieces failed the same way), then decides from
the passing run. Without the flag it prints the decide commands instead. docs/code-verify.md, "After the environment
is back"."""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from ..errors import BenchbookError, PermissionDenied

if TYPE_CHECKING:
    from ..core.ledger import Ledger
    from .verify import Outcome, Recorded, Verification

# The states of benchbook status a reverify can take (code/status.py PIECE_STATES); the default is the first.
STATES = ("rerun_environment", "rerun_mismatch", "rerun_base")
# The failed runs that refute a report of PIECE at COMMIT and are not invalidated: what --invalidate-environment
# invalidates once the piece passes.
_REFUTING = """
SELECT DISTINCT e.id, e.created_at, e.metrics ->> 'failure_signature' AS signature FROM benchbook.links k
JOIN benchbook.experiments_valid e ON e.project_id = k.project_id AND e.id = k.src_id
JOIN benchbook.claims c ON c.project_id = k.project_id AND c.id = k.dst_id
WHERE k.project_id = %s AND k.relation = 'refutes' AND k.src_type = 'experiment' AND c.kind = 'completion'
  AND c.payload ->> 'piece' = %s AND c.payload ->> 'commit' = %s
ORDER BY e.created_at, e.id"""
# How each piece's report at a commit was last refuted: the newest valid refuting run's failure signature. Read from
# the refutation, not the latest run, which a reverify that passed without deciding has replaced.
_REFUTED_BY = """
SELECT DISTINCT ON (c.payload ->> 'piece', c.payload ->> 'commit') c.payload ->> 'piece' AS piece,
       c.payload ->> 'commit' AS commit, e.metrics ->> 'failure_signature' AS signature
FROM benchbook.links k
JOIN benchbook.experiments_valid e ON e.project_id = k.project_id AND e.id = k.src_id
JOIN benchbook.claims c ON c.project_id = k.project_id AND c.id = k.dst_id
WHERE k.project_id = %s AND k.relation = 'refutes' AND k.src_type = 'experiment' AND c.kind = 'completion'
ORDER BY c.payload ->> 'piece', c.payload ->> 'commit', e.created_at DESC, e.id DESC"""
_ALL = 100_000  # pieces read from status: all of them


@dataclass
class Target:
    piece: str
    commit: str
    completion: UUID
    state: str
    signature: str | None  # how its newest valid refuting run failed
    suspected: bool = False  # that failure is environment suspected (code brief), whatever the piece's state now


@dataclass
class Result:
    target: Target
    v: Verification | None
    rec: Recorded | None
    shared: int  # the pieces whose failed re-run failed this way (failure_kind), this one included
    eligible: bool = False  # passes now, and its failure was shared: those failed runs may be invalidated
    refuting: list[UUID] = field(default_factory=list)  # the valid refuting runs that failed the shared way
    other: list[UUID] = field(default_factory=list)  # valid refuting runs that failed another way: a person's
    invalidated: list[UUID] = field(default_factory=list)
    outcome: Outcome | None = None
    error: str | None = None  # the piece could not be re-run or finished (verify or decide refused); the others go on

    @property
    def stopped(self) -> bool:
        """[verify] prepare failed: the service is still down, so the next pieces would fail the same way."""
        return self.v is not None and self.v.prepared is not None and self.v.prepared.error is not None

    @property
    def passed(self) -> bool:
        return self.v is not None and self.error is None and self.v.all_passed and self.v.complete


def failure_kind(sig: str | None) -> str | None:
    """What failures count as one for "shared": the signature with each JUnit part of GROUP_MIN_MORE or more other
    failing tests reduced to its check and first test's type, whether or not every test had that type, and unless it is
    an assertion's. Looser than the brief's group_key on purpose: here it only picks which runs a piece that passes now
    may have invalidated, and the pass on the same commit is the other half of the evidence (`OperationalError +63
    more` and `+40 more`, recorded before `, all`, are one database outage)."""
    from ..packs.code.brief import _ASSERTION_TYPE, _MANY, GROUP_MIN_MORE

    if not sig:
        return None
    parts = []
    for part in sig.split("; "):
        m = _MANY.fullmatch(part)
        if m and int(m["more"]) >= GROUP_MIN_MORE and not _ASSERTION_TYPE.search(m["type"]):
            part = f"{m['check']}:* {m['type']}, many"
        parts.append(part)
    return "; ".join(parts)


def targets(lg: Ledger, states: Sequence[str] = STATES[:1], pieces: Sequence[str] = ()
            ) -> tuple[list[Target], dict[str, int]]:
    """The pieces to re-run (PIECES named, in any state, else those in STATES) and, for every piece whose re-run
    failed, how many share each failure_kind."""
    from ..code.status import pieces as status_pieces
    from ..code.status import status_params

    if bad := [s for s in states if s not in STATES]:
        raise BenchbookError(f"--state: {', '.join(bad)} is not one of {', '.join(STATES)}")
    rows = status_pieces(lg, _ALL)
    with lg._conn() as conn:
        suspected = set(status_params(conn, lg.project_id)["suspected"])
    refuted = {(r["piece"], r["commit"]): r["signature"] for r in lg.sql_internal(_REFUTED_BY, (lg.project_id,))}
    shared: dict[str, set[str]] = {}
    for r in rows:
        if r["state"] in STATES and (k := failure_kind(refuted.get((r["piece"], r["commit"])))):
            shared.setdefault(k, set()).add(r["piece"])
    if missing := [p for p in pieces if p not in {r["piece"] for r in rows}]:
        raise BenchbookError(f"--piece: no reported piece {', '.join(missing)}")
    out = []
    for r in rows:
        sig = refuted.get((r["piece"], r["commit"]))
        t = Target(r["piece"], r["commit"], r["completion"], r["state"], sig, sig is not None and sig in suspected)
        # A piece status counts as a mismatch only because a run now supports it (a reverify without the flag) is
        # still the environment suspected piece it was: the default picks it again, so the run with the flag finds it.
        state = "rerun_environment" if t.state == "rerun_mismatch" and t.suspected else t.state
        if r["piece"] in pieces if pieces else state in states:
            out.append(t)
    return out, {k: len(v) for k, v in shared.items()}


def rationale(n: int) -> str:
    return f"reverify: passes now; the failure was shared by {n} pieces"


def reverify(lg: Ledger, repo: Path, chosen: Sequence[Target], shared: dict[str, int], *,
             invalidate: bool = False) -> Iterator[Result]:
    """Re-run each target's commit and yield its result; stop after a piece whose [verify] prepare failed."""
    from ..core.ledger import DECIDERS
    from ..packs.code.brief import GROUP_PIECES
    from .verify import _decide, verify

    if invalidate and lg.role not in DECIDERS:
        raise PermissionDenied(f"--invalidate-environment invalidates runs and decides: agent '{lg.agent}' has role "
                               f"{lg.role}; only orchestrator or human may (benchbook --agent lead check reverify)")
    for t in chosen:
        kind = failure_kind(t.signature)
        n = shared.get(kind, 0) if kind else 0
        try:
            v, rec = verify(lg, t.piece, t.commit, repo=repo, claim=str(t.completion), decide=False)
        except BenchbookError as refused:  # this piece only: its commit is gone, the runner reported it, ...
            yield Result(t, None, None, n, error=str(refused))
            continue
        res = Result(t, v, rec, n)
        if res.stopped:
            yield res
            return
        if res.passed:
            # only the runs that failed the shared way: another failure of this piece is no evidence of the
            # environment, and stays for a person (review of work order 6)
            for r in lg.sql_internal(_REFUTING, (lg.project_id, t.piece, t.commit)):
                (res.refuting if kind and failure_kind(r["signature"]) == kind else res.other).append(r["id"])
            res.eligible = bool(res.refuting) and (t.suspected or n >= GROUP_PIECES)
            if res.eligible and invalidate:
                try:
                    for e in res.refuting:
                        lg.decide(e, "invalidated", "environment", rationale(n))
                        res.invalidated.append(e)
                    res.outcome = _decide(lg, v, rec, repo)
                except BenchbookError as refused:
                    res.error = str(refused)
        yield res


def base_cause(r: Result) -> str | None:
    """For a piece that still fails: "base" when every failing check fails the same way at its base, "passes" when a
    failing check passes there (the piece's own test), None when the base says neither."""
    from ..packs.code.brief import failing_base

    if r.v is None:
        return None
    if failing_base(r.v.metrics()):
        return "base"
    return "passes" if "passes_at_base" in ((r.v.base_attribution or {}).get("checks") or {}).values() else None


def line(r: Result) -> list[str]:
    """What check reverify prints for one piece: one line, and the decide commands when it may invalidate."""
    from ..core.ids import short
    from ..packs.code.brief import clip

    head = f"{r.target.piece} {r.target.commit[:12]}"
    if r.v is None or (r.error is not None and not r.invalidated):
        return [f"{head}: error: {r.error}"]
    if r.stopped:
        return [f"{head}: stopped, environment failure ({r.v.environment}): bring the service back and run again"]
    if r.v.environment is not None:
        return [f"{head}: environment: {r.v.environment}"]
    if not r.passed:
        cause = base_cause(r)
        sha = str((r.v.base_attribution or {}).get("merge_base") or "")
        base = (f" · fails at its base {sha[:12]} too" if cause == "base" else
                " · a test that passes at its base" if cause == "passes" else "")
        return [f"{head}: still fails ({clip(r.v.signature() or 'failed', 160)}){base}"]
    if not r.refuting:
        return [f"{head}: passes now; no failed run to invalidate"]
    if not r.eligible:
        return [f"{head}: passes now; its failure was not shared, so a person decides whether the failed run was the "
                "environment's (benchbook decide <run> invalidated --oracle environment)"]
    left = (f"; {', '.join(short('experiment', e) for e in r.other)} failed another way: a person decides"
            if r.other else "")
    if r.invalidated:
        decided = (f"error: {r.error}" if r.error else r.outcome.decision if r.outcome is not None
                   and r.outcome.decision else "not decided")
        return [f"{head}: passes now; invalidated {', '.join(short('experiment', e) for e in r.invalidated)} "
                f"(the failure was shared by {r.shared} pieces); {decided}{left}"]
    return [f"{head}: passes now; the failure was shared by {r.shared} pieces{left}:",
            *(f"  benchbook decide {short('experiment', e)} invalidated --oracle environment "
              f"--rationale '{rationale(r.shared)}'" for e in r.refuting)]


def summary_line(results: Sequence[Result], invalidate: bool) -> str:
    done = [r for r in results if not r.stopped and r.v is not None]
    passed = sum(r.passed for r in done)
    failed = [r for r in done if not r.passed]
    errors = sum(r.v is None or r.error is not None for r in results)
    at_base = sum(base_cause(r) == "base" for r in failed)
    passes_base = sum(base_cause(r) == "passes" for r in failed)
    why = [f"{at_base} at {'its' if at_base == 1 else 'their'} base too"] * bool(at_base) + [
        f"{passes_base} with a test that passes at {'its' if passes_base == 1 else 'their'} base"] * bool(passes_base)
    out = (f"reverify: {len(done)} piece{'' if len(done) == 1 else 's'}: {passed} pass now, {len(failed)} still "
           f"fail{'s' if len(failed) == 1 else ''}" + (f" ({', '.join(why)})" if why else ""))
    if errors:
        out += f"; {errors} error{'' if errors == 1 else 's'} (above)"
    if waiting := sum(r.eligible and not r.invalidated for r in done):
        out += (f"; {waiting} may be decided: run the commands above, or this reverify again with "
                "--invalidate-environment" if not invalidate else f"; {waiting} not invalidated")
    if results and results[-1].stopped:
        out += f"; stopped at {results[-1].target.piece}: [verify] prepare failed"
    return out


def as_json(r: Result) -> dict[str, Any]:
    from ..core.ids import short

    return {"piece": r.target.piece, "commit": r.target.commit, "state": r.target.state,
            "experiment": short("experiment", r.rec.experiment_id) if r.rec is not None else None,
            "result": "error" if r.v is None else "stopped" if r.stopped else "environment"
            if r.v.environment is not None else "pass" if r.passed else "fail",
            "error": r.error, "base_attribution": r.v.base_attribution if r.v is not None else None,
            "shared": r.shared, "eligible": r.eligible,
            "invalidated": [short("experiment", e) for e in r.invalidated],
            "left": [short("experiment", e) for e in r.other],
            "decision": r.outcome.decision if r.outcome is not None else None}
