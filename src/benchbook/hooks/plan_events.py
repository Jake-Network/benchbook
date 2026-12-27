"""When a subagent of a planned piece starts and ends (code/plan.py), from the lead's hooks in Claude Code.

A subagent is a piece's when its prompt has the line `piece: <name>`. The hook reads that line where the event has it:
tool_input.prompt when the lead calls for one, the first message of the subagent's transcript when it ends or is
resumed.
A foreground subagent's SubagentStop comes before the PostToolUse that names its launch, so an end cannot rely on
anything the launch left behind. Without the line nothing is queued. The prompt itself is never stored.

A foreground subagent's PostToolUse comes only when it has ended, so a session cut off before then would leave no trace
of the launch. PreToolUse queues the call itself (`launching`, with its tool_use_id: the subagent has no id yet) and the
launch names the same call.

The hook only queues; the spool's processor finds the card (plan.record_event), so no hook waits for the ledger."""
from __future__ import annotations

import json
from itertools import islice
from pathlib import Path
from typing import Any

from . import session_notes

EVENT = "plan-event"
LAUNCHING, LAUNCHED, RESUMED, ENDED = "launching", "launched", "resumed", "ended"
FIRST_ROWS = 20  # of a transcript, within which its prompt is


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


def record(data: dict[str, Any]) -> None:
    """Queue this event for the plan when it starts or ends a piece's subagent. A failure is logged and goes no
    further: the same hook queues the report's re-run."""
    try:
        # nothing else is imported before the piece is known: most subagents have none
        if (found := _event(data)) is None or (piece := launched_piece(found[1])) is None:
            return
        kind, about = found
        from . import spooler
        from .boundary import where
        from .citations import agent_of, extract_text

        call = data.get("tool_use_id") if kind in (LAUNCHING, LAUNCHED) else None
        agent = agent_of(about)
        if (call if kind == LAUNCHING else agent) is None or (w := where(data)) is None:
            return
        if kind == LAUNCHED and (marker := _marker(data.get("session_id"), agent)) is not None:
            marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            session_notes.write_note(marker, piece)
        entry: dict[str, Any] = {"kind": kind, "piece": piece, "agent": agent, "session": data.get("session_id")}
        if isinstance(call, str):
            entry["call"] = call
        if kind == ENDED:
            from ..checks.verify_requests import reported_ref  # what the re-run reads: `DONE`, `commit:` or one sha

            entry["commit"] = reported_ref(extract_text(data).strip())
        spool = spooler._spool_dir()
        spool.mkdir(parents=True, exist_ok=True, mode=0o700)
        spooler._write_spool(spool, {"event": EVENT, "project": w.project, "accepted": True, "data": entry})
        spooler.start_processor(spool)
    except Exception:  # noqa: BLE001
        import traceback

        from .spooler import log

        log("plan event not queued: " + traceback.format_exc())
