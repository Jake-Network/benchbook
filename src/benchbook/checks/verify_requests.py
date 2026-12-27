"""Resolve a Claude Code report in the hook and verify it in the existing spool processor."""
from __future__ import annotations

import hashlib
import json
import os
import re
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid5

from .. import config
from ..code.findings import APPROACH_LINE, footer_pieces
from ..code.findings import DONE_LINE as _DONE
from ..code.pr import TRAILER
from ..errors import BenchbookError
from ..hooks import boundary as boundary_hooks
from ..hooks import citations, merge_gate, plan_events, session_notes, spooler
from ..hooks import subagent as hooks
from .run import APPROACH, PIECE

if TYPE_CHECKING:
    from ..core.ledger import Ledger
    from .verify import Recorded, Verification

# One parenthesised tail may follow the sha (`커밋: 1a2b3c4 (feat/x, /path/to/worktree)`); any other text after it
# makes the line a sentence that mentions a sha, not a report of one.
_COMMIT = re.compile(r"(?im)^[ \t]*(?:commit|커밋):[ \t]*([0-9a-f]{7,40})(?:[ \t]+\([^)\n]*\))?[ \t]*$")
_SHA = re.compile(r"\b[0-9a-fA-F]{40}\b")


def reported_ref(report: str) -> str | None:
    lines = report.rstrip().splitlines()
    if lines and (done := _DONE.fullmatch(lines[-1])):
        return done[1].lower()
    for pattern in (_COMMIT, _SHA):
        refs = {m.lower() for m in pattern.findall(report)}
        if refs:
            return next(iter(refs)) if len(refs) == 1 else None
    return None


def reported_piece(repo: Path, commit: str, report: str, launched: str | None = None) -> str | None:
    """The piece a report is about: the commit's trailer, the report's `piece:` line, the piece its subagent was
    launched for (plan_events.launched_piece), else the one branch at the commit. The launch comes before the branch: a
    worktree's branch has a name of its own, and the plan's card and the re-run would be two pieces."""
    git = boundary_hooks._git
    trailers = git(repo, "show", "-s", f"--format=%(trailers:key={TRAILER},valueonly)", commit)
    pieces = footer_pieces(report)
    given = [launched] if launched else []
    branches = git(repo, "for-each-ref", "--points-at", commit, "--format=%(refname:lstrip=2)", "refs/heads") \
        if not trailers and not pieces and not given else ""
    for values in (trailers.splitlines(), pieces, given, branches.splitlines()):
        names = set(values)
        if names:
            name = next(iter(names))
            return name if len(names) == 1 and PIECE.fullmatch(name) and name.isprintable() else None
    return None


def reported_approach(report: str) -> str | None:
    """The approach the report's footer names (`approach: <name>`, read as the `piece:` line is), or None without
    exactly one valid name."""
    names = set(footer_pieces(report, APPROACH_LINE))
    name = next(iter(names)) if len(names) == 1 else None
    return name if name is not None and APPROACH.fullmatch(name) and name.isprintable() else None


def _approach(value: Any) -> str | None:
    """A queued request's approach, checked again: the request file is read back from the spool."""
    return value if isinstance(value, str) and APPROACH.fullmatch(value) and value.isprintable() else None


def reported_target(repo: Path, report: str, launched: str | None = None) -> tuple[str, str] | None:
    """(commit, piece) a report names in repo: its commit (reported_ref) resolved to a full sha, and the piece
    (reported_piece). The automatic re-run and the out-of-scope findings of the same report both use it, so the
    findings are tagged with the piece the re-run verifies (PR #4 issue 3)."""
    ref = reported_ref(report)
    if ref is None:
        return None
    commit = boundary_hooks._git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    if not _SHA.fullmatch(commit) or (piece := reported_piece(repo, commit, report, launched)) is None:
        return None
    return commit, piece


def enqueue(data: dict[str, Any]) -> str:
    """Queue a re-run for a report that names a commit. The report is the foreground Agent result (PostToolUse) or,
    for an agent Claude Code ran in the background, its SubagentStop (agent_type and last_assistant_message): since
    2.x an Agent call without run_in_background comes back async_launched too (T08, 2.1.330)."""
    response = data.get("tool_response")
    if data.get("hook_event_name") == "SubagentStop":
        if not data.get("agent_type"):  # compaction runs as an untyped subagent
            return ""
    elif data.get("tool_name") not in ("Agent", "Task") or (
            isinstance(response, dict) and response.get("status") == "async_launched"):
        return ""
    session = data.get("session_id", "")
    # One report's two events can differ in the whitespace around its text: the report is the stripped text, for
    # telling the events apart (text_key) and for keying its verdict (report_sha256) alike.
    report = citations.extract_text(data).strip()
    if reported_ref(report) is None or session_notes.notes_dir(session) is None:
        return ""
    where = boundary_hooks.where(data)
    if where is None or where.repo is None:
        return ""
    if (target := reported_target(where.repo, report, plan_events.launched_piece(data))) is None:
        return ""
    commit, piece = target
    reporter = hooks._agent_type(data) or "unknown"
    if len(reporter) > 100 or not reporter.isprintable():
        return ""
    line = f"benchbook: re-running the checks of {piece} at {commit[:7]} in the background"
    notes = session_notes.notes_dir(session)
    assert notes is not None  # checked above
    notes.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = hashlib.sha256(json.dumps([where.project, piece, commit]).encode()).hexdigest()
    name = f"queued-{key}.txt"
    queued, said = notes / name, notes / session_notes.DELIVERED / name
    stop = data.get("hook_event_name") == "SubagentStop"
    spool = None
    # Keep one display notice per commit, but only suppress a foreground request if SubagentStop queued this
    # report of this agent for this writer. Each report gets its own verdict (process).
    report_hash = hashlib.sha256(report.encode()).hexdigest()
    agent_id = citations.agent_of(data)
    started = citations.run_start(data)  # a commit older than this is not the report's work
    try:
        with spooler._lock(notes, blocking=True):
            target_spool = spooler._spool_dir()
            text_key = [name, target_spool.name, reporter, report]

            def marker(kind: str, *extra: str) -> Path:
                return notes / f"{kind}-{hashlib.sha256(json.dumps([*text_key, *extra]).encode()).hexdigest()}.request"

            # SubagentStop always names its agent; a PostToolUse:Agent only through tool_response.agentId, which the
            # hooks reference does not document. So SubagentStop leaves a proof under the id and one without, and a
            # PostToolUse without an id finds the latter; a SubagentStop after a PostToolUse that queued the report
            # without an id (posted) keys its request the same way, so the lead gets the report's line once.
            anyone = marker("queued")
            proof = marker("queued", agent_id) if agent_id else anyone
            posted = marker("posted")
            request = {"piece": piece, "commit": commit, "agent_type": reporter, "session_id": session,
                       "repo": str(where.repo), "report_sha256": report_hash}
            if approach := reported_approach(report):
                request["approach"] = approach
            if agent_id and not (stop and posted.is_file()):
                request["agent_id"] = agent_id
            if started is not None:
                request["started_at"] = started.isoformat()
            verdict = report_key(key, request)
            # An event that knows the report's start while the request queued before did not (SubagentStop before
            # the transcript was written) queues it again under the same report: its verdict replaces the other's.
            learned = started is not None and not _start_known(notes, verdict)
            if stop or learned or not proof.is_file() or not target_spool.is_dir():
                target_spool.mkdir(parents=True, exist_ok=True, mode=0o700)
                if not stop and "agent_id" not in request:
                    session_notes.write_note(posted, "queued without the agent's id")
                spooler._write_spool(target_spool, {"event": "verify-request", "project": where.project,
                                                    "accepted": True, "data": request})
                spool = target_spool
                if started is not None:
                    _learn_start(notes, verdict)
                merge_gate.mark(notes, commit, piece, [f"verify-{verdict}.txt"], reporter)
            else:
                spool = target_spool  # recover if the paired hook exited before launching the processor

            if stop:
                posted.unlink(missing_ok=True)
                for path in dict.fromkeys([proof, anyone]):
                    session_notes.write_note(path, "queued")
                if not queued.exists() and not said.exists():
                    session_notes.write_note(queued, line)
                return ""

            proof.unlink(missing_ok=True)
            anyone.unlink(missing_ok=True)
            if queued.exists():
                said.parent.mkdir(exist_ok=True)
                with suppress(FileNotFoundError):  # another lead hook may have delivered it
                    os.replace(queued, said)
                    return line
                return ""
            if not said.exists():
                said.parent.mkdir(exist_ok=True)
                session_notes.write_note(said, line)
                return line
            return ""
    finally:
        if spool is not None:  # a note write can fail after the request has already been queued
            hooks._log_notices()
            spooler.start_processor(spool, spooler.VERIFY)


def _start_known(notes: Path, verdict: str) -> bool:
    return (notes / f"verify-{verdict}.start").is_file()


def _learn_start(notes: Path, verdict: str) -> None:
    """Under the notes lock: from now on only a run that knows the report's start gives its verdict. The first time,
    drop the verdict a run without the start left (pending or delivered), so the merge gate waits for the new one and
    the lead reads it; a request without the start that is still queued leaves no verdict (process)."""
    marker = notes / f"verify-{verdict}.start"
    if marker.is_file():
        return
    name = f"verify-{verdict}.txt"
    for path in (notes / name, notes / session_notes.DELIVERED / name):
        path.unlink(missing_ok=True)
    session_notes.write_note(marker, "a request with the report's start is queued")


def report_key(key: str, request: dict[str, Any]) -> str:
    """One report: the commit (key), the session, the reporter, the report's text and the agent that wrote it. Two
    agents of one type can send the same text; the same agent's report comes with SubagentStop and PostToolUse."""
    agent = [request["agent_id"]] if isinstance(request.get("agent_id"), str) else []
    identity = [key, request["session_id"], request["agent_type"], request["report_sha256"], *agent]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _result_line(run: Verification, record: Recorded, oracle: str | None = None, role: str | None = None,
                 status: str | None = None) -> str:
    """role: the re-running agent's; when nothing decided the claim, the line says why the rest of it does not.
    status: the claim's now; a retracted or refuted claim is final whoever decided it (a person, or `decide --oracle
    rerun`), and a passing re-run does not clear it. A superseded one is final too, but replaced, not judged: the line
    says so and stays as the re-run left it."""
    from ..core.ids import short
    from ..core.ledger import DECIDERS
    from ..core.lookup import checked
    from .verify import RETRY_FAILED, RETRY_FAILED_OTHER, RETRY_PASSED, shorten

    if run.environment:  # what failed (a [verify] step and its exit, or the check failing at the merge-base)
        result = f"environment failure ({shorten(run.environment, 160)})"
    elif run.retry == RETRY_PASSED:  # not "re-run passed", which clears a merge
        result = f"re-run failed ({(run.first_signature or 'a check')[:120]}), then passed on a retry"
    elif run.retry in (RETRY_FAILED, RETRY_FAILED_OTHER):
        result = "re-run failed, and again on a retry" + (
            " with a different failure" if run.retry == RETRY_FAILED_OTHER else "")
    else:
        result = "re-run passed" if run.all_passed and run.complete else "re-run failed"
    guard = ("tests weakened or check declarations changed; needs review"
             if run.integrity.guard_weakened or run.integrity.checks_changed else "tests not weakened")
    if run.pin_stale:  # named beside a weakened test or the commit's own [checks] change, which need their own step
        from .declarations import pin_command

        cmd = pin_command(run.base.pin_piece)
        stale = f"checks ran from a pin .benchbook/config.toml no longer matches (run {cmd})"
        guard = (f"tests weakened or check declarations changed, and {stale}; needs review"
                 if run.integrity.guard_weakened or run.integrity.config_changed else f"{stale}; needs review")
    if run.not_new:  # this report's own decision; never "tests not weakened, checked", which clears a merge
        guard += f"; the commit is no new work of this report ({run.not_new})"
        if oracle is not None:  # by another report, or by this one's run that did not know the start; final
            guard += "; the claim was already verified"
        guard += "" if "needs review" in guard else "; needs review"
    verdict = checked(oracle)
    if status in ("retracted", "refuted"):
        guard += f"; the claim is {status}" + ("" if "needs review" in guard else "; needs review")
    if record.outcome and record.outcome.decision == "inconclusive":
        guard += "; attempts disagree"
    elif record.outcome and record.outcome.person and "needs review" not in guard:
        guard += "; needs review"
    if status == "superseded":  # a later report of the piece replaced it: nothing decides this claim any more
        verdict += " (the claim was superseded by a later completion of the piece)"
    elif oracle is None and record.claim_id is not None and result == "re-run passed" and "needs review" not in guard:
        if role is not None and role not in DECIDERS:
            verdict += f" (recorded by a {role} agent; a lead decides)"
        elif not run.complete:
            verdict += " (not every declared check ran)"
    ref = short("claim", record.claim_id) if record.claim_id else short("experiment", record.experiment_id)
    if run.retry_of is not None:  # the gate's hold message names the runs to invalidate
        ref += (f"; failed run {short('experiment', run.retry_of)}" if run.retry == RETRY_PASSED else
                f"; runs {short('experiment', run.retry_of)}, {short('experiment', record.experiment_id)}")
    return (f"benchbook: {run.piece} {run.commit[:7]}: {result} ({run.total} checks, "
            f"{run.duration_ms / 1000:.1f}s), {guard}, checked: {verdict} ({ref})")


def _cached_run(lg: Ledger, path: Path, piece: str, commit: str) -> UUID | None:
    """The receipt of a finished run of piece at commit that path keeps, when its attempt is in the ledger. A file of
    an earlier version kept the line itself, which is no run: it is read as none, and the request runs again."""
    from . import verify as checks

    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        receipt = UUID(cached["receipt"]) if isinstance(cached, dict) and isinstance(cached.get("receipt"), str) \
            else None
    except (FileNotFoundError, ValueError):
        return None
    if receipt is None:
        return None
    try:
        if checks._stored_attempt(lg, receipt, piece, commit) is None and \
                checks._stored_attempt(lg, uuid5(receipt, "first run"), piece, commit) is None:
            return None
    except BenchbookError:  # another agent's, piece's or commit's attempt
        return None
    return receipt


def process(data: dict[str, Any], project: str, receipt: UUID, spool: Path) -> str:
    """The spool lock serializes attempts for this database and writer. Keep the result for duplicate reports."""
    from ..core.ledger import Ledger
    from . import verify as checks

    piece, commit, reporter = data["piece"], data["commit"], data["agent_type"]
    notes = session_notes.notes_dir(data["session_id"])
    if notes is None or not PIECE.fullmatch(piece) or not _SHA.fullmatch(commit):
        raise ValueError("invalid verification request")
    # Authenticate even for a cached result: a token may have been revoked since it queued this request.
    lg = Ledger.open(project=project, agent=config.default_agent(checks.default_rerunner()), role="orchestrator")
    if lg.token is not None:
        spooler.remember_writer(project, lg.agent)
    if lg.pack.name != "code":
        return "skipped:requires code pack"
    key = hashlib.sha256(json.dumps([project, piece, commit]).encode()).hexdigest()
    results = spool / "verify-results"
    started = citations._ts(data.get("started_at"))
    # A verdict is the report's: its claim is the reporter's, and whether the commit is new work of it depends on
    # when its run started. A finished run is reused only for a report that both share (another report of the same
    # agent type whose start says the same, or the same report from its other hook); an environment failure only for
    # the same report, since another may come after the environment is fixed. The run is reused, never its line:
    # verify rebuilds it from the attempt it stored (its receipt) and it is decided again from the claim as it is now,
    # so a claim retracted since the first line was made is not cleared by that line (second review of PR #67).
    kind = checks.start_kind(Path(data["repo"]), commit, started)
    # The approach the report names is the run's (config.approach, its discarded claim): a report of the same commit
    # naming another approach, or one where the first named none, is its own run (review of PR #75).
    approach = _approach(data.get("approach"))
    shared_key = hashlib.sha256(json.dumps([project, piece, commit, reporter, kind, *([approach] if approach else [])])
                                .encode()).hexdigest()
    shared = results / f"{shared_key}.json"
    verdict = report_key(key, data)
    transient = results / f"report-{verdict}{'' if kind is None else '-' + kind}.json"
    # A verdict made without the report's start is provisional: once an event of the report came with the start
    # (_learn_start), a request without it decides nothing and leaves no line; the request with it does both.
    if started is None and _start_known(notes, verdict):
        return "skipped:the report came again with its start"
    ran = _cached_run(lg, shared, piece, commit) or _cached_run(lg, transient, piece, commit) or receipt
    run, record = checks.verify(lg, piece, commit, repo=Path(data["repo"]), reported_by=reporter,
                                trace_ref={"source": "agent-result", "report_sha256": data["report_sha256"],
                                           **({"started_at": started.isoformat()} if started is not None else {})},
                                receipt_id=ran, retry=True, started_at=started, decide=started is not None,
                                approach=approach)
    notes.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = f"verify-{verdict}.txt"
    # A start that came during the run (it ran without the notes lock) is seen here, before the run decides. The
    # decision and the claim's status are read outside the lock, which the lead's hooks wait for (enqueue): a start
    # that comes while the decision is written is one that came after it, and the line is checked again below.
    if started is None and _start_known(notes, verdict):
        return "skipped:the report came again with its start"
    if started is None:
        record.outcome = checks._decide(lg, run, record, Path(data["repo"]))
    oracle = status = None
    if record.claim_id is not None:
        rows = lg.sql_internal(
            "SELECT status, last_oracle, evidence_invalidated FROM benchbook.v_claim_status"
            " WHERE project_id = %s AND id = %s", (project, record.claim_id))
        if rows:
            status = rows[0]["status"]
            if status == "verified" and not rows[0]["evidence_invalidated"]:
                oracle = rows[0]["last_oracle"]
    line = _result_line(run, record, oracle, lg.role, status)
    results.mkdir(mode=0o700, exist_ok=True)
    spooler._write_info(transient if run.environment is not None else shared, {"receipt": str(ran)})
    # Under the notes lock, which _learn_start takes too: a line without the start is never written once the start
    # is known, and one with it replaces it.
    with spooler._lock(notes, blocking=True):
        if started is not None:
            _learn_start(notes, verdict)  # a request queued by an earlier version wrote no marker
        elif _start_known(notes, verdict):
            return "recorded:verification"  # the request with the start gives the line
        if not (notes / name).exists() and not (notes / session_notes.DELIVERED / name).exists():
            session_notes.write_note(notes / name, line)
    if oracle is not None and status == "verified":
        _note_ready(lg, piece, Path(data["repo"]), notes)
    return "recorded:verification"


def _note_ready(lg: Ledger, piece: str, repo: Path, notes: Path) -> None:
    """Tell the lead which planned pieces PIECE's verification lets start, each once a session.

    A note of its own: the merge gate reads the whole verdict note as one line (merge_gate._CLEAN_VERDICT), and a line
    added to it would make a passed verdict read as not clean. Notes are delivered by file name, so this one's sorts
    after verify-*. A failure is logged only: the verdict is recorded and must not be tried again for it."""
    from ..code import plan

    try:
        for i in plan.now_ready(lg, piece, _main_worktree(repo)):
            name = f"zz-plan-ready-{hashlib.sha256(i.piece.encode()).hexdigest()}.txt"
            with spooler._lock(notes, blocking=True):
                if not (notes / name).exists() and not (notes / session_notes.DELIVERED / name).exists():
                    session_notes.write_note(notes / name, f"benchbook plan: now ready: {i.piece}"
                                             + (f" ({i.note})" if i.note else ""))
    except Exception:  # noqa: BLE001
        import traceback

        spooler.log("plan: ready pieces not announced: " + traceback.format_exc())


def _main_worktree(repo: Path) -> Path:
    """The repository's main worktree, where the lead most often merges. A report can come from its subagent's own
    worktree, whose HEAD has the piece's commit whether or not the lead merged it."""
    first = boundary_hooks._git(repo, "worktree", "list", "--porcelain").partition("\n")[0]
    path = Path(first.removeprefix("worktree "))
    return path if first.startswith("worktree ") and path.is_dir() else repo
