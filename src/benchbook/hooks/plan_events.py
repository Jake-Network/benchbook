"""When a subagent of a planned piece starts and ends (code/plan.py), from the lead's hooks in Claude Code.

A subagent is a piece's when its prompt has the line `piece: <name>`. The hook reads that line where the event has it:
tool_input.prompt when the lead calls for one, the first message of the subagent's transcript when it ends or is
resumed.
A foreground subagent's SubagentStop comes before the PostToolUse that names its launch, so an end cannot rely on
anything the launch left behind. Without the line nothing is queued. The prompt itself is never stored.

A foreground subagent's PostToolUse comes only when it has ended, so a session cut off before then would leave no trace
of the launch. PreToolUse queues the call itself (`launching`, with its tool_use_id: the subagent has no id yet) and the
launch names the same call.

SubagentStop can come before the subagent's transcript is on disk. Only the PostToolUse of its call then says whose it
was, so while the call of a planned piece is open such a report is put aside (_hold), and its end and its re-run are
queued under the piece's name when the call returns. What is still aside when no such call is open is queued as it is
(release), and what a session left behind at the start of a later one (release_left). A session can go on in another
project or as another writer, so an open call and a report put aside are bound to both (_binding), and only a hook of
the same two ever touches them (_mine).

A refused or interrupted call has no hook of its own. The lead gets no new prompt while a call is open, so a prompt says
that the calls still noted were never answered (`unanswered`).

The hook only queues; the spool's processor finds the card (plan.record_event), so no hook waits for the ledger. An
entry that fails is tried again after later ones, so each says when its hook ran, by a clock all sessions of the machine
share (`at` and `clock`, now): the plan goes by that."""
from __future__ import annotations

import json
from itertools import islice
from pathlib import Path
from typing import Any

from . import session_notes

EVENT = "plan-event"
LAUNCHING, LAUNCHED, RESUMED, ENDED, UNANSWERED = "launching", "launched", "resumed", "ended", "unanswered"
FIRST_ROWS = 20  # of a transcript, within which its prompt is
CLOCK = "plan-clock"  # the folder in the state directory with the machine's clock and its lock
LEFT = 5 * 60 * 10**9  # ns a report may be aside before another session takes it: its own call returns in seconds
GIVEN_UP = 24 * 3600 * 10**9  # ns after which one that cannot be queued is dropped
AHEAD = 5 * 60 * 10**9  # ns the clock may be ahead of the machine's: one that steps is, by about a minute (WSL2)


def prompt_piece(prompt: object) -> str | None:
    """The one piece a prompt names on a line of its own; None when it names none or several."""
    if not isinstance(prompt, str) or "piece:" not in prompt.lower():
        return None  # most subagents: nothing more is imported for them
    from ..checks.run import PIECE
    from ..code.findings import PIECE_LINE

    names = set(PIECE_LINE.findall(prompt))
    name = next(iter(names)) if len(names) == 1 else None
    return name if name is not None and PIECE.fullmatch(name) and name.isprintable() else None


def launched_piece(data: dict[str, Any]) -> str | None:
    """The piece the subagent this event is about was launched for."""
    if data.get("hook_event_name") != "SubagentStop" and data.get("tool_name") in ("Agent", "Task"):
        given = data.get("tool_input")
        return prompt_piece(given.get("prompt")) if isinstance(given, dict) else None
    from .citations import _agent_transcripts

    for path in _agent_transcripts(data):
        if (prompt := _first_message(path)) is not None:
            return prompt_piece(prompt)
    marker = _marker(data.get("session_id"), data.get("agent_id"))  # a transcript not written yet
    try:
        return marker.read_text(encoding="utf-8").strip() or None if marker is not None else None
    except OSError:
        return None


def _marker(session: object, agent: object) -> Path | None:
    """Where the launch of a background subagent leaves its piece."""
    from .citations import _AGENT_ID

    notes = session_notes.notes_dir(session)
    if notes is None or not isinstance(agent, str) or not _AGENT_ID.fullmatch(agent):
        return None
    return notes / f"launched-{agent}.piece"


def _first_message(path: Path) -> str | None:
    try:
        with path.open(encoding="utf-8", errors="replace") as f:
            for line in islice(f, FIRST_ROWS):
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("type") == "user" and isinstance(row.get("message"), dict):
                    content = row["message"].get("content")
                    if isinstance(content, list):
                        content = "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
                    return content if isinstance(content, str) else None
    except OSError:
        pass
    return None


def _event(data: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """(what happened, the input to read the piece from), None for an event that is neither a start nor an end. Only
    the lead's own launches count: a hook inside a subagent has an agent_id (session_notes.for_lead)."""
    if data.get("hook_event_name") == "SubagentStop":
        return (ENDED, data) if data.get("agent_type") else None  # compaction runs as an untyped subagent
    if data.get("hook_event_name") == "PreToolUse":
        return (LAUNCHING, data) if data.get("tool_name") in ("Agent", "Task") and not data.get("agent_id") else None
    response = data.get("tool_response")
    if data.get("agent_id") or not isinstance(response, dict):
        return None
    if data.get("tool_name") in ("Agent", "Task"):
        return LAUNCHED, data
    if data.get("tool_name") == "SendMessage" and response.get("resumedAgentId"):
        return RESUMED, {"hook_event_name": "SubagentStop", "session_id": data.get("session_id"),
                         "transcript_path": data.get("transcript_path"), "agent_id": response["resumedAgentId"]}
    return None


def _is_call(data: dict[str, Any]) -> bool:
    return data.get("hook_event_name") != "SubagentStop" and data.get("tool_name") in ("Agent", "Task")


def _calling(notes: Path, call: object) -> Path:
    """What an open call of a planned piece leaves in the session's notes folder."""
    import hashlib

    return notes / f"calling-{hashlib.sha256(str(call).encode()).hexdigest()[:32]}"


def _ended(notes: Path, agent: str) -> Path:
    """What the recorded end of a subagent leaves, so that the return of its call does not record it again."""
    return notes / f"ended-{agent}"


def _held(notes: Path, agent: str) -> Path:
    return notes / f"held-{agent}.json"


def now() -> dict[str, Any]:
    """{"at", "clock"}: the time in ns, always later than the last one given on this machine, whatever the session (a
    wall clock can step back), and the clock's own id: the times of two clocks do not compare. A machine whose time was
    far ahead and was set right goes on with a new clock, or every later time would be that far ahead."""
    import time
    from uuid import uuid4

    from .. import config
    from .spooler import _lock

    folder = config.state_dir() / CLOCK
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _lock(folder, blocking=True):
        try:
            clock, given = (folder / "last").read_text(encoding="utf-8").split()
            last = int(given)
        except (OSError, ValueError):
            clock, last = uuid4().hex, 0
        if last - time.time_ns() > AHEAD:
            clock, last = uuid4().hex, 0
        at = max(time.time_ns(), last + 1)
        session_notes.write_note(folder / "last", f"{clock} {at}")
    return {"at": at, "clock": clock}


def _binding(data: dict[str, Any]) -> tuple[str, str] | None:
    """The project a hook ran in and the spool of its ledger and writer; None outside a project."""
    from .boundary import where
    from .spooler import _spool_dir

    return None if (w := where(data)) is None else (w.project, str(_spool_dir()))


def _mine(notes: Path, pattern: str, binding: tuple[str, str]) -> list[Path]:
    """The files of PATTERN that a hook of the same project and spool left."""
    return [p for p in sorted(notes.glob(pattern)) if (kept := _read(p)) is not None
            and (kept.get("project"), kept.get("spool")) == binding]


def _read(path: Path) -> dict[str, Any] | None:
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return kept if isinstance(kept, dict) else None


def _hold(data: dict[str, Any]) -> bool:
    """Put a subagent's end aside when nothing says yet which piece it was for and it may be that of an open call."""
    from .citations import _AGENT_ID, _agent_transcripts

    notes, agent = session_notes.notes_dir(data.get("session_id")), data.get("agent_id")
    if notes is None or not isinstance(agent, str) or not _AGENT_ID.fullmatch(agent) or not any(
            notes.glob("calling-*")) or any(_first_message(p) is not None for p in _agent_transcripts(data)):
        return False
    from .spooler import _lock

    if (binding := _binding(data)) is None:
        return False
    stamp = now()
    with _lock(notes, blocking=True):  # release removes the call and reads what is aside under the same lock
        if not _mine(notes, "calling-*", binding):
            return False
        session_notes.write_note(_held(notes, agent), json.dumps({
            **stamp, "data": data, "project": binding[0], "spool": binding[1]}))
    return True


def _aside(path: Path) -> dict[str, Any] | None:
    """A report put aside, with when it came; None when it is gone or cannot be read."""
    kept = _read(path)
    return kept if kept is not None and isinstance(kept.get("data"), dict) and isinstance(kept.get("at"), int) else None


def _age(kept: dict[str, Any]) -> int:
    """How long ago a report was put aside, in ns. One of far in the future is of a time that was wrong: old."""
    import time

    return abs(time.time_ns() - int(kept["at"]))


def _agent_aside(path: Path) -> str:
    return path.name.removeprefix("held-").removesuffix(".json")


def _of_returned(data: dict[str, Any], binding: tuple[str, str]) -> Path | None:
    """What was put aside of the subagent whose call has returned. The return says all it did, so it is not queued."""
    from .citations import agent_of, extract_text

    notes = session_notes.notes_dir(data.get("session_id"))
    aside = _mine(notes, "held-*.json", binding) if notes is not None else []
    if notes is None or not aside:
        return None
    if (agent := agent_of(data)) is not None:
        path = _held(notes, agent)
        return path if path in aside else None
    # a result without its agent's id: by what it says, stripped as the re-run's request is (verify_requests.enqueue)
    said = extract_text(data).strip()
    return next((p for p in aside if (kept := _aside(p)) is not None and extract_text(kept["data"]).strip() == said),
                None)


def _completed(data: dict[str, Any]) -> bool:
    response = data.get("tool_response")
    return _is_call(data) and isinstance(response, dict) and response.get("status") == "completed"


def _failed(what: str) -> None:
    import traceback

    from .spooler import log

    log(f"{what}: {traceback.format_exc()}")


def release(data: dict[str, Any]) -> None:
    """A call has returned and its hook has queued what it says, or the lead has a new prompt, so that none is open.
    Queue what was put aside for want of its piece, once no call of a planned piece is open. What belongs to another
    project or writer stays: the session may go back to it, and a later session of that project takes the rest."""
    try:
        notes = session_notes.notes_dir(data.get("session_id"))
        if notes is None or data.get("agent_id") or not any(notes.glob("calling-*")) and not any(
                notes.glob("held-*.json")):
            return
        from .spooler import _lock

        if (binding := _binding(data)) is None:
            return
        returned = _of_returned(data, binding) if _completed(data) else None
        with _lock(notes, blocking=True):
            for path in _mine(notes, "calling-*", binding):
                if not _is_call(data):
                    _unanswered(binding[0], data, path)
                elif path == _calling(notes, data.get("tool_use_id")):
                    path.unlink(missing_ok=True)
            # only once its end is queued: a return that could not queue it leaves the report to what follows
            if returned is not None and _ended(notes, _agent_aside(returned)).exists():
                returned.unlink(missing_ok=True)
            aside = [] if _mine(notes, "calling-*", binding) else _mine(notes, "held-*.json", binding)
        _queue_aside(notes, aside)
    except Exception:  # noqa: BLE001
        _failed("reports put aside not queued")


def release_left(data: dict[str, Any]) -> None:
    """Queue what sessions that are gone put aside: no hook of theirs will. Only this project's, for the ledger this
    session writes to."""
    from .. import config

    try:
        folders = sorted({p.parent for p in (config.state_dir() / "notes").glob("*/held-*.json")})
        if not folders or (binding := _binding(data)) is None:
            return
        for notes in folders:
            _queue_aside(notes, [p for p in _mine(notes, "held-*.json", binding)
                                 if (kept := _aside(p)) is not None and _age(kept) > LEFT])
    except Exception:  # noqa: BLE001
        _failed("reports a session left aside not queued")


def _queue_aside(notes: Path, aside: list[Path]) -> None:
    """Each is removed only when both its end and its re-run are queued: a hook stopped halfway leaves the rest to the
    next one, which does not queue again what is. One hook at a time, by a lock of its own, since enqueue takes the
    folder's."""
    if not aside:
        return
    from ..checks.verify_requests import enqueue
    from .spooler import VERIFY, _lock

    with _lock(notes, blocking=False, lane=VERIFY) as got:
        for path in aside if got else ():
            if (kept := _aside(path)) is None:
                continue
            stamp: dict[str, Any] = {"at": kept["at"], "clock": kept.get("clock")}
            done = [*(kept.get("done") or [])]
            for step, queue in (("end", lambda d: _record(d, stamp)), ("re-run", enqueue)):  # noqa: B023 - called here
                if step not in done:
                    try:
                        queue(kept["data"])
                        done.append(step)
                    except Exception:  # noqa: BLE001
                        _failed(f"{path.name}: {step} not queued")
            if len(done) == 2 or _age(kept) > GIVEN_UP:
                path.unlink(missing_ok=True)
            elif done != (kept.get("done") or []):
                session_notes.write_note(path, json.dumps({**kept, "done": done}))


def _unanswered(project: str, data: dict[str, Any], path: Path) -> None:
    """Queue that the call noted at PATH was never answered."""
    call = _read(path) or {}
    if isinstance(call.get("piece"), str) and isinstance(call.get("call"), str):
        _queue(project, [{"kind": UNANSWERED, "piece": call["piece"], "call": call["call"],
                          "session": data.get("session_id"), **now()}])
    path.unlink(missing_ok=True)


def _queue(project: str, entries: list[dict[str, Any]]) -> None:
    from . import spooler

    spool = spooler._spool_dir()
    spool.mkdir(parents=True, exist_ok=True, mode=0o700)
    for e in entries:
        spooler._write_spool(spool, {"event": EVENT, "project": project, "accepted": True, "data": e})
    spooler.start_processor(spool)


def record(data: dict[str, Any]) -> bool:
    """Queue this event for the plan when it starts or ends a piece's subagent. True when it was put aside instead, and
    with it the report's re-run. A failure is logged and goes no further: the same hook queues the re-run."""
    try:
        return _record(data)
    except Exception:  # noqa: BLE001
        _failed("plan event not queued")
        return False


def _record(data: dict[str, Any], stamp: dict[str, Any] | None = None) -> bool:
    """stamp: when it happened (now), for an end that had been put aside."""
    # nothing else is imported before the piece is known: most subagents have none
    if (found := _event(data)) is None:
        return False
    if (piece := launched_piece(found[1])) is None:
        return found[0] == ENDED and stamp is None and _hold(data)
    kind, about = found
    from .citations import agent_of, extract_text

    call = data.get("tool_use_id") if kind in (LAUNCHING, LAUNCHED) else None
    agent = agent_of(about)
    notes = session_notes.notes_dir(data.get("session_id"))
    if (call if kind == LAUNCHING else agent or call) is None or notes is None or (binding := _binding(data)) is None:
        return False
    returned = _of_returned(data, binding) if _completed(data) else None
    if agent is None and returned is not None:  # whose result this is, though it does not say so
        agent = _agent_aside(returned)
    if kind == LAUNCHED and (marker := _marker(data.get("session_id"), agent)) is not None:
        notes.mkdir(parents=True, exist_ok=True, mode=0o700)
        session_notes.write_note(marker, piece)
    entry: dict[str, Any] = {"kind": kind, "piece": piece, "agent": agent, "session": data.get("session_id")}
    if isinstance(call, str):
        entry["call"] = call
    entries = [entry]
    if _completed(data) and (agent is None or not _ended(notes, agent).exists()):  # nothing said whose end it was
        kept = _aside(returned) if returned is not None else None
        entries = [{**entry, "kind": ENDED, **({"at": kept["at"], "clock": kept.get("clock")} if kept else now())},
                   entry]
    for e in entries:
        if "at" not in e:
            e.update(stamp or now())
        if e["kind"] == ENDED:
            from ..checks.verify_requests import reported_ref  # as the re-run reads it: `DONE`, `commit:`, one sha

            e["commit"] = reported_ref(extract_text(data).strip())
    if kind == LAUNCHING:
        notes.mkdir(parents=True, exist_ok=True, mode=0o700)
        session_notes.write_note(_calling(notes, call), json.dumps({
            "piece": piece, "call": call, "project": binding[0], "spool": binding[1]}))
    _queue(binding[0], entries)
    if agent is not None and any(e["kind"] == ENDED for e in entries):  # after: an end not queued is left to the return
        notes.mkdir(parents=True, exist_ok=True, mode=0o700)
        session_notes.write_note(_ended(notes, agent), "")
    return False
