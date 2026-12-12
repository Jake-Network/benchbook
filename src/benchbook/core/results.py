"""One read of a project's results, shared by `benchbook status`, the viewer and `benchbook demo`
(DECISIONS.md, "Results summary").

For each scope (one partition, or the whole project when settings.partition_key is not set) it gives:

- best observed: the best finite value of a valid successful run;
- best verified improvement: among claims whose current status is verified by oracle rerun, whose evidence is still
  valid and which beat a recorded baseline (not measurements), the best evidence mean (rerun_check.mean);
- the baseline the next run in the scope is compared with, as record_experiment computes it (Ledger._baseline);
- what the ledger records about the best observed configuration when it is not the verified one.

Everything is read in one REPEATABLE READ transaction, so one summary never mixes the states before and after a
concurrent write. Nothing here writes, and no decision is re-judged: the numbers are the ones the decisions stored."""
from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import TYPE_CHECKING, Any, NamedTuple

from pydantic import BaseModel, ConfigDict

from ..errors import BenchbookError
from .ids import short

if TYPE_CHECKING:
    from .ledger import Ledger

UNCLASSIFIED = "(none)"  # the selector for runs whose config has no partition_key value
_RATIONALE_MAX = 400
CHART_RUNS = 2000
_STATEMENT_MAX = 200


class _M(BaseModel):
    model_config = ConfigDict(frozen=True)


class Run(_M):
    id: str
    value: float
    author: str
    seed: int | None
    created_at: datetime
    code_ref: str | None
    config: dict[str, Any]


class EvidenceRun(_M):
    id: str
    value: float | None
    author: str
    seed: int | None
    original: bool


class Verified(_M):
    """A claim verified by rerun, with the numbers its decision stored."""
    claim: str
    kind: str
    statement: str
    decision: str
    decided_at: datetime
    decided_by: str
    mean: float
    rerun_mean: float | None
    std: float | None
    n: int
    seeds: int | None
    authors: list[str]
    original: str | None
    original_value: float | None
    original_author: str | None
    evidence: list[EvidenceRun]
    baseline: float
    baseline_text: str | None
    baseline_source: str | None
    epsilon: float | None
    code_ref: str | None
    config: dict[str, Any]


class Excluded(_M):
    claim: str
    reason: str


class ObservedStatus(_M):
    """What the ledger records about the configuration of the best observed run. state is one of verified,
    verified_excluded (verified by rerun, left out of the ranking with a reason), verified_unranked (verified by
    another oracle, or a measurement), refuted, inconclusive, supported, proposed, retracted, superseded,
    not_claimed."""
    state: str
    claim: str | None
    detail: str
    seeds: int
    authors: int
    needed_seeds: int
    needed_authors: int


class Baseline(_M):
    value: float | None
    epsilon: float
    source: str
    run: str | None


class Judgement(_M):
    claim: str
    kind: str
    statement: str
    status: str
    oracle: str | None
    decision: str | None
    decided_at: datetime | None
    decided_by: str | None
    rationale: str | None
    mean: float | None
    rerun_mean: float | None
    baseline: float | None
    epsilon: float | None


class Counts(_M):
    """total = ok + failed; invalidated counts runs of either kind that a decision invalidated, so it overlaps them.
    duplicates_rejected are records refused as duplicates: they were never stored, so they are not in total."""
    total: int
    ok: int
    failed: int
    invalidated: int
    duplicates_rejected: int


class Point(_M):
    t: datetime
    value: float
    id: str


class Mark(_M):
    t: datetime
    value: float
    claim: str
    status: str


class Chart(_M):
    """What the viewer draws: the scope's valid successful runs (the latest CHART_RUNS), the
    claims verified now at the time each was decided, and the claims decided refuted or inconclusive at their decision
    time, at the mean their decision stored. A claim verified once and later superseded, retracted or invalidated is
    not drawn: the ledger does not keep a "verified best" for past moments."""
    runs: list[Point]
    truncated: bool
    verified: list[Mark]
    judged: list[Mark]


class Scope(_M):
    partition: str | None
    selector: str | None
    label: str
    runs: Counts
    best_observed: Run | None
    higher_invalidated: Run | None
    observed_status: ObservedStatus | None
    best_verified: Verified | None
    verified: list[Verified]
    excluded: list[Excluded]
    next_baseline: Baseline
    judgements: list[Judgement]
    chart: Chart | None = None


class Results(_M):
    taken_at: datetime
    version: str
    project: str
    goal: str
    metric: str | None
    direction: str | None
    partition_key: str | None
    rerun_min_seeds: int
    rerun_min_authors: int
    selectors: list[str | None]
    scopes: list[Scope]


@contextmanager
def snapshot(lg: Ledger) -> Iterator[Any]:
    """A REPEATABLE READ transaction: every query in it sees the same committed state."""
    from . import identity

    with lg._pool(lg.url).connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")  # the first statement of the transaction
        if lg.token is not None:
            identity.authenticate(conn, lg.project_id, lg.token)
        try:
            yield conn
        finally:
            conn.rollback()  # nothing to keep: a read


def selector(partition: str | None, key: str | None) -> str | None:
    """Escape the literal missing-key selector and leading backslashes to keep every scope addressable."""
    if key is None:
        return None
    if partition is None:
        return UNCLASSIFIED
    if partition == UNCLASSIFIED or partition.startswith("\\"):
        return "\\" + partition
    return partition


def partition_value(selector: str | None) -> str | None:
    """Decode a selector returned by selector(); use only after checking membership in the available selectors."""
    if selector is None or selector == UNCLASSIFIED:
        return None
    return selector.removeprefix("\\")


def label(partition: str | None, key: str | None) -> str:
    if key is None:
        return "whole project (no partition_key)"
    return f"{key}={partition}" if partition is not None else f"runs without {key}"


def summarize(lg: Ledger, partition: str | None = None, *, chart: bool = False) -> Results:
    """Read the results. partition selects one scope by its selector (see selector()); an unknown one raises
    BenchbookError before anything is shown. chart=True adds each scope's chart data (Scope.chart)."""
    from .._version import __version__
    from .ledger import partition_epsilon

    with snapshot(lg) as conn:
        prow = conn.execute("SELECT *, now() AS taken_at FROM benchbook.projects WHERE id=%s",
                            (lg.project_id,)).fetchone()
        if prow is None:
            raise BenchbookError(f"project {lg.project_id!r} does not exist")
        st: dict[str, Any] = prow["settings"] or {}
        pk: str | None = st.get("partition_key") or None
        maximize = prow["metric_direction"] != "min"
        min_seeds, min_authors = int(st.get("rerun_min_seeds", 3)), int(st.get("rerun_min_authors", 2))
        pid = lg.project_id

        counts = {r["part"]: r for r in conn.execute(
            "SELECT e.config ->> %(pk)s::text AS part, count(*)::int AS total,"
            " count(*) FILTER (WHERE e.run_status = 'ok')::int AS ok,"
            " count(*) FILTER (WHERE e.run_status <> 'ok')::int AS failed,"
            " count(*) FILTER (WHERE v.id IS NULL)::int AS invalidated"
            " FROM benchbook.experiments e LEFT JOIN benchbook.experiments_valid v ON v.id = e.id"
            " WHERE e.project_id = %(p)s GROUP BY 1", {"pk": pk, "p": pid})}
        rejected = {r["part"]: r["n"] for r in conn.execute(
            "SELECT e.config ->> %(pk)s::text AS part, count(*)::int AS n FROM benchbook.dedup_hits h"
            " LEFT JOIN benchbook.experiments e ON e.id = h.existing_id"
            " WHERE h.project_id = %(p)s AND h.kind = 'rejected' GROUP BY 1", {"pk": pk, "p": pid})}
        parts: list[str | None] = sorted(p for p in counts if p is not None)
        if None in counts or not parts:
            parts.append(None)
        selectors = [selector(p, pk) for p in parts]
        if partition is not None:
            if pk is None:
                raise BenchbookError(f"--partition {partition}: this project has no partition_key, so its runs form "
                                     "one scope; leave --partition out")
            if partition not in selectors:
                raise BenchbookError(f"no partition {partition!r} in {pk}; the scopes are: "
                                     + ", ".join(str(s) for s in selectors))
            parts = [partition_value(partition)]

        order = "CASE WHEN %(min)s THEN e.primary_value ELSE -e.primary_value END, e.created_at, e.id"
        finite = ("e.run_status = 'ok' AND e.primary_value IS NOT NULL"
                  " AND e.primary_value NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)")
        best = {r["part"]: r for r in conn.execute(
            "SELECT DISTINCT ON (e.config ->> %(pk)s::text) e.config ->> %(pk)s::text AS part, e.*"
            f" FROM benchbook.experiments_valid e WHERE e.project_id = %(p)s AND {finite}"
            f" ORDER BY e.config ->> %(pk)s::text, {order}",
            {"pk": pk, "p": pid, "min": not maximize})}
        best_invalid = {r["part"]: r for r in conn.execute(
            "SELECT DISTINCT ON (e.config ->> %(pk)s::text) e.config ->> %(pk)s::text AS part, e.*"
            " FROM benchbook.experiments e WHERE e.project_id = %(p)s"
            " AND NOT EXISTS (SELECT 1 FROM benchbook.experiments_valid v WHERE v.id = e.id)"
            f" AND {finite} ORDER BY e.config ->> %(pk)s::text, {order}",
            {"pk": pk, "p": pid, "min": not maximize})}

        claims, cited, runs, verified, excluded, claim_scopes, ranked_by_id, reasons = _rank(conn, pid, pk, maximize)

        scopes = []
        for part in parts:
            k = counts.get(part)
            b = best.get(part)
            bi = best_invalid.get(part)
            if bi is not None and b is not None and not _better(bi["primary_value"], b["primary_value"], maximize):
                bi = None
            vs = verified.get(part, [])
            status = None
            if b is not None:
                status = _observed_status(conn, pid, pk, part, b, claims, cited, runs, ranked_by_id, reasons,
                                          min_seeds, min_authors)
            base, source, base_run = next_baseline(conn, pid, st, part, maximize, vs)
            judged = [c for c in claims if c["decided_at"] is not None and part in claim_scopes.get(c["id"], set())]
            judged.sort(key=lambda c: (c["decided_at"], c["decision_id"]), reverse=True)
            drawn = _chart(conn, pid, pk, part, vs, judged) if chart else None
            scopes.append(Scope(
                partition=part, selector=selector(part, pk), label=label(part, pk),
                runs=Counts(total=k["total"] if k else 0, ok=k["ok"] if k else 0, failed=k["failed"] if k else 0,
                            invalidated=k["invalidated"] if k else 0, duplicates_rejected=rejected.get(part, 0)),
                best_observed=_run(b), higher_invalidated=_run(bi), observed_status=status,
                best_verified=vs[0] if vs else None, verified=vs, excluded=excluded.get(part, []),
                next_baseline=Baseline(value=base, epsilon=partition_epsilon(st, part, prow["improve_epsilon"]),
                                       source=source, run=base_run),
                judgements=[_judgement(c) for c in judged[:10]], chart=drawn))
        return Results(
            taken_at=prow["taken_at"], version=__version__, project=pid, goal=prow["goal"],
            metric=prow["primary_metric"], direction=prow["metric_direction"], partition_key=pk,
            rerun_min_seeds=min_seeds, rerun_min_authors=min_authors, selectors=selectors, scopes=scopes)


class _Ranking(NamedTuple):
    claims: list[dict[str, Any]]
    cited: dict[Any, set[Any]]
    runs: dict[Any, dict[str, Any]]
    verified: dict[str | None, list[Verified]]
    excluded: dict[str | None, list[Excluded]]
    claim_scopes: dict[Any, set[str | None]]
    ranked_by_id: dict[Any, Verified]
    reasons: dict[Any, str]


def _rank(conn: Any, pid: str, pk: str | None, maximize: bool) -> _Ranking:
    """The verified improvements of every scope, best first, and the verified claims left out with the reason: the
    one ranking that status shows as best verified and that new runs are compared with (next_baseline)."""
    claims = conn.execute(
        "SELECT s.id, s.kind, s.status, s.last_oracle, s.last_decided_by, s.decided_at, s.evidence_invalidated,"
        " c.statement, c.payload, d.id AS decision_id, d.rationale, d.evidence_ids, d.oracle_detail"
        " FROM benchbook.v_claim_status s JOIN benchbook.claims c ON c.id = s.id AND c.project_id = s.project_id"
        " LEFT JOIN LATERAL (SELECT * FROM benchbook.decisions d WHERE d.project_id = s.project_id"
        "   AND d.target_type = 'claim' AND d.target_id = s.id AND d.created_at = s.decided_at"
        "   ORDER BY d.id DESC LIMIT 1) d ON true"
        " WHERE s.project_id = %s", (pid,)).fetchall()
    # Decisions judge their own evidence, not everything ever linked to the claim. A later support
    # link must not give an unrelated configuration the verdict, even in the same partition.
    cited = {c["id"]: set(c["evidence_ids"] or []) for c in claims}
    # With no explicit evidence, keep the proposal's supporting runs as they were at decision time.
    fallback = {c["id"]: c["decided_at"] for c in claims if not c["evidence_ids"]}
    for r in conn.execute(
            "SELECT dst_id, src_id, created_at FROM benchbook.links WHERE project_id = %s AND dst_type = 'claim'"
            " AND src_type = 'experiment' AND relation = 'supports'", (pid,)):
        if r["dst_id"] not in fallback:
            continue
        cutoff = fallback[r["dst_id"]]
        if cutoff is None or r["created_at"] <= cutoff:
            cited[r["dst_id"]].add(r["src_id"])
    run_ids = list({i for ids in cited.values() for i in ids})
    runs = {r["id"]: r for r in conn.execute(
        "SELECT e.id, e.dedup_key, e.config, e.config ->> %(pk)s::text AS part, e.author, e.seed, e.primary_value,"
        " e.run_status, e.code_ref, v.id IS NULL AS invalid FROM benchbook.experiments e"
        " LEFT JOIN benchbook.experiments_valid v ON v.id = e.id"
        " WHERE e.project_id = %(p)s AND e.id = ANY(%(ids)s)",
        {"pk": pk, "p": pid, "ids": run_ids})} if run_ids else {}
    valid_results = {r["ref_id"] for r in conn.execute(
        "SELECT ref_id FROM benchbook.v_partition_best WHERE project_id = %s AND status = 'verified'", (pid,))}

    verified: dict[str | None, list[Verified]] = {}
    excluded: dict[str | None, list[Excluded]] = {}
    claim_scopes: dict[Any, set[str | None]] = {}
    ranked_by_id: dict[Any, Verified] = {}
    reasons: dict[Any, str] = {}
    for c in claims:
        claim_scopes[c["id"]] = {runs[i]["part"] for i in cited.get(c["id"], ()) if i in runs}
        if c["status"] == "verified" and c["last_oracle"] == "rerun" and c["evidence_invalidated"]:
            reason = ("its evidence, or the runs its baseline came from, were invalidated after the decision; "
                      "decide again")
            reasons[c["id"]] = reason
            for part_of in claim_scopes[c["id"]] or {None}:
                excluded.setdefault(part_of, []).append(Excluded(claim=short("claim", c["id"]), reason=reason))
        elif c["status"] == "verified" and c["last_oracle"] == "rerun":
            v, why, scope = _verified(c, runs, valid_results)
            if v is not None:
                ranked_by_id[c["id"]] = v
                verified.setdefault(scope, []).append(v)
            elif why is not None:
                reasons[c["id"]] = why
                for s in (claim_scopes[c["id"]] or {scope}):
                    excluded.setdefault(s, []).append(Excluded(claim=short("claim", c["id"]), reason=why))
    for vs in verified.values():
        vs.sort(key=lambda v: (-v.mean if maximize else v.mean, v.decided_at, v.decision))
    return _Ranking(claims, cited, runs, verified, excluded, claim_scopes, ranked_by_id, reasons)


def next_baseline(conn: Any, pid: str, st: dict[str, Any], part: str | None, maximize: bool,
                  ranked: list[Verified] | None = None) -> tuple[float | None, str, str | None]:
    """(value, where it comes from, record id) a new run in this scope is compared with. By default the best verified
    improvement (its evidence mean), or before anything is verified the best single run; outcome_baseline = "best"
    keeps the best single run (DECISIONS.md, "Outcomes against the verified best")."""
    if st.get("outcome_baseline", "verified") != "best":
        if ranked is None:
            ranked = _rank(conn, pid, st.get("partition_key") or None, maximize).verified.get(part, [])
        if ranked:
            return ranked[0].mean, "the best verified improvement (the default)", ranked[0].claim
        r = conn.execute("SELECT ref_id, mean FROM benchbook.v_partition_best WHERE project_id=%s AND status='verified'"
                         " AND rank=1 AND partition IS NOT DISTINCT FROM %s", (pid, part)).fetchone()
        # A verified result claim the ranking leaves out (another oracle, or a decision that stored no rerun_check),
        # which autoresearch projects have always been compared with.
        if r is not None and r["mean"] is not None:
            return float(r["mean"]), "the verified best result claim (the default)", short("claim", r["ref_id"])
    b = conn.execute("SELECT id, primary_value FROM benchbook.v_best WHERE project_id=%s"
                     " AND partition IS NOT DISTINCT FROM %s", (pid, part)).fetchone()
    if b is None:
        return None, "none yet: the next successful run sets it", None
    source = ("the best single run in the scope (outcome_baseline = best)" if st.get("outcome_baseline") == "best"
              else "the best single run: nothing in the scope is verified yet")
    return float(b["primary_value"]), source, short("experiment", b["id"])


def _chart(conn: Any, pid: str, pk: str | None, part: str | None, verified: list[Verified],
           judged: list[dict[str, Any]]) -> Chart:
    from .ledger import _rerun_check

    rows = conn.execute(
        "SELECT id, primary_value, created_at FROM (SELECT e.id, e.primary_value, e.created_at"
        " FROM benchbook.experiments_valid e WHERE e.project_id = %(p)s AND e.run_status = 'ok'"
        " AND e.primary_value IS NOT NULL"
        " AND e.primary_value NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)"
        " AND (e.config ->> %(pk)s::text) IS NOT DISTINCT FROM %(part)s::text"
        " ORDER BY e.created_at DESC, e.id DESC LIMIT %(n)s) r ORDER BY created_at, id",
        {"p": pid, "pk": pk, "part": part, "n": CHART_RUNS + 1}).fetchall()
    truncated = len(rows) > CHART_RUNS
    runs = [Point(t=r["created_at"], value=float(r["primary_value"]), id=short("experiment", r["id"]))
            for r in rows[-CHART_RUNS:]]
    marks = []
    for c in judged:
        if c["status"] not in ("refuted", "inconclusive"):
            continue
        detail = c["oracle_detail"] if isinstance(c["oracle_detail"], dict) else {}
        check = _rerun_check(detail)
        mean = _num(check.get("mean")) if isinstance(check, dict) else _num(detail.get("mean"))
        if mean is not None:
            marks.append(Mark(t=c["decided_at"], value=mean, claim=short("claim", c["id"]), status=c["status"]))
    return Chart(runs=runs, truncated=truncated,
                 verified=sorted((Mark(t=v.decided_at, value=v.mean, claim=v.claim, status="verified")
                                  for v in verified), key=lambda m: m.t),
                 judged=sorted(marks, key=lambda m: m.t))


def _better(a: float, b: float, maximize: bool) -> bool:
    return a > b if maximize else a < b


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def _run(r: dict[str, Any] | None) -> Run | None:
    if r is None:
        return None
    return Run(id=short("experiment", r["id"]), value=float(r["primary_value"]), author=r["author"], seed=r["seed"],
               created_at=r["created_at"], code_ref=r["code_ref"],
               config=r["config"] if isinstance(r["config"], dict) else {})


def _clip(text: str | None, n: int) -> str | None:
    if text is None:
        return None
    return text if len(text) <= n else text[: n - 1] + "…"


def _verified(c: dict[str, Any], runs: dict[Any, dict[str, Any]],
              valid_results: set[Any]) -> tuple[Verified | None, str | None, str | None]:
    """The claim as a ranked verified improvement, or why it is left out of the ranking (None: silently, as for a
    measurement), with its scope."""
    from .ledger import _rerun_check, baseline_text

    check = _rerun_check(c["oracle_detail"])
    payload = c["payload"] if isinstance(c["payload"], dict) else {}
    # Ledger.decide accepts other records alongside experiments. Its rerun rule sees only unique
    # experiment ids. Preserve the order in the decision for display.
    ev = [runs[i] for i in dict.fromkeys(c["evidence_ids"] or []) if i in runs]
    parts = {r["part"] for r in ev}
    scope = next(iter(parts)) if len(parts) == 1 else None
    if not isinstance(check, dict):
        return None, "its verified decision stored no rerun_check (an older release); decide again to rank it", scope
    if check.get("measurement") is True or payload.get("measurement") is True:
        return None, None, scope  # a reproduced value, not an improvement over a baseline
    mean, base = _num(check.get("mean")), _num(check.get("baseline"))
    if mean is None or base is None:
        return None, "its decision recorded no mean or no baseline (an unscored project, or an older release)", scope
    if not ev or check.get("n", len(ev)) != len(ev):
        return None, "some of its evidence runs cannot be read", scope
    if gone := [short("experiment", r["id"]) for r in ev if r["invalid"]]:
        return None, f"evidence {', '.join(gone)} was invalidated after the decision; decide again", scope
    if len(parts) != 1:
        return None, "its evidence runs are in more than one scope", scope
    if c["kind"] == "result" and c["id"] not in valid_results:
        return None, "its result payload does not match its evidence (partition, code_ref, origin or mean)", scope
    original = check.get("original")
    orig = next((r for r in ev if str(r["id"]) == str(original)), None)
    values = [float(r["primary_value"]) for r in ev if _num(r["primary_value"]) is not None]
    std = None
    if len(values) >= 2:
        m = sum(values) / len(values)
        std = math.sqrt(sum((x - m) ** 2 for x in values) / (len(values) - 1))
    first = orig or (ev[0] if ev else None)
    return Verified(
        claim=short("claim", c["id"]), kind=c["kind"], statement=_clip(c["statement"], _STATEMENT_MAX) or "",
        decision=short("decision", c["decision_id"]), decided_at=c["decided_at"], decided_by=c["last_decided_by"],
        mean=mean, rerun_mean=_num(check.get("rerun_mean")), std=std, n=len(ev),
        seeds=check.get("seeds") if isinstance(check.get("seeds"), int) else None,
        authors=[a for a in check.get("authors") or [] if isinstance(a, str)],
        original=short("experiment", orig["id"]) if orig else None,
        original_value=_num(orig["primary_value"]) if orig else None,
        original_author=orig["author"] if orig else None,
        evidence=[EvidenceRun(id=short("experiment", r["id"]), value=_num(r["primary_value"]), author=r["author"],
                              seed=r["seed"], original=orig is not None and r["id"] == orig["id"]) for r in ev],
        baseline=base, baseline_text=baseline_text(check),
        baseline_source=check.get("baseline_source") if isinstance(check.get("baseline_source"), str) else None,
        epsilon=_num(check.get("epsilon")), code_ref=first["code_ref"] if first else None,
        config=first["config"] if first and isinstance(first["config"], dict) else {}), None, scope


def _observed_status(conn: Any, pid: str, pk: str | None, part: str | None, best: dict[str, Any],
                     claims: Sequence[dict[str, Any]], cited: dict[Any, set[Any]], runs: dict[Any, dict[str, Any]],
                     verified: dict[Any, Verified], excluded: dict[Any, str], min_seeds: int,
                     min_authors: int) -> ObservedStatus:
    key = best["dedup_key"]
    agg = conn.execute(
        "SELECT count(DISTINCT seed)::int AS seeds, count(DISTINCT author)::int AS authors"
        " FROM benchbook.experiments_valid WHERE project_id = %(p)s AND dedup_key = %(k)s AND run_status = 'ok'"
        " AND (config ->> %(pk)s::text) IS NOT DISTINCT FROM %(part)s::text",
        {"p": pid, "k": key, "pk": pk, "part": part}).fetchone()
    seeds, authors = agg["seeds"], agg["authors"]
    common = {"seeds": seeds, "authors": authors, "needed_seeds": min_seeds, "needed_authors": min_authors}
    about = [c for c in claims if any(
        runs[i]["part"] == part and runs[i]["dedup_key"] == key for i in cited[c["id"]] if i in runs)]
    decided = sorted((c for c in about if c["decided_at"] is not None),
                     key=lambda c: (c["decided_at"], c["decision_id"]), reverse=True)
    # Each claim contributes only its current decision. A later decision about a separate claim
    # cannot override a still-valid verification of this configuration.
    for c in decided:
        if (v := verified.get(c["id"])) is not None:
            return ObservedStatus(state="verified", claim=v.claim,
                                  detail=f"its configuration is verified: evidence mean {v.mean:.6g} over {v.n} runs",
                                  **common)
    if decided:
        c = decided[0]
        if c["id"] in excluded:
            return ObservedStatus(state="verified_excluded", claim=short("claim", c["id"]),
                                  detail=f"verified, but not ranked: {excluded[c['id']]}", **common)
        why = _clip(c["rationale"], _RATIONALE_MAX) or ""
        state = c["status"]
        cid = short("claim", c["id"])
        if state in ("refuted", "inconclusive"):
            detail = f"{state} ({c['last_oracle']}): {why}"
        elif state == "verified":  # by another oracle, or a measurement: not ranked as an improvement
            state = "verified_unranked"
            detail = (f"verified by oracle {c['last_oracle']}, which is not ranked: the ranking takes rerun decisions "
                      f"that beat a baseline: {why}")
        elif state == "supported":
            detail = f"claimed and supported, not verified: {_needs(seeds, authors, min_seeds, min_authors)}"
        else:
            detail = f"{state}: {why}"
        return ObservedStatus(state=state, claim=cid, detail=detail, **common)
    if about:
        c = about[0]
        return ObservedStatus(state="proposed", claim=short("claim", c["id"]),
                              detail=f"claimed, not decided: {_needs(seeds, authors, min_seeds, min_authors)}",
                              **common)
    return ObservedStatus(state="not_claimed", claim=None,
                          detail="no claim cites this configuration in its current evidence: "
                                 + _needs(seeds, authors, min_seeds, min_authors),
                          **common)


def _needs(seeds: int, authors: int, min_seeds: int, min_authors: int) -> str:
    have = f"{seeds} seed{'s' * (seeds != 1)} by {authors} author{'s' * (authors != 1)}"
    if seeds >= min_seeds and authors >= min_authors:
        return f"{have}, enough runs for the rerun rule; no verified decision yet"
    return f"{have}; the rerun rule needs {min_seeds} seeds and {min_authors} authors"


def _judgement(c: dict[str, Any]) -> Judgement:
    from .ledger import _rerun_check

    check = _rerun_check(c["oracle_detail"])
    check = check if isinstance(check, dict) else {}
    return Judgement(
        claim=short("claim", c["id"]), kind=c["kind"], statement=_clip(c["statement"], _STATEMENT_MAX) or "",
        status=c["status"], oracle=c["last_oracle"],
        decision=short("decision", c["decision_id"]) if c["decision_id"] else None,
        decided_at=c["decided_at"], decided_by=c["last_decided_by"],
        rationale=_clip(c["rationale"], _RATIONALE_MAX), mean=_num(check.get("mean")),
        rerun_mean=_num(check.get("rerun_mean")), baseline=_num(check.get("baseline")),
        epsilon=_num(check.get("epsilon")))


def first_sentence(text: str | None, limit: int = 240) -> str:
    """The first sentence of a long rationale, for one line of text; the summary keeps the whole of it."""
    if not text or len(text) <= limit:
        return text or ""
    cut = text.find(". ")
    return text[: cut + 1] if 0 < cut < limit else text[: limit - 1] + "…"


def fmt(v: float | None) -> str:
    return "—" if v is None else f"{v:.6g}"


def text(res: Results) -> list[str]:
    """The plain-text lines `benchbook status` and `benchbook demo` print."""
    out = []
    metric = f"{res.metric} ({res.direction})" if res.metric else "no primary metric"
    for s in res.scopes:
        r = s.runs
        out.append(f"{s.label}: {r.total} runs ({r.ok} ok, {r.failed} failed; {r.invalidated} of them invalidated), "
                   f"{r.duplicates_rejected} duplicate{'s' * (r.duplicates_rejected != 1)} refused · {metric}")
        b = s.best_observed
        if b is None:
            out.append("  best observed           none yet")
        else:
            out.append(f"  best observed           {fmt(b.value)}  {b.id} by {b.author}"
                       + (f", seed {b.seed}" if b.seed is not None else "") + " (one run)")
            if s.observed_status is not None and s.observed_status.state != "verified":
                out.append(f"    why not verified      {first_sentence(s.observed_status.detail)}"
                           + (f" [{s.observed_status.claim}]" if s.observed_status.claim else ""))
        if s.higher_invalidated is not None:
            out.append(f"    better, invalidated   {fmt(s.higher_invalidated.value)}  {s.higher_invalidated.id}")
        v = s.best_verified
        if v is None:
            out.append("  best verified           none yet: no claim in this scope is verified by rerun against a "
                       "baseline")
        else:
            ind = f", independent reruns {fmt(v.rerun_mean)}" if v.rerun_mean is not None else ""
            out.append(f"  best verified           {fmt(v.mean)}  {v.claim} evidence mean over {v.n} runs{ind} "
                       f"({v.decision})")
            out.append(f"    compared with         {v.baseline_text or fmt(v.baseline)}"
                       + (f", epsilon {v.epsilon:g}" if v.epsilon is not None else ""))
        for e in s.excluded:
            out.append(f"    not ranked            {e.claim}: {e.reason}")
        nb = s.next_baseline
        out.append(f"  next run compared with  {fmt(nb.value)}" + (f" {nb.run}" if nb.run else "")
                   + f", epsilon {nb.epsilon:g}: {nb.source}")
    return out
