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
(release).

The hook only queues; the spool's processor finds the card (plan.record_event), so no hook waits for the ledger. An
entry that fails is tried again after later ones, so each says when its hook ran (`at`, _now): the plan goes by that."""
from __future__ import annotations

import json
from itertools import islice
from pathlib import Path
from typing import Any

from . import session_notes

EVENT = "plan-event"
LAUNCHING, LAUNCHED, RESUMED, ENDED = "launching", "launched", "resumed", "ended"
FIRST_ROWS = 20  # of a transcript, within which its prompt is
CLOCK = "clock"  # in the session's notes folder: the last `at`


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


def _now(notes: Path) -> int:
    """The time in ns, always later than the last one this session was given: a wall clock can step back."""
    import time

    from .spooler import _lock

    notes.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _lock(notes, blocking=True):
        clock = notes / CLOCK
        try:
            last = int(clock.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            last = 0
        now = max(time.time_ns(), last + 1)
        session_notes.write_note(clock, str(now))
    return now


def _hold(data: dict[str, Any]) -> bool:
    """Put a subagent's end aside when nothing says yet which piece it was for and it may be that of an open call."""
    from .citations import _AGENT_ID, _agent_transcripts

    notes, agent = session_notes.notes_dir(data.get("session_id")), data.get("agent_id")
    if notes is None or not isinstance(agent, str) or not _AGENT_ID.fullmatch(agent) or not any(
            notes.glob("calling-*")) or any(_first_message(p) is not None for p in _agent_transcripts(data)):
        return False
    from .spooler import _lock

    at = _now(notes)
    with _lock(notes, blocking=True):  # release removes the call and reads what is aside under the same lock
        if not any(notes.glob("calling-*")):
            return False
        session_notes.write_note(_held(notes, agent), json.dumps({"at": at, "data": data}))
    return True


def _take(path: Path) -> tuple[dict[str, Any], int] | None:
    """A report put aside and when it came; None when another hook has taken it."""
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
        return kept["data"], int(kept["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _take_returned(data: dict[str, Any]) -> int | None:
    """When the subagent whose call has just returned ended, if its end was put aside. The return says all it did, so it
    is not kept."""
    from .citations import agent_of, extract_text

    notes = session_notes.notes_dir(data.get("session_id"))
    aside = list(notes.glob("held-*.json")) if notes is not None else []
    if notes is None or not aside:
        return None
    if (agent := agent_of(data)) is not None:
        kept = _take(_held(notes, agent))
        return kept[1] if kept is not None else None
    for path in aside:  # a result without its agent's id: by what it says
        try:
            same = extract_text(json.loads(path.read_text(encoding="utf-8"))["data"]) == extract_text(data)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if same and (kept := _take(path)) is not None:
            return kept[1]
    return None


def release(data: dict[str, Any]) -> None:
    """A call has returned, or the lead has a new prompt and none is open: queue what was put aside for want of its
    piece, once no call of a planned one is open."""
    try:
        notes = session_notes.notes_dir(data.get("session_id"))
        if notes is None or data.get("agent_id") or not any(notes.glob("calling-*")) and not any(
                notes.glob("held-*.json")):
            return
        from .spooler import _lock

        with _lock(notes, blocking=True):
            for path in [_calling(notes, data.get("tool_use_id"))] if _is_call(data) else notes.glob("calling-*"):
                path.unlink(missing_ok=True)
            aside = [] if any(notes.glob("calling-*")) else sorted(notes.glob("held-*.json"))
        for path in aside:
            if (kept := _take(path)) is not None:
                from ..checks.verify_requests import enqueue

                record(kept[0], at=kept[1])
                enqueue(kept[0])
    except Exception:  # noqa: BLE001
        import traceback

        from .spooler import log

        log("reports put aside not queued: " + traceback.format_exc())


def record(data: dict[str, Any], at: int | None = None) -> bool:
    """Queue this event for the plan when it starts or ends a piece's subagent. True when it was put aside instead, and
    with it the report's re-run. at: when it happened, for one that had been. A failure is logged and goes no further:
    the same hook queues the re-run."""
    try:
        # nothing else is imported before the piece is known: most subagents have none
        if (found := _event(data)) is None:
            return False
        completed = found[0] == LAUNCHED and data["tool_response"].get("status") == "completed"
        ended_at = _take_returned(data) if completed else None
        if (piece := launched_piece(found[1])) is None:
            return found[0] == ENDED and at is None and _hold(data)
        kind, about = found
        from . import spooler
        from .boundary import where
        from .citations import agent_of, extract_text

        call = data.get("tool_use_id") if kind in (LAUNCHING, LAUNCHED) else None
        agent = agent_of(about)
        notes = session_notes.notes_dir(data.get("session_id"))
        if (call if kind == LAUNCHING else agent or call) is None or notes is None or (w := where(data)) is None:
            return False
        if kind == LAUNCHED and (marker := _marker(data.get("session_id"), agent)) is not None:
            notes.mkdir(parents=True, exist_ok=True, mode=0o700)
            session_notes.write_note(marker, piece)
        entry: dict[str, Any] = {"kind": kind, "piece": piece, "agent": agent, "session": data.get("session_id")}
        if isinstance(call, str):
            entry["call"] = call
        entries = [entry]
        if completed and (agent is None or not _ended(notes, agent).exists()):  # its SubagentStop could not say whose
            entries = [{**entry, "kind": ENDED, "at": ended_at or _now(notes)}, entry]
        for e in entries:
            e.setdefault("at", at or _now(notes))
            if e["kind"] == ENDED:
                from ..checks.verify_requests import reported_ref  # as the re-run reads it: `DONE`, `commit:`, one sha

                e["commit"] = reported_ref(extract_text(data).strip())
                if agent is not None:
                    session_notes.write_note(_ended(notes, agent), "")
        if kind == LAUNCHING:
            session_notes.write_note(_calling(notes, call), piece)
        spool = spooler._spool_dir()
        spool.mkdir(parents=True, exist_ok=True, mode=0o700)
        for e in entries:
            spooler._write_spool(spool, {"event": EVENT, "project": w.project, "accepted": True, "data": e})
        spooler.start_processor(spool)
    except Exception:  # noqa: BLE001
        import traceback

        from .spooler import log

        log("plan event not queued: " + traceback.format_exc())
    return False
