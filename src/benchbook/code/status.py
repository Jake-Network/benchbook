"""Code project status and the local cache read by a harness status line."""
from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..core.ledger import Ledger

RECORDING_STOPPED = "benchbook: recording stopped: "

# Count each piece at its most recently reported active commit, even when several agents reported that commit.
# Verification and disagreements are read from the ledger. A failed rerun leaves a refutation before a decision.
# PIECE_STATES is shared by the counts (benchbook status, the statusline) and the viewer's list of pieces, so the two
# cannot disagree about a piece.
_PIECE_STATES = """
WITH reports AS (
  SELECT c.id, c.payload ->> 'piece' AS piece, c.payload ->> 'commit' AS commit, c.author,
         s.created_at, {status} AS status, s.last_oracle, s.n_support, s.n_refute, s.evidence_invalidated
  FROM benchbook.claims c JOIN benchbook.v_claim_status s ON s.project_id = c.project_id AND s.id = c.id
  WHERE c.project_id = %(project)s AND c.kind = 'completion'
    AND s.status <> ALL ({left_out})
    AND c.payload ->> 'piece' IS NOT NULL AND c.payload ->> 'commit' IS NOT NULL
), latest AS (
  SELECT DISTINCT ON (piece) piece, commit, id, author, created_at FROM reports {chosen}
  ORDER BY piece, created_at DESC, id DESC
), judged AS (
  SELECT r.piece,
         CASE WHEN bool_or(r.status = 'refuted' OR (r.status = 'inconclusive' AND r.last_oracle = 'rerun')
                           OR (r.status <> 'verified' AND r.n_refute > 0)) THEN 'rerun_mismatch'
              WHEN bool_or(r.status = 'verified' AND NOT r.evidence_invalidated) THEN 'verified'
              WHEN bool_or(r.status IN ('proposed', 'inconclusive') AND r.n_support > 0) THEN 'rerun_undecided'
              ELSE 'reported_only' END AS state
  FROM reports r JOIN latest l USING (piece, commit)
  GROUP BY r.piece
), refuted AS (
  -- a mismatch's newest refuting run, when no run supports a report of that commit: runs that disagree (a retry that
  -- passed) stay a mismatch for a person
  SELECT j.piece, (
           SELECT e.metrics FROM benchbook.links k
           JOIN benchbook.experiments_valid e ON e.project_id = k.project_id AND e.id = k.src_id
           WHERE k.project_id = %(project)s AND k.relation = 'refutes' AND k.src_type = 'experiment'
             AND k.dst_id IN (SELECT r.id FROM reports r WHERE r.piece = j.piece AND r.commit = l.commit)
           ORDER BY e.created_at DESC, e.id DESC LIMIT 1) AS metrics
  FROM judged j JOIN latest l USING (piece)
  WHERE j.state = 'rerun_mismatch' AND NOT EXISTS (
    SELECT 1 FROM reports r WHERE r.piece = j.piece AND r.commit = l.commit
      AND (r.n_support > 0 OR r.status = 'inconclusive'))
), pieces AS (
  -- rerun_base: every failing check of that run fails the same way at the piece base a lead recorded
  -- (metrics.base_attribution, W2); rerun_environment: it failed with a signature the code brief groups as
  -- environment suspected
  SELECT j.piece, CASE
           WHEN f.metrics -> 'base_attribution' ->> 'source' = 'piece'
             AND EXISTS (SELECT 1 FROM jsonb_each_text(CASE WHEN jsonb_typeof(f.metrics -> 'checks') = 'object'
                                                            THEN f.metrics -> 'checks' ELSE '{}' END) c
                         WHERE c.value IN ('fail', 'timeout'))
             AND NOT EXISTS (
               SELECT 1 FROM jsonb_each_text(CASE WHEN jsonb_typeof(f.metrics -> 'checks') = 'object'
                                                  THEN f.metrics -> 'checks' ELSE '{}' END) c
               WHERE c.value IN ('fail', 'timeout')
                 AND f.metrics -> 'base_attribution' -> 'checks' ->> c.key IS DISTINCT FROM 'fails_at_base')
           THEN 'rerun_base'
           WHEN f.metrics ->> 'failure_signature' = ANY(%(suspected)s::text[]) THEN 'rerun_environment'
           ELSE j.state END AS state
  FROM judged j LEFT JOIN refuted f USING (piece)
)"""


def _states(status: str, left_out: str, chosen: str = "") -> str:
    # not str.format: the SQL has braces of its own
    return _PIECE_STATES.replace("{status}", status).replace("{left_out}", left_out).replace("{chosen}", chosen)


PIECE_STATES = _states("s.status", "ARRAY['retracted', 'superseded']")
# The same rules for the commit of each piece that the caller names (names, commits: arrays of one length), not its
# newest report: the lead's plan knows which one the last try gave. A superseded report counts as it stood, since a
# later verdict of an earlier try supersedes it too.
CHOSEN_STATES = _states("CASE WHEN s.status = 'superseded' THEN 'proposed' ELSE s.status END", "ARRAY['retracted']",
                        "JOIN unnest(%(names)s::text[], %(commits)s::text[]) AS chosen(piece, commit)"
                        " USING (piece, commit)")
# The failure signatures of discarded approaches, project-wide, with the brief's filter (packs/code/brief.py
# DISCARDED): status_params groups them as the brief does.
DISCARDED_SIGNATURES = """
SELECT c.payload ->> 'piece' AS piece, c.payload ->> 'signature' AS signature
FROM benchbook.v_claim_status s JOIN benchbook.claims c ON c.project_id = s.project_id AND c.id = s.id
WHERE s.project_id = %s AND s.kind = 'observation' AND 'discarded' = ANY(s.tags) AND s.n_support > 0
  AND s.status NOT IN ('refuted', 'retracted', 'superseded') AND NOT c.payload ? 'noted_by'
  AND c.payload ->> 'signature' IS NOT NULL
"""
# The signatures of the runs that refute a completion: one of the brief's groups by group_key, not by its exact text (a
# retry that failed with another count leaves no discarded claim of its own).
REFUTING_SIGNATURES = """
SELECT DISTINCT e.metrics ->> 'failure_signature' AS signature FROM benchbook.links k
JOIN benchbook.experiments_valid e ON e.project_id = k.project_id AND e.id = k.src_id
WHERE k.project_id = %s AND k.relation = 'refutes' AND k.src_type = 'experiment'
  AND e.metrics ->> 'failure_signature' IS NOT NULL
"""
COUNTS = PIECE_STATES + """
SELECT count(*) FILTER (WHERE state = 'verified') AS verified,
       count(*) FILTER (WHERE state = 'rerun_undecided') AS rerun_undecided,
       count(*) FILTER (WHERE state = 'reported_only') AS reported_only,
       count(*) FILTER (WHERE state = 'rerun_mismatch') AS rerun_mismatch,
       count(*) FILTER (WHERE state = 'rerun_environment') AS rerun_environment,
       count(*) FILTER (WHERE state = 'rerun_base') AS rerun_base,
       (SELECT count(*) FROM benchbook.v_claim_status
        WHERE project_id = %(project)s AND kind = 'observation' AND 'out-of-scope' = ANY(tags)
          AND status IN ('proposed', 'inconclusive')) AS open_findings
FROM pieces
"""
# Each counted piece with its latest report and the latest check run of that report's commit: its verdict and failure
# signature. A re-run (check verify, the hook's re-run in a clean worktree) comes before a newer run in the
# implementer's own checkout (metrics.via), whose pass decides nothing. A run in a checkout with uncommitted changes
# (metrics.worktree_dirty) tested something other than the commit and is left out. The state counts are window
# functions over the same rows, so the cards above the list are of the same snapshot and count past the LIMIT.
# Mismatches come first.
_PIECES = """
SELECT p.piece, p.state, l.commit, l.id AS completion, l.author AS reported_by, l.created_at AS reported_at,
       r.id AS run, r.author AS run_by, r.created_at AS run_at, r.run_status, r.metrics,
       count(*) FILTER (WHERE p.state = 'verified') OVER () AS n_verified,
       count(*) FILTER (WHERE p.state = 'rerun_undecided') OVER () AS n_rerun_undecided,
       count(*) FILTER (WHERE p.state = 'reported_only') OVER () AS n_reported_only,
       count(*) FILTER (WHERE p.state = 'rerun_mismatch') OVER () AS n_rerun_mismatch,
       count(*) FILTER (WHERE p.state = 'rerun_environment') OVER () AS n_rerun_environment,
       count(*) FILTER (WHERE p.state = 'rerun_base') OVER () AS n_rerun_base,
       count(*) OVER () AS total
FROM pieces p JOIN latest l USING (piece)
LEFT JOIN LATERAL (
  SELECT e.id, e.author, e.created_at, e.run_status, e.metrics FROM benchbook.experiments_valid e
  WHERE e.project_id = %(project)s AND e.config ->> 'piece' = p.piece AND e.code_ref = l.commit
    AND e.metrics -> 'worktree_dirty' IS DISTINCT FROM 'true'::jsonb
  ORDER BY e.metrics ->> 'via' IS NULL DESC, e.created_at DESC, e.id DESC LIMIT 1
) r ON true
ORDER BY array_position(ARRAY['rerun_mismatch', 'rerun_base', 'rerun_environment', 'rerun_undecided', 'reported_only',
                              'verified'],
                        p.state),
         l.created_at DESC, p.piece
LIMIT %(n)s
"""
PIECES = PIECE_STATES + _PIECES
CHOSEN_PIECES = CHOSEN_STATES + _PIECES
# The commit each undecided piece is counted at (rerun_undecided, reported_only): status counts those HEAD has apart.
UNDECIDED_COMMITS = PIECE_STATES + """
SELECT p.piece, l.commit, s.status, s.n_support, s.n_refute FROM pieces p JOIN latest l USING (piece)
JOIN benchbook.v_claim_status s ON s.project_id = %(project)s AND s.id = l.id
WHERE p.state = 'rerun_undecided'
"""
STATE_LABELS = {"verified": "verified", "rerun_undecided": "re-run not decided", "reported_only": "reported only",
                "rerun_mismatch": "rerun failed", "rerun_environment": "environment suspected",
                "rerun_base": "fails at its base too"}


def status_params(conn: Any, project: str) -> dict[str, Any]:
    """The parameters of PIECE_STATES: the project, and the failure signatures the code brief lists as one failure on
    GROUP_PIECES pieces or more, environment suspected (group_key, environment_suspected). A re-run that failed with
    one of them is counted apart from a mismatch (usage check 2026-12-19 §1.8: 26 mismatches, many of them an
    outage's, showed as red)."""
    from ..packs.code.brief import environment_suspected, group_key, suspected_signatures

    suspected = suspected_signatures((str(r["piece"]), r["signature"])
                                     for r in conn.execute(DISCARDED_SIGNATURES, (project,)))
    # a retry that failed with another count of the same typed error leaves no discarded claim: its group is enough
    keys = {k for s in suspected if environment_suspected(k := group_key(s))}
    suspected.update(r["signature"] for r in conn.execute(REFUTING_SIGNATURES, (project,))
                     if group_key(r["signature"]) in keys)
    return {"project": project, "suspected": sorted(suspected)}


def counts(lg: Ledger) -> dict[str, int]:
    with lg._conn() as conn:
        result: dict[str, int] | None = conn.execute(COUNTS, status_params(conn, lg.project_id)).fetchone()
    assert result is not None
    return result


def run_verdict(run_status: str | None, metrics: Any) -> str | None:
    """A finished check run as the all_pass rule reads it (attempt_summary): pass, fail, or error when it could not
    judge the commit (an environment failure, a timeout, an interrupted run). None for no run."""
    return run_fields(run_status, metrics)["verdict"]


def run_fields(run_status: str | None, metrics: Any) -> dict[str, str | None]:
    """A check run's verdict, its checks passed (`1/2`), what kind of run decides nothing (the implementer's own
    run, a pass of some of the declared checks) and, unless it passed, its failure signature."""
    from uuid import UUID

    from ..core.ledger import attempt_summary

    if run_status is None:
        return {"verdict": None, "checks": None, "note": None, "signature": None}
    m = metrics if isinstance(metrics, dict) else {}
    a = attempt_summary(UUID(int=0), "", m)
    verdict = "error" if run_status != "ok" else "pass" if a["passed"] else "fail"
    passed, total = m.get("checks_passed"), m.get("checks_total")
    sig = m.get("failure_signature")
    note = ("implementer's own run" if a["via"] is not None
            else "some of the declared checks" if verdict == "pass" and not a["complete"] else None)
    return {"verdict": verdict,
            "checks": f"{passed}/{total}" if isinstance(passed, int) and isinstance(total, int) else None,
            "note": note, "signature": sig if verdict != "pass" and isinstance(sig, str) and sig else None}


def run_line(run_status: str | None, metrics: Any) -> str:
    """One check run in a line: its verdict, how many checks passed, which kind of run, and the failure signature."""
    f = run_fields(run_status, metrics)
    return (f"{f['verdict'] or 'no run'}" + (f" {f['checks']} checks" if f["checks"] else "")
            + (f" ({f['note']})" if f["note"] else "") + (f": {f['signature']}" if f["signature"] else ""))


def pieces(lg: Ledger, limit: int = 200, commits: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """The pieces benchbook status counts, each with its state, latest report and latest check run of that report's
    commit (verdict and failure signature); every row carries the counts of all pieces by state (n_<state>) and
    their total. commits: only these pieces, each at this commit instead of its latest report's."""
    chosen = {} if commits is None else {"names": list(commits), "commits": list(commits.values())}
    with lg._conn() as conn:
        rows: list[dict[str, Any]] = conn.execute(PIECES if commits is None else CHOSEN_PIECES, {
            **status_params(conn, lg.project_id), **chosen, "n": limit}).fetchall()
    for r in rows:
        r.update(label=STATE_LABELS[r["state"]], **run_fields(r["run_status"], r["metrics"]))
    return rows


def merged_undecided(lg: Ledger, repo: Path, conn: Any = None, params: dict[str, Any] | None = None) -> dict[str, int]:
    """Of the pieces whose re-run decided nothing, how many are merged passes nobody decides, by the code brief's own
    rule (MergedPasses: a pass that decided nothing, merged off HEAD's first-parent line or cherry-picked). A piece
    never re-run is not counted: that may be a stuck spool, not a merge. Zero outside a checkout. conn and params: the
    transaction and status_params the other counts were read with, so the two cannot disagree."""
    from ..packs.code.brief import RERUN_ATTEMPTS, MergedPasses, Patches

    rule = MergedPasses(repo, Patches(repo))
    if not rule.known:
        return {"rerun_undecided": 0}
    if conn is None:
        with lg._conn() as own:
            return merged_undecided(lg, repo, own)
    rows = conn.execute(UNDECIDED_COMMITS, params or status_params(conn, lg.project_id)).fetchall()
    attempts: dict[tuple[str, str], list[dict[str, Any]]] = {}
    if rows:
        for a in conn.execute(RERUN_ATTEMPTS, (lg.project_id, [r["piece"] for r in rows],
                                               [r["commit"] for r in rows])):
            attempts.setdefault((a["piece"], a["commit"]), []).append(a["metrics"] or {})
    return {"rerun_undecided": sum(rule(r, attempts.get((r["piece"], r["commit"]), [])) for r in rows)}


def status(lg: Ledger, root: Path) -> dict[str, Any]:
    from ..cli.doctor import hook_health
    from ..core.results import snapshot

    # One REPEATABLE READ transaction for every count: a re-run recorded between two reads made `0 re-run not decided
    # (1 merged into HEAD)` (review of PR #75).
    with snapshot(lg) as conn:
        params = status_params(conn, lg.project_id)
        current = conn.execute(COUNTS, params).fetchone()
        merged = merged_undecided(lg, root, conn, params)
    h = hook_health(root)
    return {"project": lg.project_id, "goal": lg.project.goal, "pack": "code", "pieces": {
        "verified": current["verified"], "rerun_undecided": current["rerun_undecided"],
        "reported_only": current["reported_only"], "rerun_mismatch": current["rerun_mismatch"],
        "rerun_environment": current["rerun_environment"], "rerun_base": current["rerun_base"],
        **{f"{k}_merged": v for k, v in merged.items()}},
        "open_findings": current["open_findings"],
        "spool": {"pending": h.pending, "dead": h.dead, "stuck": h.stuck}, "hook_failures_24h": h.failures}


def render(s: dict[str, Any]) -> str:
    p, spool = s["pieces"], s["spool"]
    return "\n".join([
        f"{s['project']}: {s['goal']}",
        f"pieces    {p['verified']} verified, {p['rerun_undecided']} re-run not decided"
        f"{_merged(p, 'rerun_undecided')}, {p['reported_only']} reported only"
        + "".join(f", {x}" for x in causes(p)),
        f"findings  {s['open_findings']} open out-of-scope",
        f"spool     {spool['pending']} pending, {spool['dead']} dead, {spool['stuck']} overdue",
        f"hooks     {s['hook_failures_24h']} failure line(s) in the last 24h",
    ])


def causes(counts: dict[str, Any], hint: bool = True) -> list[str]:
    """The failed re-runs by cause, as status, the statusline and the viewer name them; a count of 0 is left out."""
    return [f"{n} {label}" for key, label in (
        ("rerun_mismatch", "rerun failed"), ("rerun_base", "fail at their base too"),
        ("rerun_environment", "environment suspected" + (" (benchbook check reverify)" if hint else "")))
        if (n := counts.get(key))]


def _merged(p: dict[str, Any], state: str) -> str:
    return f" ({n} merged into HEAD)" if (n := p.get(f"{state}_merged")) else ""


def recording_warning(root: Path) -> str:
    from ..cli.doctor import hook_health

    h = hook_health(root)
    reasons = []
    if h.dead:
        reasons.append(f"{h.dead} report(s) in dead/")
    if h.failures:
        reasons.append(f"{h.failures} hook failure line(s) in the last 24h")
    if h.stuck:
        reasons.append(f"{h.stuck} overdue report(s)")
    if reasons:
        return f"{RECORDING_STOPPED}{', '.join(reasons)}. Fix: benchbook hook replay"
    return ""


def _cache_path(spool: Path, project: str) -> Path:
    key = hashlib.sha256(project.encode("utf-8")).hexdigest()
    return spool / "statusline" / (key + ".txt")


def read_cache(project: str | None = None) -> str:
    """Read the cache for the current project and spool without opening a ledger."""
    from ..config import load
    from ..errors import BenchbookError
    from ..hooks.spooler import _spool_dir

    try:
        project = project or load().project
        if isinstance(project, str) and project:
            with _cache_path(_spool_dir(), project).open(encoding="utf-8") as cache:
                return cache.readline(200).strip()
    except (OSError, ValueError, BenchbookError):
        pass
    return ""


def refresh_cache(spool: Path, project: str) -> None:
    """Best-effort after processing. A cache failure never makes a recorded entry retry."""
    from .. import config
    from ..core.ledger import Ledger

    try:
        lg = Ledger.open(project=project, agent=config.default_agent("hook"), role="harness")
        if lg.pack.name != "code":
            return
        current = counts(lg)
        verified = current["verified"]
        total = verified + current["rerun_undecided"] + current["reported_only"] + current["rerun_mismatch"] \
            + current["rerun_environment"] + current["rerun_base"]
        line = (f"benchbook: verified {verified}/{total}, "
                + "".join(f"{x}, " for x in causes(current, hint=False))
                + f"open findings {current['open_findings']}\n")
        path = _cache_path(spool, project)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, encoding="utf-8", mode="w") as f:
                temp = Path(f.name)
                f.write(line)
            os.replace(temp, path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001 - cache only; keep the outcome already recorded
        return
