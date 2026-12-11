"""What a subagent's report and its transcript say: the report's text, and whether the run cited a record it wrote
itself (an experiment or claim id that a benchbook write of this run returned). A run that did is not captured again."""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .. import config

MAX_TRANSCRIPT = 20_000_000
# Transcript timestamps come from the client clock, created_at from the database clock.
CLOCK_SKEW = timedelta(minutes=2)
CITABLE = {"e": "experiments", "c": "claims"}
# Transcripts written before the rename (and sessions still running the old plugin) name the tools, the command and
# the agent variable with the old prefix; a worker that cited its own record there must still count as having cited.
WRITE_TOOLS = {"benchbook_record_experiment": "e", "benchbook_propose_claim": "c",
               "assay_record_experiment": "e", "assay_propose_claim": "c"}
CLI_WRITES = {("exp", "record"): "e", ("exp", "run"): "e", ("claim", "add"): "c"}
COMMANDS = (config.NAME, config.LEGACY_NAME)
AGENT_ASSIGNMENTS = (config.ENV_PREFIX + "AGENT=", config.LEGACY_ENV_PREFIX + "AGENT=")
# Claude Code's file-changing tools whose input field naming the file is documented, always absolute
# (docs/harnesses.md, "Claude Code: where a subagent worked")
EDIT_TOOLS = {"Edit": "file_path", "Write": "file_path"}


def extract_text(data: dict[str, Any]) -> str:
    if isinstance(data.get("last_assistant_message"), str):
        return str(data["last_assistant_message"])
    tool = data.get("tool_name")
    if tool == "SubagentHandback":
        ti = data.get("tool_input")
        return str(ti.get("message") or "") if isinstance(ti, dict) else ""
    if tool in ("Agent", "Task"):
        return _flatten(data.get("tool_response"))
    return ""


def _flatten(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return "\n".join(t for t in (_flatten(x) for x in v) if t)
    if isinstance(v, dict):
        if v.get("type") == "text" and isinstance(v.get("text"), str):
            return str(v["text"])
        for k in ("content", "result", "text", "message"):
            if k in v:
                return _flatten(v[k])
    return ""


# ---------------------------------------------------------------------- what this run recorded


def _ts(v: Any) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        t = datetime.fromisoformat(v)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _transcript_lines(path: Path) -> Iterator[dict[str, Any]]:
    try:
        if not path.is_file() or path.stat().st_size > MAX_TRANSCRIPT:
            return
        with path.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    yield row
    except OSError:
        return


def _blocks(row: dict[str, Any]) -> list[dict[str, Any]]:
    msg = row.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _write_tool(block: dict[str, Any]) -> tuple[str, str | None, bool, bool] | None:
    """Identify calls that return the ID of a newly created experiment or claim: (id prefix, author, MCP, exp run).
    An exp run's output is mostly its evaluation command's, so its receipt is read by _exp_run_receipt alone."""
    import shlex

    inp = block.get("input")
    name = str(block.get("name", ""))
    if not isinstance(inp, dict):
        return None
    tool = name.rsplit("__", 1)[-1] if name.startswith("mcp__") else name
    if tool in WRITE_TOOLS:
        author = inp.get("agent")
        if isinstance(author, str) and author.strip():
            return WRITE_TOOLS[tool], author.strip(), True, False
    shell = inp.get("command")
    if name != "Bash" or not isinstance(shell, str) or "\n" in shell:
        return None
    try:
        lexer = shlex.shlex(shell, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        command = list(lexer)
    except ValueError:
        return None
    # One leading "cd DIR &&" and one trailing "2>&1" leave the output the benchbook command's own (REPL-mode workers
    # ran every exp run from cd '<dir>' &&). Anything else (a pipe, ";", a second "&&", a redirect) can add or
    # replace output after the benchbook call, so such a line is not read as a receipt.
    if len(command) >= 3 and command[0] == "cd" and command[2] == "&&" and not _punct(command[1]):
        command = command[3:]
    if command[-3:] == ["2", ">&", "1"]:
        command = command[:-3]
    if any(_punct(part) for part in command if part):
        return None
    args = iter(command)
    cmd = next(args, "")
    author = None
    while "=" in cmd and cmd.split("=", 1)[0].isidentifier():
        if cmd.startswith(AGENT_ASSIGNMENTS):
            author = cmd.split("=", 1)[1]
        cmd = next(args, "")
    if Path(cmd).name == "uv" and next(args, "") == "run":
        cmd = next(args, "")
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", Path(cmd).name) and next(args, "") == "-m":
        if next(args, "") in tuple(m for c in COMMANDS for m in (c, c + ".cli")):
            cmd = config.NAME
    if Path(cmd).name not in COMMANDS:
        return None
    positional: list[str] = []
    for arg in args:
        if arg == "--":
            break  # exp run's evaluation command: its own --agent is not benchbook's
        if arg in ("--agent", "--project"):
            value = next(args, "")
            if arg == "--agent":
                author = value
        elif arg.startswith("--agent="):
            author = arg.split("=", 1)[1]
        elif arg != "--json" and not arg.startswith("--project=") and len(positional) < 2:
            positional.append(arg)
    prefix = CLI_WRITES.get((positional[0], positional[1])) if len(positional) == 2 else None
    return (prefix, author, False, positional == ["exp", "run"]) if prefix else None


def _punct(token: str) -> bool:
    return all(c in "();<>|&" for c in token)


def _result_text(row: dict[str, Any], block: dict[str, Any]) -> str:
    """The text of a tool result. A tool call made inside a Claude Code REPL-mode script is a pair of isVirtual rows
    whose tool_result content is empty; its output is only in the row's toolUseResult: a string for an MCP tool, an
    object with stdout and stderr for Bash, whose stdout holds the command's output, its stderr merged in
    (docs/harnesses.md, "Claude Code: REPL mode transcripts"). A failed call has its error text in content."""
    text = _flatten(block.get("content")).strip()
    if text:
        return text
    result = row.get("toolUseResult")
    if isinstance(result, str):
        return result.strip()
    if isinstance(result, dict):  # stdout: the command's stderr is merged into it; stderr is the shell tool's own
        return result["stdout"].strip() if isinstance(result.get("stdout"), str) else ""
    return ""


def _receipt(text: str, prefix: str, is_mcp: bool, exp_run: bool = False) -> str | None:
    """Accept a new ID from a write response. A duplicate response refers to an already existing record: its id
    is that record (claims) or missing (a refused experiment). A repeat recorded in notify mode is new: its id
    differs from duplicate_of.

    A Bash write's receipt is the last receipt-shaped line of its output. Who wrote the output is settled by the
    command line (_write_tool: one benchbook command, after at most one cd), not by the text, so lines that are not
    receipts are benchbook's own notes or cd's (a warning, a notice, the directory cd prints under CDPATH; a REPL-mode
    shell merges stderr into stdout) and are passed over. Stripping each kind of line in turn missed the next one.
    Not for exp run (exp_run), whose output before benchbook's last line is the evaluation command's: only that line
    counts there (_exp_run_receipt)."""
    if exp_run:
        return _receipt_of(_exp_run_receipt(text), prefix)
    if is_mcp:
        try:
            return _receipt_of(json.loads(text), prefix)
        except ValueError:
            return None
    try:
        return _receipt_of(json.loads(text), prefix)  # the whole output is one JSON document (--json, or indented)
    except ValueError:
        pass
    if (run := _exp_run_receipt(text)) is not None:
        return _receipt_of(run, prefix)
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                return _receipt_of(obj, prefix)
        elif prefix == "e" and (m := _EXP_RECORD.fullmatch(line)):
            return _receipt_of({"id": m[1]}, prefix)
        elif prefix != "e" and line.startswith(prefix + ":"):
            return _receipt_of({"id": line}, prefix)
    return None


_EXP_RECORD = re.compile(r"(e:[0-9a-f]{8}) (?:improved|no_change|worse|failed|unscored)(?:  ★ new best)?")


def _receipt_of(result: Any, prefix: str) -> str | None:
    from ..core.ids import SHORT_ID_RE

    if not isinstance(result, dict):
        return None
    ref, dup = result.get("id"), result.get("duplicate_of")
    if result.get("ok") is False or (dup is not None and (ref is None or ref == dup)):
        return None
    if isinstance(ref, str) and ref.startswith(prefix + ":") and SHORT_ID_RE.fullmatch(ref):
        return ref
    return None


def _exp_run_receipt(text: str) -> dict[str, Any] | None:
    """`benchbook exp run` prints its receipt after the command's own output (and Claude Code may append stderr):
    the last line that starts with "benchbook: ", or with --json the last JSON line that has "ran". An error of exp run
    itself after the run (`error: ...`, or --json's {"ok": false, "error": ...}) means no receipt: the lines before it
    are the evaluation command's."""
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("error: "):
            return {"ok": False}
        if m := re.match(r"benchbook: recorded (e:[0-9a-f]{8}) ", line):
            return {"id": m[1]}
        if line.startswith("benchbook: "):
            return {"ok": False}  # not run, or not recorded
        if line.startswith("{"):
            try:
                result = json.loads(line)
            except ValueError:
                continue
            if isinstance(result, dict) and ("ran" in result or "error" in result):
                return result if "ran" in result else {"ok": False}
    return None


def _run_receipts(data: dict[str, Any], fired_at: datetime) -> tuple[datetime | None, dict[str, str | None]]:
    """Read the run start and successful writing tool receipts from this subagent's own transcript."""
    start, receipts, _ = scan_transcript(data, fired_at)
    return start, receipts


def _edit_target(block: dict[str, Any]) -> str | None:
    inp = block.get("input")
    key = EDIT_TOOLS.get(str(block.get("name", "")))
    path = inp.get(key) if key and isinstance(inp, dict) else None
    return path if isinstance(path, str) and path else None


def scan_transcript(data: dict[str, Any], fired_at: datetime) -> tuple[
        datetime | None, dict[str, str | None], tuple[str, ...]]:
    """One read of this subagent's own transcript: the run start and the receipts of its successful benchbook writes
    (_run_receipts), and the files its successful Edit and Write calls changed, which tell
    where the subagent worked (hooks.subagent._capture_findings)."""
    edited: dict[str, None] = {}
    for path in _agent_transcripts(data):
        start: datetime | None = None
        calls: dict[str, tuple[str, str | None, bool, bool]] = {}
        edits: dict[str, str] = {}
        receipts: dict[str, str | None] = {}
        for row in _transcript_lines(path):
            t = _ts(row.get("timestamp"))
            if t is None or t > fired_at + CLOCK_SKEW:
                continue
            if start is None or t < start:
                start = t
            for b in _blocks(row):
                if b.get("type") == "tool_use" and isinstance(b.get("id"), str):
                    if write := _write_tool(b):
                        calls[b["id"]] = write
                    elif target := _edit_target(b):
                        edits[b["id"]] = target
                elif b.get("type") == "tool_result":
                    tool_id = b.get("tool_use_id")
                    if not isinstance(tool_id, str):
                        continue
                    if (call := calls.pop(tool_id, None)) and not b.get("is_error"):
                        prefix, author, is_mcp, exp_run = call
                        if ref := _receipt(_result_text(row, b), prefix, is_mcp, exp_run):
                            receipts[ref] = author
                    elif (target := edits.pop(tool_id, None)) and not b.get("is_error"):
                        edited[target] = None
        if receipts:
            return start, receipts, tuple(edited)
    return None, {}, tuple(edited)


def _agent_transcripts(data: dict[str, Any]) -> list[Path]:
    """Where this subagent's own transcript can be: SubagentStop's agent_transcript_path, or the lead transcript's
    subagents folder by agent_id."""
    candidates: list[Path] = []
    if data.get("agent_transcript_path"):
        candidates.append(Path(str(data["agent_transcript_path"])))
    if data.get("transcript_path") and data.get("agent_id"):
        tp = Path(str(data["transcript_path"]))
        candidates.append(tp.with_suffix("") / "subagents" / f"agent-{data['agent_id']}.jsonl")
    return candidates


_AGENT_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


def agent_of(data: dict[str, Any]) -> str | None:
    """The id of the subagent whose report this is: SubagentStop's agent_id, or for the foreground PostToolUse:Agent,
    whose agent_id would be the caller's, tool_response.agentId (docs/harnesses.md, "Claude Code: whose report it
    is"). None when the input names none."""
    if data.get("hook_event_name") == "SubagentStop":
        value = data.get("agent_id")
    else:
        response = data.get("tool_response")
        value = response.get("agentId") if isinstance(response, dict) else None
    return value if isinstance(value, str) and _AGENT_ID.fullmatch(value) else None


def run_start(data: dict[str, Any]) -> datetime | None:
    """When this subagent's run started: the earliest timestamp of its transcript up to now (as scan_transcript reads
    it: a row stamped during a clock step is not the start), None without a readable one. A commit older than that
    is no work of this run (checks.verify._not_new). PostToolUse:Agent names the subagent only in tool_response, so
    its transcript is found in the lead transcript's subagents folder by that id."""
    limit = datetime.now(UTC) + CLOCK_SKEW
    if data.get("hook_event_name") != "SubagentStop" and (agent := agent_of(data)) is not None:
        data = {"transcript_path": data.get("transcript_path"), "agent_id": agent}
    for path in _agent_transcripts(data):
        times = [t for row in _transcript_lines(path) if (t := _ts(row.get("timestamp"))) is not None and t <= limit]
        if times:
            return min(times)
    return None


def _cites_own_record(lg: Any, text: str, data: dict[str, Any], fired_at: datetime) -> bool:
    from ..core.ids import SHORT_ID_RE
    from ..errors import BenchbookError

    cited = [(pfx, f"{pfx}:{body}") for pfx, body in SHORT_ID_RE.findall(text) if pfx in CITABLE]
    if not cited:
        return False
    start, receipts = _run_receipts(data, fired_at)
    if start is None:
        return False
    for pfx, ref in cited:
        if ref not in receipts:
            continue
        try:
            _, rid = lg.resolve(ref)
        except BenchbookError:
            continue
        rows = lg.sql_internal(f"SELECT author, created_at FROM benchbook.{CITABLE[pfx]} WHERE id = %s", (rid,))
        if not rows:
            continue
        author, created = rows[0]["author"], rows[0]["created_at"]
        expected_author = receipts[ref]
        if (author != "hook" and (not expected_author or author == expected_author)
                and start - CLOCK_SKEW <= created <= fired_at + CLOCK_SKEW):
            return True
    return False
