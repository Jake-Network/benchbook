"""`benchbook check verify`: re-run a piece's declared checks on the commit its implementer reported, in a clean
worktree, and record the report and the re-run as a pair (spec §8, measurement stage: the false completion rate).

1. Resolve the commit.
2. Integrity, against the merge-base of the base ref and the commit: the changed files that match the guard globs,
   and whether the [checks] tables differ between the merge-base and the commit.
3. Run the declared checks of the merge-base (never the commit's own) in a detached worktree of the commit, each
   through the core runner with its timeout. The worktree is removed whatever happens, interruption included.
4. Record: the completion claim in the implementer's name (--reported-by; under a token, which is one agent, in the
   verifier's name with payload.reported_by), the attempt in the verifier's, and a supports or refutes link from
   the attempt to the claim.
5. Decide, only with lead authority (the verifier has the orchestrator or human role): verified (oracle rerun) when
   the pack's [verify] rule accepts the re-run, inconclusive when earlier attempts of the piece at the commit (the
   implementer's own above all) disagree with it, nothing when the commit weakened a test or changed [checks]: a
   person decides. The piece's earlier completions at other commits that nobody decided are superseded by it.
6. Report one row per check; the CLI exits 0 only when every check passed.

The diff and the check output are never stored: the commit, the guarded paths it changed and the failure signature
(signature.py) are. A failed attempt also leaves a discarded-approach claim, and verify names earlier attempts of the
piece that failed the same way (failures.py). Nothing here imports the database layer at module level; the ledger is
passed in."""
from __future__ import annotations

import hashlib
import re
import shlex
import signal
import socket
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4, uuid5

from ..core.runner import Interrupted, _trap_signals
from ..errors import BenchbookError, InvalidTransition
from . import failures, rerun
from .baseline import (
    BaseRuns,
    EarlyBaseline,
    base_attribution,
    classify_environment,
    count_tests,
    passed_elsewhere,
)
from .declarations import DEFAULT_BASE as DEFAULT_BASE  # callers import it from here
from .declarations import (
    DEFAULT_GUARD_PATHS,
    PIECE,
    Base,
    Pin,
    guard_base_ref,
    pin_changed,
    pin_command,
    pin_stale,
    pinned,
    read_base,
    stored_guard_base,
)
from .gitrepo import (
    changed_paths,
    commit_time,
    descends_from,
    empty_commit,
    merged_from,
    path_prefixes,
    paths_of,
    resolve_commit,
    toplevel,
    trailer_pieces,
)
from .guard import MAX_GUARD_FILES, Integrity, integrity
from .rerun import STATUSES, CheckResult, Prepared, _signals_held, check_env, failure_signature

if TYPE_CHECKING:
    from ..core.ledger import Ledger

MAX_REPORT_BYTES = 10_000_000
# metrics.environment_reason: why a run was an environment failure (a [verify] step and its exit, with the command as
# the config declares it; or the checks that failed the same way at the merge-base), never the output
MAX_REASON = 1000
# A commit committed more than this before the reporting agent's run started is not its work (not_new). The two times
# come from one machine's clock, but a clock that steps (WSL2 stepped about a minute every 5 s) or git's whole
# seconds must not mark a subagent's own commit; the hooks allow the same skew between clocks (citations.CLOCK_SKEW).
COMMIT_SLACK = timedelta(minutes=2)


@dataclass
class Report:
    """What is kept of --report-file: a hash, a size and the declared check names it mentions. Not its text, which
    can hold anything from a long transcript to a pasted secret."""
    sha256: str
    bytes: int
    mentions: list[str] = field(default_factory=list)




@dataclass
class Verification:
    piece: str
    commit: str
    base: Base
    integrity: Integrity
    results: list[CheckResult]
    duration_ms: int = 0
    interrupted: str | None = None  # the signal's name when the run stopped before the last check
    approach: str | None = None  # config.approach: what the implementer says it tried (failures.py)
    # Every check declared at the merge-base, whether this run ran it or not (--checks runs some). Stored as
    # metrics.checks_declared: a run that left one out is partial, and the all_pass rule never counts it as evidence.
    declared: list[str] = field(default_factory=list)
    # Why the run says nothing about the commit (T02, T03): the worktree could not be prepared, or every failing
    # check fails the same way at the merge-base. Such a run is an error: no link, no discarded approach.
    environment: str | None = None
    prepared: Prepared | None = None
    baseline_signature: str | None = None  # how the failing checks failed at the merge-base (T03)
    # How each failing JUnit check of a failed re-run ran at the base (baseline.base_attribution, W2): shown only
    base_attribution: dict[str, Any] | None = None
    paths: list[str] = field(default_factory=list)  # directory prefixes the commit changed since the merge-base (T06)
    # the files themselves, at most MAX_FILES (none when more): what the brief's "changed since" compares (T10)
    files: list[str] = field(default_factory=list)
    # The failure signature of an attempt already in the ledger (a retried request finishing from the stored run):
    # its results keep only the statuses, so the signature is the recorded one.
    recorded_signature: str | None = None
    # verify(retry=True): RETRYING on a failed first run, RETRY_* on its retry (metrics.retry), which also names the
    # first run (metrics.retry_of) and how it failed (metrics.first_signature)
    retry: str | None = None
    retry_of: UUID | None = None
    first_signature: str | None = None
    # The checks ran from a pin taken from config.toml, and the working tree's config.toml has changed since
    # (metrics.checks_pin_stale): the run used the old declarations, so its failure is no discarded approach.
    pin_stale: bool = False
    # Why the reported commit is no work of the report (metrics.commit_not_new): it is an empty commit, or it was
    # committed before the reporting agent's run started. A green re-run of it says nothing about the reported work, so
    # it never verifies that report's completion: a person decides. not_new_for: the reporter whose run the commit
    # predates (metrics.commit_not_new_for), since another agent's report of the same commit can be its own work; None
    # for an empty commit, which is no one's work.
    not_new: str | None = None
    not_new_for: str | None = None
    # When the reporting agent's run started (metrics.report_started_at), and the reporter whose report the start
    # shows the commit is new work of (metrics.commit_new_for): with not_new_for, the decision of this report, which
    # the all_pass rule reads for the claim (Ledger._not_new).
    started_at: datetime | None = None
    new_for: str | None = None

    def signature(self) -> str | None:
        return self.recorded_signature if self.recorded_signature is not None else failure_signature(self.results)

    @property
    def passed(self) -> int:
        return sum(r.status == "ok" for r in self.results)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def all_passed(self) -> bool:
        return self.interrupted is None and self.passed == self.total

    @property
    def missing(self) -> list[str]:
        """Declared checks this run did not run (--checks)."""
        ran = {r.name for r in self.results}
        return [n for n in self.declared if n not in ran]

    @property
    def complete(self) -> bool:
        """Every declared check ran: only such a run can verify a completion (ledger.attempt_summary)."""
        return bool(self.declared) and not self.missing

    @property
    def run_status(self) -> str:
        """Whether the checks ran to the end. A failing check is a result, not a failed run."""
        return "ok" if self.interrupted is None and self.environment is None else "error"

    def definitions(self) -> dict[str, str]:
        """The definition each check of this run has (CheckSpec.definition): the same name can stand for another
        command after a config change or a pin."""
        return {r.name: self.base.checks[r.name].definition for r in self.results if r.name in self.base.checks}

    def config(self) -> dict[str, Any]:
        c: dict[str, Any] = {"piece": self.piece, "checks": [r.name for r in self.results]}
        if self.approach:
            c["approach"] = self.approach  # in the pack's dedup_ignore: naming an approach does not make a run new
        return c

    def metrics(self) -> dict[str, Any]:
        pin: dict[str, Any] = {}
        if self.base.source == "pin":  # a merge-base run keeps the keys it always had
            from ..core.ids import short

            pin = {"checks_source": "pin", "checks_sha256": self.base.checks_sha256 or "",
                   "checks_pin": short("claim", self.base.pin_id) if self.base.pin_id else "",
                   # the pin that ran, so a replay of this attempt names it rather than the pin in effect then
                   "checks_pin_id": str(self.base.pin_id) if self.base.pin_id else "",
                   "checks_pin_piece": self.base.pin_piece or "",
                   **({"checks_pin_stale": True} if self.pin_stale else {}),
                   # whether the commit itself changed config.toml [checks], which checks_changed alone does not
                   # tell apart from a moved pin on a pinned run
                   **({"checks_config_changed": True} if self.integrity.config_changed else {})}
        return {
            **pin,
            "checks_passed": self.passed,
            "checks_total": self.total,
            "checks": {r.name: r.status for r in self.results},
            "checks_declared": list(self.declared),
            **({"check_definitions": defs} if (defs := self.definitions()) else {}),
            "failure_signature": self.signature(),
            "guard_touched": self.integrity.guard_touched,
            "guard_files": self.integrity.guard_files[:MAX_GUARD_FILES],
            "checks_changed": self.integrity.checks_changed,
            "guard_weakened": self.integrity.guard_weakened,
            "guard_base_source": self.base.base_source,
            "guard_base_sha": self.base.sha,
            **({"guard_weakened_files": self.integrity.guard_weakened_files[:MAX_GUARD_FILES]}
               if self.integrity.guard_weakened_files else {}),
            **({"guard_weakened_reasons": dict(list(self.integrity.guard_reasons.items())[:MAX_GUARD_FILES])}
               if self.integrity.guard_reasons else {}),
            **({"guard_added_files": (self.integrity.guard_added + self.integrity.guard_appended)[:MAX_GUARD_FILES]}
               if self.integrity.guard_added or self.integrity.guard_appended else {}),
            **({"tests_before": self.integrity.tests_before, "tests_after": self.integrity.tests_after}
               if self.integrity.tests_before is not None and self.integrity.tests_after is not None else {}),
            **({"fewer_tests_checks": list(self.integrity.fewer_tests_in)} if self.integrity.fewer_tests_in else {}),
            **({"prepared": prep} if self.prepared is not None and (prep := self.prepared.metrics()) else {}),
            **({"environment": True, "environment_reason": shorten(self.environment, MAX_REASON)}
               if self.environment is not None else {}),
            **({"baseline_signature": self.baseline_signature} if self.baseline_signature else {}),
            **({"base_attribution": self.base_attribution} if self.base_attribution else {}),
            **({"retry": self.retry} if self.retry else {}),
            **({"retry_of": str(self.retry_of)} if self.retry_of else {}),
            **({"first_signature": self.first_signature} if self.first_signature else {}),
            **({"commit_not_new": self.not_new} if self.not_new else {}),
            **({"commit_not_new_for": self.not_new_for} if self.not_new and self.not_new_for else {}),
            **({"commit_new_for": self.new_for} if self.new_for else {}),
            **({"report_started_at": self.started_at.isoformat()} if self.started_at else {}),
        }

    def notes(self) -> str:
        n = (f"check verify: base {self.base.ref} {self.base.sha[:12]}, merge-base {self.base.merge_base[:12]}; "
             + (f"checks from {self.base.config_path} at the merge-base" if self.base.source != "pin"
                else f"checks from {self.base.config_path} (no config at the merge-base)"))
        if not self.base.guard_declared:
            n += f"; no [guard] paths there, default guard {', '.join(DEFAULT_GUARD_PATHS)}"
        if len(self.integrity.guard_files) > MAX_GUARD_FILES:
            n += f"; {len(self.integrity.guard_files)} guarded files changed, first {MAX_GUARD_FILES} kept"
        if self.declared and self.missing:
            n += (f"; partial: {self.total} of {len(self.declared)} declared checks run (not run: "
                  f"{', '.join(self.missing)}), so this run cannot verify the completion")
        if self.interrupted:
            done = sum(r.status != "not_run" for r in self.results)
            n += f"; interrupted ({self.interrupted}) after {done} of {self.total} checks"
        if self.environment:
            n += f"; environment: {self.environment}; not counted against the piece"
        if self.retry:
            n += f"; {self.retry}"
        if self.not_new:
            n += f"; not new work: {self.not_new}"
        return n


@dataclass
class Outcome:
    """Step 5: what verify decided about the completion, and why, in one line."""
    decision: str | None  # verified | inconclusive | None (nothing decided)
    reason: str
    evidence: list[UUID] = field(default_factory=list)  # the attempt ids the decision cites (or would cite)
    decision_ids: list[UUID] = field(default_factory=list)  # supported then verified, or inconclusive
    person: bool = False  # a person has to decide: guarded files or [checks] changed, or the rule refused
    guard_files: list[str] = field(default_factory=list)
    checks_changed: bool = False
    superseded: list[UUID] = field(default_factory=list)  # earlier completions of the piece this claim replaced


@dataclass
class Recorded:
    experiment_id: UUID
    verifier: str
    claim_id: UUID | None = None
    claim_existed: bool = False  # the same piece and commit had been reported before; evidence went to that claim
    reported_by: str | None = None
    relation: str | None = None  # supports | refutes; None when the run was interrupted
    duplicate_of: UUID | None = None  # an earlier verification of the same piece, checks and commit
    notice: str | None = None
    outcome: Outcome | None = None
    seen_before: list[failures.Prior] = field(default_factory=list)  # earlier attempts that failed the same way
    discarded_id: UUID | None = None  # the discarded-approach claim this failed attempt is evidence for
    discarded_new: bool = False
    discarded_error: str | None = None  # why that claim could not be written (the attempt is recorded)
# A completion's payload.files: more changed files than this and the brief compares its directory prefixes instead.
MAX_FILES = 200
# The commits other pieces were reported done at: completions whose tags and payload name the same piece and commit.
_OTHER_PIECES = ("SELECT DISTINCT payload ->> 'commit' AS commit FROM benchbook.claims WHERE project_id = %s"
                 " AND kind = 'completion' AND payload ->> 'piece' IS DISTINCT FROM %s"
                 " AND tags @> ARRAY['piece:' || (payload ->> 'piece'), 'commit:' || (payload ->> 'commit')]")
# Which pieces the ledger ties each commit to: completions reported at it and check runs recorded at it.
_PIECES_AT = ("SELECT payload ->> 'commit' AS commit, payload ->> 'piece' AS piece FROM benchbook.claims"
              " WHERE project_id = %(p)s AND kind = 'completion' AND payload ->> 'commit' = ANY(%(c)s)"
              " AND tags @> ARRAY['piece:' || (payload ->> 'piece'), 'commit:' || (payload ->> 'commit')]"
              " UNION SELECT code_ref, config ->> 'piece' FROM benchbook.experiments"
              " WHERE project_id = %(p)s AND code_ref = ANY(%(c)s) AND config ->> 'piece' IS NOT NULL")


def own_files(lg: Ledger, repo: Path, piece: str, merge_base: str, sha: str) -> list[str]:
    """The files of this piece's own commits since the merge-base (payload.files; the brief's "changed since"
    compares them with HEAD). A commit that another piece's reported commit reaches (merged in from an integration
    branch) is left out only when something says it is that other piece's (it is that piece's reported commit, its
    trailer names that piece, or the ledger has that piece's check runs at it) and nothing says it is this one's. A
    commit nothing attributes stays: a file listed in excess only adds a "changed since" mark, a file left out hides
    one (DECISIONS.md). [] when no own commit changed a file (the caller falls back to the merge-base diff)."""
    others = [r["commit"] for r in lg.sql_internal(_OTHER_PIECES, (lg.project_id, piece))]
    merged = merged_from(repo, merge_base, sha, others)
    if not merged:
        return paths_of(repo, merge_base, sha, set())
    owners: dict[str, set[str]] = {c: set() for c in merged}
    for c, names in trailer_pieces(repo, merged).items():
        owners.setdefault(c, set()).update(names)
    for row in lg.sql_internal(_PIECES_AT, {"p": lg.project_id, "c": merged}):
        owners.setdefault(row["commit"], set()).add(row["piece"])
    theirs = {c for c, names in owners.items() if names and piece not in names}
    return paths_of(repo, merge_base, sha, theirs)


def start_kind(repo: Path, sha: str, started_at: datetime | None) -> str | None:
    """"older" when SHA was committed more than COMMIT_SLACK before the reporting agent's run started, "newer" when
    not, None without a start or a commit time. The spool processor keys its reusable verdicts by it
    (verify_requests.process), since it decides a report's line."""
    if started_at is None or (at := commit_time(repo, sha)) is None:
        return None
    return "older" if at < started_at - COMMIT_SLACK else "newer"


def _not_new(repo: Path, sha: str, started_at: datetime | None,
             reporter: str | None) -> tuple[str | None, str | None, str | None]:
    """This report's decision: (why SHA is no work of it, the reporter that holds for, the reporter whose run the
    start shows SHA is new work of). An empty commit is no one's work (no reporter); a commit committed before the
    reporting agent's run started (its HEAD when it began, or any older commit) is not that agent's. A subagent that
    finds nothing to change and reports its checkout's HEAD gets a green re-run of code it did not write (SWE-bench,
    second batch: django-13513). Not a diff against the base: the base ref is read when the re-run runs, and a piece
    merged into it by then, or committed onto it, has an empty diff too. verify refuses a start without a reporter."""
    if empty_commit(repo, sha):
        return f"{sha[:12]} changes nothing from its parent", None, None
    kind = start_kind(repo, sha, started_at)
    if kind == "older" and started_at is not None and (at := commit_time(repo, sha)) is not None:
        return (f"{sha[:12]} was committed at {at:%Y-%m-%d %H:%M:%S} UTC, before the reporting agent's run started "
                f"({started_at.astimezone(at.tzinfo):%Y-%m-%d %H:%M:%S} UTC)"), reporter, None
    return None, None, reporter if kind == "newer" else None


def _set_not_new(v: Verification, decided: tuple[str | None, str | None, str | None],
                 started_at: datetime | None) -> None:
    """Give a run taken from the ledger this report's decision, unless the stored attempt made one."""
    if v.not_new is None and v.new_for is None:
        v.not_new, v.not_new_for, v.new_for = decided
        v.started_at = started_at


# metrics.retry (verify(retry=True)): RETRYING on the failed first run, recorded before its retry runs; one of the
# others on the retry, which carries metrics.retry_of (the first run) and metrics.first_signature
RETRYING = "failed; retried"
RETRY_PASSED = "passed on a retry after a failed run"
RETRY_FAILED = "failed again on a retry"
RETRY_FAILED_OTHER = "failed again on a retry, differently"
RETRY_UNAVAILABLE = "retry could not run"


def implementers_of(lg: Ledger, piece: str, commit: str, reported_by: str | None) -> set[str]:
    """Who reported PIECE done at COMMIT: reported_by and the reporters of its completion claims so far."""
    from ..core.ledger import reporter_of

    out = {reported_by} if reported_by else set()
    for row in lg.sql_internal(_OWN_CLAIMS, (lg.project_id, [f"piece:{piece}", f"commit:{commit}"], piece, commit)):
        out.add(reporter_of(row["author"], row["author_role"], (row["payload"] or {}).get("reported_by")))
    return out


# ---------------------------------------------------------------------------------------------------- the command

def default_verifier() -> str:
    """The agent `check verify` runs as without --agent, BENCHBOOK_AGENT or a token (registered with the harness
    role: it records, a lead decides)."""
    return f"verifier@{socket.gethostname() or 'localhost'}"[:100]


def default_rerunner() -> str:
    """The agent the hook's automatic re-run (verify_requests) runs as without a token, registered with the
    orchestrator role so it decides. A separate name from default_verifier: whichever command registered a name
    first fixes its role in the project (Ledger._ensure_agent), so one shared name decided or not by run order."""
    return f"rerun@{socket.gethostname() or 'localhost'}"[:100]


def read_report(path: Path, declared: Sequence[str]) -> Report:
    try:
        size = path.stat().st_size
        if size > MAX_REPORT_BYTES:
            raise BenchbookError(f"--report-file: {size} bytes, limit {MAX_REPORT_BYTES}")
        data = path.read_bytes()
    except OSError as e:
        raise BenchbookError(f"--report-file: {e}") from e
    text = data.decode("utf-8", errors="replace")
    mentions = [n for n in declared if re.search(rf"(?<![\w.-]){re.escape(n)}(?![\w.-])", text)]
    return Report(hashlib.sha256(data).hexdigest(), len(data), mentions)


def verify(lg: Ledger, piece: str, commit: str, *, repo: Path, base: str | None = None,
           only: Sequence[str] | None = None, reported_by: str | None = None,
           report_file: Path | None = None, trace_ref: dict[str, Any] | None = None,
           decide: bool = True, claim: str | None = None,
           receipt_id: UUID | None = None, retry: bool = False,
           started_at: datetime | None = None, approach: str | None = None) -> tuple[Verification, Recorded]:
    """Steps 1 to 4 (the CLI prints step 5). `lg` acts as the verifier. Raises the interruption, after cleaning up
    and recording, when the run was interrupted. trace_ref is stored on the attempt as given (a CI run's URL, say);
    decide=False records without deciding, even with lead authority. claim: the completion claim the run is evidence
    for (what `pr pieces --claims` found); it must be about this piece at this commit, and its reporter is the
    implementer (reported_by, when also given, must name the same agent). Without either, a run with which a
    lead decides about a planned piece is evidence for the piece's report of the commit, or for a new one (UNREPORTED).

    retry: when every declared check ran and one failed (no environment failure, no weakened test), record that run
    without a discarded approach and run them all once more in a fresh worktree (_retry). The hook's automatic re-run
    retries (verify_requests.process); in the third boundary pilot two of its four re-runs failed once on socket
    timing tests outside the pieces, which became refutations and discarded approaches.

    started_at: when the reporting agent's run started (the hook reads it from the subagent's transcript). A commit
    committed before it, or an empty commit, is no work of the report (not_new). approach: what the implementer says
    it tried (config.approach; the report footer's `approach:` line for the hook's re-run)."""
    if not PIECE.fullmatch(piece):
        raise BenchbookError("piece: 1-100 characters without spaces")
    if "completion" not in lg.pack.claim_kinds:
        raise BenchbookError(f"check verify records completions: the project needs the code pack "
                             f"(benchbook init --pack code); {lg.project_id} uses {lg.pack.name}")
    if reported_by is not None and reported_by == lg.agent:
        raise BenchbookError(f"the verifier ({lg.agent}) cannot verify its own report: run as another agent "
                             "(--agent NAME, BENCHBOOK_AGENT) or leave both unset for verifier@<host>")
    if reported_by is not None and not 1 <= len(reported_by) <= 100:
        raise BenchbookError("--reported-by: 1-100 characters")
    if started_at is not None and reported_by is None and claim is None:
        # a start is one reporter's: without one, its mark would hold every report of the commit
        raise BenchbookError("--started-at: the start of whose run? Give --reported-by or --claim with it")
    if report_file is not None and not report_file.is_file():
        raise BenchbookError(f"--report-file: no such file: {report_file}")
    repo = toplevel(repo)
    sha = resolve_commit(repo, commit)
    given = None
    from ..code.plan import begin, report_for
    from ..core.ledger import DECIDERS

    # Anyone else's run, CI's, a subagent's or the hook's (receipt_id), is no word of the lead's.
    word = decide and not only and receipt_id is None and lg.role in DECIDERS
    if word and claim is None and reported_by is None:
        claim, reported_by = report_for(lg, piece, sha)  # the plan reads a piece's reports, not runs beside them
    if claim is not None:
        given = given_claim(lg, claim, piece, sha, reported_by)
        reported_by = given[1]
        if reported_by == lg.agent:
            raise BenchbookError(f"the verifier ({lg.agent}) cannot verify its own report: --claim "
                                 f"{claim} was reported by {reported_by}")
    if begun := begin(lg, piece, sha, word):  # now: what the card asks may change while the checks run
        trace_ref = {**(trace_ref or {}), **begun}
    impl = implementers_of(lg, piece, sha, reported_by)
    ran: list[Pin] = []  # the pin read_base took, judged below: a second lookup could find a pin made since

    def pin_in_use() -> Pin | None:
        ran[:] = [p] if (p := pinned(lg, piece, impl)) is not None else []
        return p

    # A request resumed from an attempt it already stored keeps that attempt's base (stored_guard_base).
    prior = None
    if receipt_id is not None:
        prior = _stored_attempt(lg, receipt_id, piece, sha)
        if prior is None and retry:
            prior = _stored_attempt(lg, uuid5(receipt_id, "first run"), piece, sha)
    gb = (prior is not None and stored_guard_base(prior["metrics"])) or guard_base_ref(repo, base, lg, piece, impl, sha)
    b = read_base(repo, gb.ref, sha, pin_in_use, gb.source, gb.label)
    names = list(b.checks) if not only else list(dict.fromkeys(only))
    if unknown := [n for n in names if n not in b.checks]:
        raise BenchbookError(f"--checks: {', '.join(unknown)} not declared at the merge-base "
                             f"(declared: {', '.join(b.checks)})")
    report = None if report_file is None else read_report(report_file, list(b.checks))
    moved = stale = False
    if b.source == "pin" and ran:
        stale = pin_stale(ran[0], repo)
        moved = stale or pin_changed(lg, ran[0], piece, repo, impl)
    changed = changed_paths(repo, b.merge_base, sha)
    scope = path_prefixes(changed)
    own = own_files(lg, repo, piece, b.merge_base, sha) or changed
    files = own if len(own) <= MAX_FILES else []
    decided = _not_new(repo, sha, started_at, reported_by)
    found = None if given is None else given[0]
    first_id = uuid5(receipt_id, "first run") if receipt_id is not None else None
    record_id = receipt_id
    stored = _stored_attempt(lg, receipt_id, piece, sha) if receipt_id is not None else None
    metrics = stored["metrics"] if stored is not None else None
    if isinstance(metrics, dict) and metrics.get("retry") == RETRY_UNAVAILABLE:
        # A terminal prepare failure leaves the original run as the check evidence.
        assert first_id is not None
        record_id = first_id
        stored = _stored_attempt(lg, first_id, piece, sha)
        if stored is None:
            raise BenchbookError(f"verification receipt {receipt_id} is missing its first run")
    elif stored is None and retry and first_id is not None:
        if first := _stored_attempt(lg, first_id, piece, sha):
            if _linked_discard(lg, first_id):
                # An older processor may have finished an unavailable retry before terminal receipts existed.
                stored, record_id = first, first_id
            else:
                v = _from_stored(first, piece, sha, b, scope)
                v.files = files
                _set_not_new(v, decided, started_at)
                return _retry(lg, v, repo, check_env(), reported_by, report, trace_ref, found,
                              first_id, receipt_id, decide)
    if stored is not None:
        # A retry of a request whose attempt is already in the ledger (the result cache was not written, a later
        # step failed): finish the links and the decision from that attempt, never from a new run, which could
        # disagree with what is stored.
        v = _from_stored(stored, piece, sha, b, scope)
        v.files = files
        _set_not_new(v, decided, started_at)
        sig = v.signature()
        seen = [p for p in failures.earlier(lg, piece, sig) if p.id != record_id] if sig else []
        rec = _record(lg, v, reported_by, report, trace_ref, found, receipt_id=record_id,
                      discard=record_id != receipt_id or v.retry in (None, RETRY_FAILED))
        rec.seen_before = seen
        rec.outcome = (_decide(lg, v, rec, repo) if decide
                       else Outcome(None, "recorded without a decision (--no-decide)"))
        return v, rec
    integ = integrity(repo, b, sha, moved)
    t0 = time.monotonic()
    prepared = Prepared()
    env = check_env()
    early = None
    attribution = None
    stopped_at_base: BaseException | None = None  # W2's comparison interrupted: the run itself is finished
    base_runs = BaseRuns()  # T03, T04 and W2 share this verification's merge-base runs
    trapped: dict[int, Any] = {}
    if b.prep.parallel_baseline and integ.guard_files and sha != b.merge_base:
        if junit := [b.checks[n] for n in names if b.checks[n].junit]:
            # SIGTERM and SIGHUP raise Interrupted for as long as the early run lives, not only while a check runs
            # (run_checks restores the handlers it found): a signal while waiting for it reaches early.stop().
            trapped = _trap_signals()
            early = EarlyBaseline(repo, b, junit, env)
    try:
        results, interrupted = rerun.run_checks(repo, sha, [b.checks[n] for n in names], env, b.prep, prepared)
        environment, base_sig = prepared.error, None
        if interrupted is None and environment is None and sha != b.merge_base:  # the base can't tell a commit apart
            environment, base_sig, interrupted = classify_environment(repo, b, results, env,
                                                                      passed_elsewhere(lg, piece, sha, b, impl), own,
                                                                      base_runs)
        if interrupted is None and environment is None and integ.guard_files and sha != b.merge_base:
            interrupted = count_tests(repo, b, results, integ, env, early, base_runs)
        # W2: a complete failed run that is not retried says how its failing checks run at the base (a retried one
        # says it on a retry that fails the same way, _retry)
        if (interrupted is None and environment is None and sha != b.merge_base and set(b.checks) <= set(names)
                and not (retry and not integ.guard_weakened and not integ.checks_changed)):
            attribution, stopped_at_base = base_attribution(repo, b, results, env, base_runs)
    finally:
        if early is not None:
            with _signals_held():
                early.stop()  # unused (an interruption, an environment failure, other counts) or already finished
        for signum, handler in trapped.items():
            signal.signal(signum, handler)
    v = Verification(piece, sha, b, integ, results, int((time.monotonic() - t0) * 1000), _signal_name(interrupted),
                     declared=list(b.checks), environment=environment, prepared=prepared, baseline_signature=base_sig,
                     base_attribution=attribution,
                     paths=scope, files=files, pin_stale=stale, not_new=decided[0], not_new_for=decided[1],
                     new_for=decided[2], started_at=started_at if decided[1] or decided[2] else None,
                     approach=approach)
    sig = failure_signature(results) if interrupted is None else None
    seen = failures.earlier(lg, piece, sig) if sig else []  # before recording: this run is not its own match
    if (retry and interrupted is None and v.run_status == "ok" and v.complete and not v.all_passed
            and not integ.guard_weakened and not integ.checks_changed):
        return _retry(lg, v, repo, env, reported_by, report, trace_ref, found, first_id, receipt_id, decide, seen)
    if interrupted is not None:
        try:
            _record(lg, v, reported_by, report, trace_ref, found)
        except Exception as e:  # noqa: BLE001 - the interruption is what the caller must see
            interrupted.add_note(f"the interrupted attempt was not recorded: {e}")
        raise interrupted
    rec = _record(lg, v, reported_by, report, trace_ref, found, receipt_id=receipt_id)
    if stopped_at_base is not None:  # the run is recorded whole; a request that runs again decides from it
        _stopped_after_recording(stopped_at_base)
    rec.seen_before = seen
    rec.outcome = _decide(lg, v, rec, repo) if decide else Outcome(None, "recorded without a decision (--no-decide)")
    return v, rec


def _stopped_after_recording(e: BaseException) -> None:
    e.add_note("the checks had finished and their run is recorded; only the comparison with the base was interrupted")
    raise e


def _retry(lg: Ledger, v: Verification, repo: Path, env: dict[str, str], reported_by: str | None,
           report: Report | None, trace_ref: dict[str, Any] | None, found: UUID | None, first_id: UUID | None,
           receipt_id: UUID | None, decide: bool,
           seen: list[failures.Prior] | None = None) -> tuple[Verification, Recorded]:
    """verify(retry=True) after a complete run v failed. v is recorded first, under first_id (derived from the
    request's receipt, so a later try finds it and only retries) and without a discarded approach; then every
    declared check runs again in a fresh worktree and the retry is recorded under the receipt, naming v.

    - The retry passes: the runs disagree, and _decide makes the claim inconclusive. A lead who finds the failure
      is not the piece's invalidates v, and its own check verify then decides from the passing runs.
    - It fails the same way: the retry leaves the discarded approach v did not, and nothing is decided.
    - It fails differently: no discarded approach either, since neither failure repeated.
    - It could not run: record the failed preparation under the receipt, then finish v as the only check evidence.
    - It was interrupted: raise the interruption, so a later try of the request can resume."""
    v.retry = RETRYING
    first = _record(lg, v, reported_by, report, trace_ref, found, receipt_id=first_id, discard=False)
    prep = Prepared()
    t0 = time.monotonic()
    specs = [v.base.checks[n] for n in v.declared]
    again, interrupted = rerun.run_checks(repo, v.commit, specs, env, v.base.prep, prep)
    if interrupted is not None:
        raise interrupted
    integ = replace(v.integrity, tests_before=None, tests_after=None, fewer_tests_in=[])
    unavailable = prep.error is not None or not again or any(r.status == "not_run" for r in again)
    base_runs = BaseRuns()  # the retry's own: a fresh run at the base, as its checks are
    if not unavailable and integ.guard_files and v.commit != v.base.merge_base:
        if stopped := count_tests(repo, v.base, again, integ, env, base_runs=base_runs):
            raise stopped
    sig = v.signature()
    v2 = Verification(v.piece, v.commit, v.base, integ, again, int((time.monotonic() - t0) * 1000), None,
                      declared=list(v.declared), paths=v.paths, files=v.files, prepared=prep,
                      retry_of=first.experiment_id, first_signature=sig, not_new=v.not_new,
                      not_new_for=v.not_new_for, new_for=v.new_for, started_at=v.started_at, approach=v.approach)
    no_decision = Outcome(None, "recorded without a decision (--no-decide)")
    if unavailable:
        v2.environment = prep.error or "retry did not run every declared check"
        v2.retry = RETRY_UNAVAILABLE
        _record(lg, v2, reported_by, report, trace_ref, found, receipt_id=receipt_id, discard=False)
        _discard(lg, v, first)
        first.seen_before = seen or []
        first.outcome = _decide(lg, v, first, repo) if decide else no_decision
        return v, first
    v2.retry = (RETRY_PASSED if v2.all_passed else RETRY_FAILED if v2.signature() == sig else RETRY_FAILED_OTHER)
    stopped_at_base = None
    if v2.retry == RETRY_FAILED and v.commit != v.base.merge_base:
        v2.base_attribution, stopped_at_base = base_attribution(repo, v.base, again, env, base_runs)
        v2.duration_ms = int((time.monotonic() - t0) * 1000)  # as verify's: the base runs included
    rec = _record(lg, v2, reported_by, report, trace_ref, found, receipt_id=receipt_id,
                  discard=v2.retry == RETRY_FAILED)
    if stopped_at_base is not None:  # the retry is recorded whole; the request's next try decides from it
        _stopped_after_recording(stopped_at_base)
    rec.seen_before = seen or []
    rec.outcome = _decide(lg, v2, rec, repo) if decide else no_decision
    return v2, rec


_STORED = ("SELECT author, config, metrics, run_status, code_ref, duration_ms FROM benchbook.experiments"
           " WHERE id = %s AND project_id = %s")


def _stored_attempt(lg: Ledger, receipt_id: UUID, piece: str, commit: str) -> dict[str, Any] | None:
    """The attempt a request's receipt already recorded, None when there is none. One of another agent, piece or
    commit is refused, as record_experiment refuses it."""
    from ..errors import PermissionDenied

    rows = lg.sql_internal(_STORED, (receipt_id, lg.project_id))
    if not rows:
        return None
    row = rows[0]
    if row["author"] != lg.agent:
        raise PermissionDenied("the experiment receipt belongs to another agent")
    if (row["config"] or {}).get("piece") != piece or row["code_ref"] != commit:
        raise BenchbookError(f"the experiment receipt {receipt_id} records another piece or commit")
    return row


def _linked_discard(lg: Ledger, attempt: UUID) -> bool:
    return bool(lg.sql_internal(
        "SELECT 1 FROM benchbook.links l JOIN benchbook.claims c ON c.project_id = l.project_id AND c.id = l.dst_id"
        " WHERE l.project_id = %s AND l.src_id = %s AND l.src_type = 'experiment' AND l.dst_type = 'claim'"
        " AND l.relation = 'supports' AND 'discarded' = ANY(c.tags) LIMIT 1", (lg.project_id, attempt)))


def _from_stored(row: dict[str, Any], piece: str, commit: str, b: Base, scope: list[str]) -> Verification:
    """The Verification an attempt in the ledger records: statuses, declared checks, guard columns, signature, and
    the pin it ran (b is what verify reads now; a pin made since must not take over an older attempt)."""
    m = row["metrics"] if isinstance(row["metrics"], dict) else {}
    if m.get("checks_source") == "pin" and isinstance(raw_pin := m.get("checks_pin_id"), str) and raw_pin:
        from ..core.ids import short

        try:
            pin_id = UUID(raw_pin)
        except ValueError:
            pin_id = None
        if pin_id is not None:
            b = replace(b, source="pin", pin_id=pin_id, pin_piece=str(m.get("checks_pin_piece") or "") or None,
                        checks_sha256=str(m.get("checks_sha256") or "") or None,
                        config_path=f"pin {short('claim', pin_id)}")
    statuses = m.get("checks")
    results = [CheckResult(str(n), s if s in STATUSES else "fail")
               for n, s in (statuses.items() if isinstance(statuses, dict) else ())]
    integ = Integrity(list(m.get("guard_files") or []), m.get("checks_changed") is True,
                      guard_weakened_files=list(m.get("guard_weakened_files") or []),
                      guard_reasons={str(k): str(v) for k, v in reasons.items()}
                      if isinstance(reasons := m.get("guard_weakened_reasons"), dict) else {},
                      tests_before=m.get("tests_before"), tests_after=m.get("tests_after"),
                      fewer_tests_in=list(m.get("fewer_tests_checks") or []),
                      config_changed=m.get("checks_changed") is True
                      and (m.get("checks_source") != "pin" or m.get("checks_config_changed") is True))
    if m.get("guard_weakened") is True and not integ.guard_weakened:
        integ.fewer_tests_in = ["(recorded)"]  # an attempt that recorded only the flag still needs review
    environment = None
    if m.get("environment") is True or row["run_status"] != "ok":
        reason = m.get("environment_reason")
        environment = reason if isinstance(reason, str) and reason else "recorded as an environment failure"
    approach = (row["config"] or {}).get("approach")
    return Verification(piece, commit, b, integ, results, int(row["duration_ms"] or 0), None,
                        approach=str(approach) if approach else None,
                        declared=list(m.get("checks_declared") or []), environment=environment,
                        baseline_signature=m.get("baseline_signature"), paths=scope,
                        base_attribution=m.get("base_attribution") if isinstance(m.get("base_attribution"), dict)
                        else None,
                        recorded_signature=m.get("failure_signature"),
                        retry=m.get("retry") if isinstance(m.get("retry"), str) else None,
                        retry_of=_uuid(m.get("retry_of")),
                        first_signature=m.get("first_signature") if isinstance(m.get("first_signature"), str) else None,
                        pin_stale=m.get("checks_pin_stale") is True,
                        not_new=m.get("commit_not_new") if isinstance(m.get("commit_not_new"), str) else None,
                        not_new_for=m.get("commit_not_new_for") if isinstance(m.get("commit_not_new_for"), str)
                        else None,
                        new_for=m.get("commit_new_for") if isinstance(m.get("commit_new_for"), str) else None,
                        started_at=_time(m.get("report_started_at")))


def shorten(text: str, limit: int) -> str:
    """text, or its start and its end around " ... " in limit characters: the end of an environment reason holds the
    exit code."""
    if len(text) <= limit:
        return text
    head = limit * 5 // 8
    return f"{text[:head]} ... {text[-(limit - head - 5):]}"


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _signal_name(e: BaseException | None) -> str | None:
    if e is None:
        return None
    return signal.Signals(e.signum).name if isinstance(e, Interrupted) else "SIGINT"


def _record(lg: Ledger, v: Verification, reported_by: str | None, report: Report | None,
            trace_ref: dict[str, Any] | None = None, given: UUID | None = None, *,
            receipt_id: UUID | None = None, discard: bool = True) -> Recorded:
    """Step 4. The claim is the implementer's (proposed, never decided here); the attempt and the link are the
    verifier's, so the ledger shows two different agents. given: a claim already checked by given_claim."""
    from ..core.ledger import UNREPORTED

    claim: tuple[UUID, bool] | None = None
    if given is not None:
        claim = (given, True)
    elif reported_by is not None and (reported_by != UNREPORTED or v.run_status == "ok"):
        claim = _completion_claim(lg, v, reported_by, report)  # a commit nobody reported has one once it was judged
    r = lg.record_experiment(v.config(), v.metrics(), run_status=v.run_status, code_ref=v.commit, notes=v.notes(),
                             duration_ms=v.duration_ms, trace_ref=trace_ref, _receipt_id=receipt_id)
    if r.id is None:  # only a pack with dedup_mode "refuse" can get here
        raise BenchbookError(f"the verification was refused as a duplicate of {r.duplicate_of}")
    rec = Recorded(r.id, lg.agent, duplicate_of=r.duplicate_of, notice=r.notice, reported_by=reported_by)
    if claim is not None:
        rec.claim_id, rec.claim_existed = claim
        # A failure refutes whatever else was run. A pass supports only when every declared check ran: a partial
        # pass is recorded beside the claim, unlinked, so it neither verifies nor counts as a re-run in the false
        # completion rate (docs/code.md, "The numbers").
        if v.run_status == "ok" and (not v.all_passed or v.complete):
            rec.relation = "supports" if v.all_passed else "refutes"
            lg.link(r.id, rec.relation, rec.claim_id)
    if discard:
        _discard(lg, v, rec)
    return rec


def statements(piece: str, commit: str, reporter: str) -> tuple[str, str]:
    """The two statements a completion claim of check verify can have: the usual one, and the one naming the reporter
    that is used when someone else's claim already holds the usual one."""
    usual = f"{piece} is complete at {commit[:12]}"
    return usual, f"{usual}, reported by {reporter}"


# The completion claims of a piece and commit, oldest first: tagged with both and naming both in the payload, as
# code/pr.py finds them. Whatever their statement: a report written in other words is the same report (the reporter
# decides, in _completion_claim).
_OWN_CLAIMS = ("SELECT c.id, c.author, c.payload, a.role AS author_role, s.status, s.evidence_invalidated"
               " FROM benchbook.claims c"
               " JOIN benchbook.v_claim_status s ON s.project_id = c.project_id AND s.id = c.id"
               " LEFT JOIN benchbook.agents a ON a.project_id = c.project_id AND a.id = c.author"
               " WHERE c.project_id = %s AND c.kind = 'completion' AND c.tags @> %s"
               " AND c.payload ->> 'piece' = %s AND c.payload ->> 'commit' = %s"
               " ORDER BY c.created_at, c.id")
_CLAIM_ROW = ("SELECT c.kind, c.author, c.tags, c.payload, a.role AS author_role FROM benchbook.claims c"
              " LEFT JOIN benchbook.agents a ON a.project_id = c.project_id AND a.id = c.author"
              " WHERE c.project_id = %s AND c.id = %s")


def given_claim(lg: Ledger, ref: str, piece: str, commit: str, reported_by: str | None) -> tuple[UUID, str]:
    """(claim id, reporter) of --claim, after checking that it is a completion claim of this project about piece at
    commit (tags and payload, as code/pr.py finds it), and that --reported-by, when given, names its reporter."""
    from ..core.ids import short
    from ..core.ledger import reporter_of

    _, cid = lg.resolve(ref, ["claim"])  # within lg's project: another project's claim is not found
    rows = lg.sql_internal(_CLAIM_ROW, (lg.project_id, cid))
    if not rows:
        raise BenchbookError(f"--claim {ref}: no such claim in {lg.project_id}")
    row, name = rows[0], short("claim", cid)
    if row["kind"] != "completion":
        raise BenchbookError(f"--claim {name} is a {row['kind']} claim, not a completion")
    payload = row["payload"] if isinstance(row["payload"], dict) else {}
    tags = set(row["tags"] or [])
    if (payload.get("piece") != piece or payload.get("commit") != commit
            or not {f"piece:{piece}", f"commit:{commit}"} <= tags):
        raise BenchbookError(f"--claim {name} is about {payload.get('piece')!r} at {str(payload.get('commit'))[:12]} "
                             f"(tags and payload), not {piece} at {commit[:12]}")
    reporter = reporter_of(str(row["author"]), row["author_role"], payload.get("reported_by"))
    if reported_by is not None and reported_by != reporter:
        raise BenchbookError(f"--reported-by {reported_by}, but {name} records the report of {reporter}")
    return cid, reporter


def _completion_claim(lg: Ledger, v: Verification, reporter: str, report: Report | None) -> tuple[UUID, bool]:
    """The completion claim of (piece, commit, reporter), and whether it existed. A claim's identity is that triple,
    not its statement: propose_claim deduplicates on statement_hash, which any agent can take first (and which the
    client computes), so a claim is reused only when it is about this piece and commit (tags and payload) and records
    this reporter's report: ledger.reporter_of names the reporter, or the proposer wrote it exactly as this call
    would. When another claim holds the usual statement, the claim names the reporter in its statement; when that
    one is taken too, it gets the same statement under a hash nobody can know in advance.

    A lead's own claim (UNREPORTED) that nothing can decide any more is not used again: retracted, superseded, or
    verified by a run that was invalidated since. Nobody reported the commit, so there is no report to keep closed."""
    from ..core.dedup import statement_hash
    from ..core.ledger import UNREPORTED, reporter_of

    payload: dict[str, Any] = {"piece": v.piece, "commit": v.commit,
                               "reported_checks": report.mentions if report else []}
    if report is not None:
        payload["report"] = {"sha256": report.sha256, "bytes": report.bytes}
    if v.paths:  # T06: the brief finds the claim by the directories the commit changed
        payload["paths"] = list(v.paths)
    if v.files:  # T10: and compares these files with HEAD for "changed since"
        payload["files"] = list(v.files)
    proposer = lg
    if lg.token is None:
        proposer = lg.as_agent(reporter)
    else:  # a token is one agent: the verifier records the claim and names the reporter (ledger.implementers)
        payload["reported_by"] = reporter
    named = payload.get("reported_by")
    usual, with_reporter = statements(v.piece, v.commit, reporter)
    tags = [f"piece:{v.piece}", f"commit:{v.commit}", *(failures.FILE_TAG + p for p in v.paths)]

    def existing() -> UUID | None:
        for row in lg.sql_internal(_OWN_CLAIMS, (lg.project_id, tags[:2], v.piece, v.commit)):
            if reporter == UNREPORTED and (row["status"] in ("retracted", "superseded")
                                           or row["status"] == "verified" and row["evidence_invalidated"]):
                continue  # nobody's report, and nothing decides it: a lead that verifies the commit again starts over
            by = (row["payload"] or {}).get("reported_by")
            if reporter_of(row["author"], row["author_role"], by) == reporter or (
                    row["author"] == proposer.agent and by == named):
                return row["id"]  # type: ignore[no-any-return]
        return None

    if (found := existing()) is not None:
        return found, True
    for statement, h in ((usual, None), (with_reporter, None),
                         (with_reporter, statement_hash(f"{with_reporter}\0{uuid4().hex}"))):
        c = proposer._propose_claim("completion", statement, payload, tags, _dedup_hash=h)
        if c.duplicate_of is None:
            return c.id, False
        if (found := existing()) is not None:  # a verify of the same report recorded it in the meantime
            return found, True
    raise BenchbookError("the completion claim could not be recorded")  # unreachable: the last hash is new


def _discard(lg: Ledger, v: Verification, rec: Recorded) -> None:
    """A finished attempt of the commit that failed leaves its discarded-approach claim (failures.py). A run with
    uncommitted changes is no attempt of its commit and leaves none, nor does one that ran a pin config.toml no longer
    matches (it ran old declarations: the failure may be theirs); an interrupted one has no signature. The
    attempt is already recorded, so a failure here is reported, never raised: raising would make the spool record
    the attempt again."""
    sig = v.signature()
    if v.run_status != "ok" or sig is None or getattr(v, "dirty", False) or v.pin_stale:
        return
    try:
        c = failures.record_discarded(lg, rec.experiment_id, v.piece, sig, v.approach, v.commit, v.paths)
    except Exception as e:  # noqa: BLE001 - see the docstring
        rec.discarded_error = f"{type(e).__name__}: {str(e).strip()[:200]}"
        return
    rec.discarded_id, rec.discarded_new = c.id, c.duplicate_of is None


def _next_step(lg: Ledger, v: Verification, rec: Recorded, info: dict[str, Any], human: str) -> str:
    """What decides a completion that the nameless verifier (harness role) recorded: the same re-run as the lead
    when that run would decide verified, a person when a re-run cannot (weakened tests, or the lead is an
    implementer), and nothing more after a failed or partial run. Not under a token: it names one agent, which
    --agent lead would contradict. A re-run, not decide --oracle rerun on the stored attempts, which takes two steps
    (DECISIONS.md)."""
    if lg.role != "harness" or lg.token is not None or not rec.reported_by:
        return ""  # only the nameless verifier@<host>: a worker is not shown how to decide a piece as the lead
    attempts = info["attempts"]
    if any(a["guard_weakened"] is True or a["checks_changed"] is True for a in attempts) \
            or "lead" in info["implementers"] or v.not_new or info["not_new"]:
        return f". A person decides it: {human}"
    mine = next((a for a in attempts if a["id"] == rec.experiment_id), None)
    if (mine is None or not mine["complete"] or info["status"] not in ("proposed", "supported")
            or not all(a["passed"] for a in attempts)):
        return ""
    # the claim by id (one reporter may have several for one commit), the whole sha and the merge-base as the base:
    # the same claim, commit and declared checks whatever has moved since
    return (f". To decide, run it as the lead: benchbook --agent lead check verify {shlex.quote(v.piece)} "
            f"{v.commit} --claim {rec.claim_id} --base {v.base.merge_base} --project {shlex.quote(lg.project_id)}")


# The earlier completions of a piece that a claim replaces: tagged and named like every completion (_OTHER_PIECES), at
# another commit, nobody's judgement yet (ledger.SUPERSEDABLE), and recorded before the claim.
_EARLIER_OPEN = ("SELECT c.id, c.payload ->> 'commit' AS commit FROM benchbook.claims c"
                 " JOIN benchbook.v_claim_status s ON s.project_id = c.project_id AND s.id = c.id"
                 " WHERE c.project_id = %(p)s AND c.kind = 'completion' AND c.payload ->> 'piece' = %(piece)s"
                 " AND c.tags @> ARRAY['piece:' || (c.payload ->> 'piece'), 'commit:' || (c.payload ->> 'commit')]"
                 " AND c.payload ->> 'commit' <> %(commit)s AND s.status = ANY(%(open)s)"
                 " AND c.created_at < (SELECT created_at FROM benchbook.claims WHERE project_id = %(p)s AND id = %(c)s)"
                 " ORDER BY c.created_at, c.id")


def _supersede(lg: Ledger, v: Verification, claim: UUID, repo: Path | None) -> list[UUID]:
    """Supersede the piece's earlier open completions at other commits: the implementer reported the piece done again
    (after fixes, after review), so the earlier report is replaced, not judged. Not one whose commit descends from
    this claim's: then this report is of older work (a reviewer reporting an earlier commit late). A commit repo does
    not know cannot show that, and is superseded. The piece's name is the key, across branches, as everywhere a piece
    is read (DECISIONS.md, "Recording and deciding")."""
    from ..core.ids import short
    from ..core.ledger import SUPERSEDABLE

    rows = lg.sql_internal(_EARLIER_OPEN, {"p": lg.project_id, "piece": v.piece, "commit": v.commit,
                                           "open": list(SUPERSEDABLE), "c": claim})
    targets = [r["id"] for r in rows if not (repo is not None and isinstance(r["commit"], str)
                                             and descends_from(repo, r["commit"], v.commit))]
    if not targets:
        return []
    return lg.supersede_open(claim, targets, f"{v.piece} was reported done again at {v.commit[:12]} "
                                             f"({short('claim', claim)}), which replaces this report; not a judgement "
                                             "of it")


def _superseded_by(lg: Ledger, claim: UUID) -> str:
    from ..core.ids import short

    rows = lg.sql_internal("SELECT oracle_detail ->> 'superseded_by' AS by FROM benchbook.decisions"
                           " WHERE project_id = %s AND target_id = %s AND new_status = 'superseded'"
                           " ORDER BY created_at DESC, id DESC LIMIT 1", (lg.project_id, claim))
    by = _uuid(rows[0]["by"]) if rows else None
    return f" by {short('claim', by)}, a later completion of the piece" if by else ""


def _superseded_outcome(lg: Ledger, rec: Recorded) -> Outcome:
    from ..core.ids import short

    assert rec.claim_id is not None
    return Outcome(None, f"no decision: {short('claim', rec.claim_id)} was superseded"
                         f"{_superseded_by(lg, rec.claim_id)}; this re-run is recorded as its evidence",
                   [rec.experiment_id])


def _decide(lg: Ledger, v: Verification, rec: Recorded, repo: Path | None = None) -> Outcome:
    """Step 5, and with lead authority the piece's earlier open completions superseded by this one (_supersede).
    A claim already superseded decides nothing: superseded is final, and the run stays recorded as its evidence.
    repo: where the commits are, to tell a report of older work (None: every earlier open completion is replaced)."""
    from ..core.ids import short
    from ..core.ledger import DECIDERS, SUPERSEDERS

    if rec.claim_id is None:
        return Outcome(None, "no completion claim to decide (no --reported-by)")
    info = lg.completion_attempts(rec.claim_id)
    assert info is not None
    if info["status"] == "superseded":
        return _superseded_outcome(lg, rec)
    replaced = []
    if lg.role in DECIDERS and info["status"] in SUPERSEDERS:  # Ledger.supersede_open checks it again, locked
        replaced = _supersede(lg, v, rec.claim_id, repo)
    # The status _judge reads and the decision it writes stay together: a supersede of this claim waits for both
    # (Ledger.judging); one that came after the read above is seen by _judge's own read.
    with lg.judging(rec.claim_id):
        out = _judge(lg, v, rec)
    if replaced:
        out.superseded = replaced
        out.reason += (f"; superseded {len(replaced)} earlier completion(s) of {v.piece} nobody had decided: "
                       + ", ".join(short("claim", c) for c in replaced))
    return out


def _judge(lg: Ledger, v: Verification, rec: Recorded) -> Outcome:
    """The decision itself, under the claim's judgement lock (_decide). The ledger's rule (decide, rule all_pass) is
    what makes a completion verified; this only picks the decision the evidence calls for and asks the rule before
    writing anything."""
    from ..core.ids import short
    from ..core.ledger import DECIDERS, TRANSITIONS

    assert rec.claim_id is not None
    info = lg.completion_attempts(rec.claim_id)
    assert info is not None
    if info["status"] == "superseded":  # since _decide's read; under the judgement lock nothing supersedes it now
        return _superseded_outcome(lg, rec)
    status, claim, attempts = info["status"], rec.claim_id, info["attempts"]
    human = f"benchbook decide {short('claim', claim)} verified|refuted --oracle human --as human --rationale ..."
    if lg.role not in DECIDERS:
        return Outcome(None, f"recorded without a decision: {lg.agent} has role {lg.role}, and verify decides only "
                             "with lead authority (orchestrator or human role)" + _next_step(lg, v, rec, info, human))
    if touched := [a for a in attempts if a["guard_weakened"] is True or a["checks_changed"] is True]:
        files = sorted({f for a in touched for f in a["weakened_files"]})
        changed = any(a["checks_changed"] is True for a in touched)
        what = " and ".join(([f"{len(files)} guarded test file(s) in a way that can weaken them"] if files else [])
                            + (["[checks]"] if changed else []))
        if v.pin_stale and not files and not v.integrity.config_changed:  # only the lead's config.toml moved
            return Outcome(None, "no decision: the checks ran from a pin that .benchbook/config.toml no longer "
                                 f"matches, so a re-run cannot verify it; run {pin_command(v.base.pin_piece)}, then "
                                 f"verify again, and a person decides ({human})", [a["id"] for a in touched],
                           person=True, checks_changed=changed)
        return Outcome(None, f"no decision: the commit changed {what or 'its tests (fewer ran)'}, so a re-run cannot "
                             f"verify it; a person has to decide ({human})", [a["id"] for a in touched], person=True,
                       guard_files=files, checks_changed=changed)
    mine = next((a for a in attempts if a["id"] == rec.experiment_id), None)
    if mine is None:  # the claim names another piece or commit than this run (an older claim with the same text)
        return Outcome(None, f"no decision: {short('claim', claim)} is about {info['piece']} at "
                             f"{str(info['commit'])[:12]}, not this run", person=True)
    if mine["passed"] and not mine["complete"]:
        return Outcome(None, f"no decision: this run ran {v.total} of the {len(v.declared)} declared checks "
                             f"(not run: {', '.join(v.missing)}); only a run of every declared check can verify",
                       [rec.experiment_id])
    others = [a for a in attempts if a["id"] != rec.experiment_id]
    # A failed run disagrees with a passing one that ran every declared check, not with one that skipped the check
    # that failed here (--checks).
    if differ := [a for a in others if a["passed"] != mine["passed"] and (mine["passed"] or a["complete"])]:
        evidence = [rec.experiment_id, *(a["id"] for a in differ)]
        ids = ", ".join(f"{short('experiment', a['id'])} by {a['author']}" for a in differ)
        said = "passed" if mine["passed"] else "failed"
        if "inconclusive" not in TRANSITIONS.get(status, set()):
            return Outcome(None, f"no decision: this re-run {said} and {ids} did not, but the claim is already "
                                 f"{status}; a person decides ({human})", evidence, person=True)
        d = lg.decide(claim, "inconclusive", "rerun",
                      f"check verify: the re-run of {v.piece} at {v.commit[:12]} {said}, {ids} did not", evidence)
        return Outcome("inconclusive", f"inconclusive: the re-run {said} and {ids} did not", evidence, [d.id])
    if not mine["passed"]:
        return Outcome(None, "no decision: a check failed, and the refutes link records it (refuted is final, so a "
                             "person decides it; or the implementer reports a fixed commit)", [rec.experiment_id])
    evidence = [rec.experiment_id, *(a["id"] for a in others)]
    if status == "verified":
        return Outcome(None, "already verified; this re-run agrees", evidence)
    if why_not := v.not_new or info["not_new"]:  # this report's decision, or one stored for the claim
        return Outcome(None, f"no decision: the reported commit is no new work ({why_not}), so a re-run cannot show "
                             f"that the reported work was done; a person decides ({human})", evidence, person=True)
    if status not in ("proposed", "inconclusive", "supported"):
        return Outcome(None, f"no decision: the claim is {status}", evidence)
    try:
        detail = lg.check_rerun(claim, evidence)
    except InvalidTransition as e:
        return Outcome(None, f"no decision: {e}", evidence, person=True)
    why = (f"check verify: every declared check passed in a re-run of {v.piece} at {v.commit[:12]} by {lg.agent}, "
           f"nothing guarded touched, [checks] unchanged; implementer {', '.join(detail['implementers'])}")
    done = []
    if status != "supported":
        done.append(lg.decide(claim, "supported", "rerun", why, evidence).id)
    try:
        done.append(lg.decide(claim, "verified", "rerun", why, evidence).id)
    except InvalidTransition as e:  # something was recorded between the check and the decision
        return Outcome(None, f"supported, not verified: {e}", evidence, done, person=True)
    return Outcome("verified", f"verified (oracle rerun, {len(evidence)} attempt(s) as evidence)", evidence, done)
