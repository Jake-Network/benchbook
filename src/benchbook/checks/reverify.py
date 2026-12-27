"""`benchbook check reverify` (work order 6, W3): once a service is back, re-run the pieces whose re-run failed and
finish what can be finished with one command.

Two phases. First every chosen piece's latest reported commit is re-run (check verify, recorded without a decision).
Then, for each piece that passes now, its failed runs are sorted by the evidence that the failure was the
environment's, and with --invalidate-environment a lead's reverify invalidates those runs and decides from the passing
one; without the flag it prints the decide commands. Evidence is one of (DECISIONS.md, "check reverify"):

- the run's signature is environment suspected (code brief, suspected_signatures: 3 or more pieces' failures);
- the run failed exactly as the piece's newest refutation did, and GROUP_PIECES other pieces whose refutation is of
  the same kind (failure_kind) pass now in this same reverify;
- an earlier reverify invalidated a run of the same signature for this report (its decision is the stored evidence:
  a reverify cut off between invalidating and deciding finishes on the next one).

A run of the piece that failed another way is a person's. docs/code-verify.md, "After the environment is back"."""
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

# The states of benchbook status a reverify can take (code/status.py PIECE_STATES).
STATES = ("rerun_environment", "rerun_mismatch", "rerun_base", "rerun_undecided")
RATIONALE = "reverify: "  # the start of every decision a reverify writes: the evidence a later one resumes from
# The valid runs that refute a report of PIECE at COMMIT, oldest first.
_REFUTING = """
SELECT DISTINCT e.id, e.created_at, e.metrics ->> 'failure_signature' AS signature FROM benchbook.links k
JOIN benchbook.experiments_valid e ON e.project_id = k.project_id AND e.id = k.src_id
JOIN benchbook.claims c ON c.project_id = k.project_id AND c.id = k.dst_id
WHERE k.project_id = %s AND k.relation = 'refutes' AND k.src_type = 'experiment' AND c.kind = 'completion'
  AND c.payload ->> 'piece' = %s AND c.payload ->> 'commit' = %s
ORDER BY e.created_at, e.id"""
# Each report's newest valid refutation: how the piece failed. Read from the refutation, not the latest run, which a
# reverify without the flag replaces with its passing one.
_REFUTED_BY = """
SELECT DISTINCT ON (c.payload ->> 'piece', c.payload ->> 'commit') c.payload ->> 'piece' AS piece,
       c.payload ->> 'commit' AS commit, e.metrics ->> 'failure_signature' AS signature
FROM benchbook.links k
JOIN benchbook.experiments_valid e ON e.project_id = k.project_id AND e.id = k.src_id
JOIN benchbook.claims c ON c.project_id = k.project_id AND c.id = k.dst_id
WHERE k.project_id = %s AND k.relation = 'refutes' AND k.src_type = 'experiment' AND c.kind = 'completion'
ORDER BY c.payload ->> 'piece', c.payload ->> 'commit', e.created_at DESC, e.id DESC"""
# The signatures of refuting runs an earlier reverify invalidated, by report.
_REVERIFIED = """
SELECT DISTINCT c.payload ->> 'piece' AS piece, c.payload ->> 'commit' AS commit,
       e.metrics ->> 'failure_signature' AS signature
FROM benchbook.links k
JOIN benchbook.experiments e ON e.project_id = k.project_id AND e.id = k.src_id
JOIN benchbook.claims c ON c.project_id = k.project_id AND c.id = k.dst_id
JOIN benchbook.decisions d ON d.project_id = k.project_id AND d.target_id = e.id AND d.new_status = 'invalidated'
WHERE k.project_id = %s AND k.relation = 'refutes' AND k.src_type = 'experiment' AND c.kind = 'completion'
  AND d.rationale LIKE 'reverify: %%'"""
_ALL = 100_000  # pieces read from status: all of them


@dataclass
class Target:
    piece: str
    commit: str
    completion: UUID
    state: str  # as benchbook status shows it
    signature: str | None  # its newest valid refutation's
    suspected: bool = False  # that signature is environment suspected
    reverified: set[str] = field(default_factory=set)  # signatures an earlier reverify invalidated for this report


@dataclass
class Result:
    target: Target
    v: Verification | None
    rec: Recorded | None
    error: str | None = None  # could not be re-run or finished (verify or decide refused); the others go on
    evidence: dict[UUID, str] = field(default_factory=dict)  # refuting run -> why it was the environment's
    other: list[UUID] = field(default_factory=list)  # refuting runs without that evidence: a person's
    invalidated: list[UUID] = field(default_factory=list)
    outcome: Outcome | None = None

    @property
    def stopped(self) -> bool:
        """[verify] prepare failed: the service is still down, so the next pieces would fail the same way."""
        return self.v is not None and self.v.prepared is not None and self.v.prepared.error is not None

    @property
    def passed(self) -> bool:
        return self.v is not None and self.error is None and self.v.all_passed and self.v.complete

    @property
    def decidable(self) -> bool:
        """Passes now and every refuting run left has evidence: invalidating them leaves only passing runs."""
        return self.passed and not self.other and (bool(self.evidence) or bool(self.target.reverified))


def failure_kind(sig: str | None) -> str | None:
    """What failures of different pieces count as one in a reverify's batch: the signature with each JUnit part of
    GROUP_MIN_MORE or more other failing tests reduced to its check and first test's type, unless that is an
    assertion's (`OperationalError +63 more` and `+40 more`, recorded before `, all`, are one database outage)."""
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


@dataclass
class Selection:
    targets: list[Target]
    suspected: set[str]  # environment suspected signatures (status_params)


def targets(lg: Ledger, states: Sequence[str] | None = None, pieces: Sequence[str] = ()) -> Selection:
    """The pieces to re-run: PIECES named, in any state; else those in STATES as benchbook status shows them; else
    (the default) the environment suspected ones, with those whose newest refutation is environment suspected though a
    reverify's passing run since made them a mismatch, and those an earlier reverify left undecided."""
    from ..code.plan import chosen as last_tries
    from ..code.status import pieces as status_pieces
    from ..code.status import status_params

    if states is not None and (bad := [s for s in states if s not in STATES]):
        raise BenchbookError(f"--state: {', '.join(bad)} is not one of {', '.join(STATES)}")
    rows = status_pieces(lg, _ALL)
    was = {r["piece"] for r in rows}
    if planned := last_tries(lg):  # the plan judges a piece at its last try's commit, not at its newest report's
        rows = [r for r in rows if r["piece"] not in planned] + status_pieces(
            lg, _ALL, {name: commit for name, commit in planned.items() if commit})
        if waiting := [p for p in pieces if p in planned and planned[p] is None and p in was]:
            raise BenchbookError(f"--piece: the last try of {', '.join(waiting)} has nothing to re-run "
                                 "(benchbook plan says what it waits for)")
    with lg._conn() as conn:
        suspected = set(status_params(conn, lg.project_id)["suspected"])
    refuted = {(r["piece"], r["commit"]): r["signature"] for r in lg.sql_internal(_REFUTED_BY, (lg.project_id,))}
    reverified: dict[tuple[str, str], set[str]] = {}
    for r in lg.sql_internal(_REVERIFIED, (lg.project_id,)):
        reverified.setdefault((r["piece"], r["commit"]), set()).add(r["signature"])
    if missing := [p for p in pieces if p not in {r["piece"] for r in rows}]:
        raise BenchbookError(f"--piece: no reported piece {', '.join(missing)}")
    out = []
    for r in rows:
        key = (r["piece"], r["commit"])
        sig = refuted.get(key)
        t = Target(r["piece"], r["commit"], r["completion"], r["state"], sig, sig in suspected,
                   reverified.get(key, set()))
        if pieces:
            chosen = t.piece in pieces
        elif states is not None:
            chosen = t.state in states
        else:
            chosen = (t.state == "rerun_environment" or (t.state == "rerun_mismatch" and t.suspected)
                      or (t.state in STATES and bool(t.reverified)))
        if chosen:
            out.append(t)
    return Selection(out, suspected)


def run(lg: Ledger, repo: Path, chosen: Sequence[Target], *, invalidate: bool = False) -> Iterator[Result]:
    """Phase one: re-run each target's commit, recorded without a decision; stop after a piece whose [verify] prepare
    failed."""
    from ..code.plan import report_for
    from ..core.ledger import DECIDERS
    from .verify import verify

    if invalidate and lg.role not in DECIDERS:
        raise PermissionDenied(f"--invalidate-environment invalidates runs and decides: agent '{lg.agent}' has role "
                               f"{lg.role}; only orchestrator or human may (benchbook --agent lead check reverify)")
    for t in chosen:
        claim: str | None = str(t.completion)
        reporter = None
        if lg.role in DECIDERS and lg.claim_status(t.completion) == "superseded":  # by an earlier try's late verdict
            claim, reporter = report_for(lg, t.piece, t.commit)  # one that can still be decided
        try:
            v, rec = verify(lg, t.piece, t.commit, repo=repo, claim=claim, reported_by=reporter, decide=False,
                            trace_ref={"source": "reverify"})
        except BenchbookError as refused:  # this piece only: its commit is gone, the runner reported it, ...
            yield Result(t, None, None, error=str(refused))
            continue
        res = Result(t, v, rec)
        yield res
        if res.stopped:
            return


def _sort(lg: Ledger, r: Result, suspected: set[str], batch: dict[str, set[str]]) -> list[dict[str, Any]]:
    """Read r's valid refuting runs now and sort them into r.evidence and r.other; returns them."""
    from ..packs.code.brief import GROUP_PIECES

    t = r.target
    rows = lg.sql_internal(_REFUTING, (lg.project_id, t.piece, t.commit))
    kind = failure_kind(t.signature)
    others = batch.get(kind, set()) - {t.piece} if kind else set()
    r.evidence, r.other = {}, []
    for x in rows:
        sig = x["signature"]
        if sig is not None and sig in suspected:
            r.evidence[x["id"]] = "the failure is environment suspected"
        elif sig is not None and sig == t.signature and len(others) >= GROUP_PIECES:
            r.evidence[x["id"]] = f"{len(others)} other pieces that failed this way pass now too"
        elif sig is not None and sig in t.reverified:
            r.evidence[x["id"]] = "an earlier reverify invalidated this failure"
        else:
            r.other.append(x["id"])
    return rows


def rationale(why: str) -> str:
    return f"{RATIONALE}passes now; {why}"


def settle(lg: Ledger, repo: Path, results: Sequence[Result], suspected: set[str], *, invalidate: bool) -> None:
    """Phase two: sort each passing piece's failed runs by their evidence (_sort); with invalidate, under a lock of
    the report, invalidate the runs with evidence, and decide from the passing run once no refutation is left."""
    from .verify import _decide

    batch: dict[str, set[str]] = {}  # failure_kind -> the pieces of this reverify that failed so and pass now
    for r in results:
        if r.passed and (kind := failure_kind(r.target.signature)):
            batch.setdefault(kind, set()).add(r.target.piece)
    for r in results:
        if not r.passed:
            continue
        _sort(lg, r, suspected, batch)
        if not invalidate or not r.decidable:
            continue
        assert r.v is not None and r.rec is not None and r.rec.claim_id is not None
        try:
            with lg._conn() as conn:  # one reverify of a report at a time; check verify's own lock is taken inside
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"benchbook reverify {r.rec.claim_id}",))
                _sort(lg, r, suspected, batch)  # what another lead's reverify left
                if r.other:
                    continue
                for e, why in r.evidence.items():
                    lg.decide(e, "invalidated", "environment", rationale(why))
                    r.invalidated.append(e)
                if lg.claim_status(r.rec.claim_id) not in ("verified", "refuted", "retracted", "superseded"):
                    r.outcome = _decide(lg, r.v, r.rec, repo)
        except BenchbookError as refused:
            r.error = str(refused)


def run_line(r: Result) -> str:
    """Phase one's line for a piece."""
    head = f"{r.target.piece} {r.target.commit[:12]}"
    if r.v is None:
        return f"{head}: error: {r.error}"
    if r.stopped:
        return f"{head}: stopped, environment failure ({r.v.environment}): bring the service back and run again"
    if r.v.environment is not None:
        return f"{head}: environment: {r.v.environment}"
    if r.passed:
        return f"{head}: passes now"
    from ..packs.code.brief import clip

    cause = base_cause(r)
    sha = str((r.v.base_attribution or {}).get("merge_base") or "")
    base = (f" · fails at its base {sha[:12]} too" if cause == "base" else
            " · a test that passes at its base" if cause == "passes" else "")
    return f"{head}: still fails ({clip(r.v.signature() or 'failed', 160)}){base}"


def settle_lines(r: Result, invalidate: bool) -> list[str]:
    """Phase two's lines for a piece that passes now."""
    from ..core.ids import short

    if not r.passed:
        return []
    head = f"{r.target.piece} {r.target.commit[:12]}"
    left = (f"; {', '.join(short('experiment', e) for e in r.other)} failed another way, or without a shared failure: "
            "a person decides (benchbook decide <run> invalidated --oracle environment)" if r.other else "")
    if r.error is not None:
        return [f"{head}: error: {r.error}"]
    if r.outcome is not None:
        done = f"invalidated {', '.join(short('experiment', e) for e in r.invalidated)}; " if r.invalidated else ""
        return [f"{head}: {done}{r.outcome.decision or r.outcome.reason}"]
    if not r.evidence and not r.other:
        return [] if not r.target.reverified else [f"{head}: no failed run left; run with --invalidate-environment "
                                                   "to decide"]
    if not r.evidence or invalidate:
        return [f"{head}: not decided{left}"]
    return [f"{head}: may be decided{left}:",
            *(f"  benchbook decide {short('experiment', e)} invalidated --oracle environment "
              f"--rationale '{rationale(why)}'" for e, why in r.evidence.items())]


def base_cause(r: Result) -> str | None:
    """For a piece that still fails: "base" when every failing check fails the same way at its base, "passes" when a
    failing check passes there (the piece's own test), None when the base says neither."""
    from ..packs.code.brief import failing_base

    if r.v is None:
        return None
    if failing_base(r.v.metrics()):
        return "base"
    return "passes" if "passes_at_base" in ((r.v.base_attribution or {}).get("checks") or {}).values() else None


def summary_line(results: Sequence[Result], invalidate: bool) -> str:
    done = [r for r in results if not r.stopped and r.v is not None]
    passed = sum(r.passed for r in done)
    failed = [r for r in done if not r.passed]
    errors = sum(r.error is not None for r in results)
    at_base = sum(base_cause(r) == "base" for r in failed)
    passes_base = sum(base_cause(r) == "passes" for r in failed)
    why = [f"{at_base} at {'its' if at_base == 1 else 'their'} base too"] * bool(at_base) + [
        f"{passes_base} with a test that passes at {'its' if passes_base == 1 else 'their'} base"] * bool(passes_base)
    out = (f"reverify: {len(done)} piece{'' if len(done) == 1 else 's'}: {passed} pass now, {len(failed)} still "
           f"fail{'s' if len(failed) == 1 else ''}" + (f" ({', '.join(why)})" if why else ""))
    if decided := sum(r.outcome is not None and r.outcome.decision is not None for r in results):
        out += f"; {decided} decided"
    if errors:
        out += f"; {errors} error{'' if errors == 1 else 's'} (above)"
    if not invalidate and (waiting := sum(r.decidable for r in done)):
        out += (f"; {waiting} may be decided: run the commands above, or this reverify again with "
                "--invalidate-environment")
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
            "evidence": {short("experiment", e): why for e, why in r.evidence.items()},
            "invalidated": [short("experiment", e) for e in r.invalidated],
            "left": [short("experiment", e) for e in r.other],
            "decision": r.outcome.decision if r.outcome is not None else None}
