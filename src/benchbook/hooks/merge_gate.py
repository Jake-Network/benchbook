"""PreToolUse(Bash) in Claude Code: a lead's `git merge` or `git cherry-pick` of a commit whose automatic re-run has not
reported waits for the verdict, and one the verdict does not clear is held once (docs/code.md, "In a swarm").

The boundary pilot (2026-11-25): arm F's lead merged all four pieces before their verdicts, three of them before the
verdict existed; a re-run took 12-13 s. verify_requests.enqueue marks a reported commit pending in the session's notes
directory (pending/<sha>.json, with the names its verdict note can have); this hook, run only for `git merge` and
`git cherry-pick` commands (the manifest's two `if`s: a lead that integrates pieces by cherry-picking them onto an
integration branch merges nothing), waits up to WAIT seconds for that note. A verdict that passed cleanly lets the
command go ahead and is handed to the lead with it; any other verdict, or none in time, denies the call once with the
reason. The next merge or cherry-pick of the same commit goes through: the lead decides, and a person can always merge.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

from . import session_notes

PENDING = "pending"
WAIT = 30.0  # seconds a merge waits for its verdict; the manifest's timeout is above it
POLL = 0.25
CONTROL = {"&&", "||", ";", "|", "&", "(", ")", ";;", "|&", "\n"}
# -S and --gpg-sign take optional keys in the same argument, so they never consume the next token.
VALUE_OPTIONS = {"-m", "-F", "-s", "-X", "--message", "--file", "--strategy", "--strategy-option", "--into-name",
                 "--cleanup"}
# cherry-pick's -s is --signoff and takes nothing; -m is the mainline parent number.
CHERRY_PICK_VALUE_OPTIONS = {"-m", "--mainline", "-X", "--strategy", "--strategy-option", "--cleanup"}
SUBCOMMANDS = {"merge": VALUE_OPTIONS, "cherry-pick": CHERRY_PICK_VALUE_OPTIONS}
STOPPING = {"--abort", "--continue", "--quit", "--skip"}
_CLEAN_VERDICT = re.compile(
    r"benchbook: \S+ [0-9a-f]{7}: re-run passed \(\d+ checks, \d+\.\d+s\), tests not weakened, checked: .+"
)


def pending_dir(notes: Path) -> Path:
    return notes / PENDING


def mark(notes: Path, commit: str, piece: str, verdicts: list[str], reporter: str | None = None) -> None:
    """Record the latest report's verdict names; duplicate hook events keep its original wait and hold state.

    Called under the notes lock. A report-specific environment failure belongs only to that report.
    """
    path = pending_dir(notes) / f"{commit}.json"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    if isinstance(old, dict) and old.get("verdicts") == verdicts:
        if reporter is None or old.get("reporter") == reporter:
            return
        rec = {**old, "reporter": reporter}
    else:
        rec = {"piece": piece, "commit": commit, "verdicts": verdicts, "since": time.time(),
               "reporter": reporter}
    session_notes.write_note(path, json.dumps(rec))


def _control(token: str) -> bool:
    """An operator token: shlex with punctuation_chars joins neighbours (`);`, `>&`), so any run of them counts."""
    return token in CONTROL or (token != "" and all(c in "();<>|&\n" for c in token))


def merge_targets(command: str) -> list[tuple[str | None, str]]:
    """(directory or None, ref) of every `git merge <ref>` and `git cherry-pick <ref>` in a shell command; none for
    --abort and the like. The directory is where the ref resolves: a `cd` before it in the command (Claude Code's
    `if` matches the subcommands after && too) joined with `git -C`. Best effort, like the manifest's `if`: one the
    parser misses is not held, and neither is a range (`a..b`), which names no single commit."""
    return [(where, ref) for where, ref, _ in _targets(command)]


def _targets(command: str) -> list[tuple[str | None, str, str]]:
    """merge_targets with the subcommand of each: (directory or None, ref, "merge" or "cherry-pick").

    A `cd` can fail (`cd missing || git merge a` merges where the command started), so after one the ref is looked
    up both where it moved to and where it was; a ref the gate holds in either is held. Newlines separate commands as
    `;` does, and a backslash-newline continues the line."""
    try:
        lex = shlex.shlex(command.replace("\\\n", ""), posix=True, punctuation_chars="();<>|&\n")
        lex.whitespace = " \t\r"
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        return []
    out: list[tuple[str | None, str, str]] = []
    heres: list[str | None] = [None]  # where the command may be by now; None: the event's cwd
    outer: list[list[str | None]] = []  # the directories outside each open subshell
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if _control(t):
            for c in t:
                if c == "(":
                    outer.append(heres)
                elif c == ")" and outer:
                    heres = outer.pop()
        elif t == "cd" and (i == 0 or _control(tokens[i - 1])):
            k = i + 1
            while k < len(tokens) and not _control(tokens[k]) and tokens[k].startswith("-") and tokens[k] != "-":
                k += 1  # -L, -P, -e, -@; -- ends the options
                if tokens[k - 1] == "--":
                    break
            arg = tokens[k] if k < len(tokens) and not _control(tokens[k]) else "~"
            if arg != "-":  # cd - goes back to a directory this parser does not track
                moved = [os.path.join(h or "", os.path.expanduser(arg)) for h in heres]
                heres = list(dict.fromkeys([*moved, *heres]))
        if os.path.basename(t) != "git":
            i += 1
            continue
        j, wheres = i + 1, heres
        while j < len(tokens) and tokens[j].startswith("-") and not _control(tokens[j]):
            if tokens[j] in ("-C", "-c") and j + 1 < len(tokens):
                if tokens[j] == "-C":
                    wheres = [os.path.join(w or "", tokens[j + 1]) for w in wheres]
                j += 2
            else:
                j += 1
        if j >= len(tokens) or tokens[j] not in SUBCOMMANDS:
            i = j
            continue
        verb, values = tokens[j], SUBCOMMANDS[tokens[j]]
        refs: list[str] = []
        stop = False
        j += 1
        while j < len(tokens) and not _control(tokens[j]):
            t = tokens[j]
            if t in STOPPING:
                stop = True
            elif t in values:
                j += 1
            elif not t.startswith("-"):
                refs.append(t)
            j += 1
        if not stop:
            out += [(w, r, verb) for r in refs for w in wheres]
        i = j
    return out


def _resolve(repo: Path, ref: str) -> str | None:
    try:
        p = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", "--end-of-options",
                            f"{ref}^{{commit}}"], capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    sha = p.stdout.strip()
    return sha if p.returncode == 0 and len(sha) == 40 else None


def _verdict(notes: Path, names: list[str]) -> tuple[str, bool] | None:
    """(verdict line, whether it was still waiting in notes/) of the first verdict note that exists."""
    for name in names:
        for path, waiting in ((notes / name, True), (notes / session_notes.DELIVERED / name, False)):
            try:
                return path.read_text(encoding="utf-8").strip(), waiting
            except OSError:
                continue
    return None


def _take(notes: Path, name_list: list[str]) -> None:
    """Move a verdict note this hook hands over into delivered/, so the next tool result does not repeat it."""
    for name in name_list:
        if (notes / name).is_file():
            (notes / session_notes.DELIVERED).mkdir(exist_ok=True)
            try:
                os.replace(notes / name, notes / session_notes.DELIVERED / name)
            except OSError:
                pass


def clean(line: str) -> bool:
    return _CLEAN_VERDICT.fullmatch(line) is not None


def _wait_for_verdict(
    notes: Path, path: Path, deadline: float,
) -> tuple[dict[str, Any], tuple[str, bool] | None] | None:
    """Read the current report at every poll, consuming its marker under the same lock as a new report."""
    from .spooler import _lock

    while True:
        with _lock(notes, blocking=True):
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            if not isinstance(rec, dict):
                return None
            if rec.get("held"):
                path.unlink(missing_ok=True)
                return None

            names = [n for n in rec.get("verdicts") or [] if isinstance(n, str) and "/" not in n]
            if found := _verdict(notes, names):
                _take(notes, names)
                path.unlink(missing_ok=True)
                return rec, found
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                rec["held"] = True
                session_notes.write_note(path, json.dumps(rec))
                return rec, None
        time.sleep(min(POLL, remaining))


_VERBS = {"merge": ("Merge", "Merging"), "cherry-pick": ("Cherry-pick", "Cherry-picking")}


def decide(data: dict[str, Any], wait: float = WAIT) -> dict[str, Any] | None:
    """The hook's answer for one PreToolUse(Bash) input: None (no opinion), additionalContext, or a deny."""
    if not session_notes.for_lead(data) or data.get("tool_name") not in (None, "Bash"):
        return None
    notes = session_notes.notes_dir(data.get("session_id"))
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if notes is None or not isinstance(command, str) or not pending_dir(notes).is_dir():
        return None
    cwd = Path(data["cwd"]) if isinstance(data.get("cwd"), str) else Path.cwd()
    given: list[str] = []  # clean verdicts taken from notes/: a deny below carries them, or they are lost

    def held(reason: str) -> dict[str, Any]:
        return _deny("\n".join([*given, reason]))

    deadline = time.monotonic() + wait
    for where, ref, verb in _targets(command):
        commit = _resolve(cwd / where if where else cwd, ref)
        path = pending_dir(notes) / f"{commit}.json" if commit else None
        if path is None or not path.is_file():
            continue
        if (current := _wait_for_verdict(notes, path, deadline)) is None:
            continue
        rec, found = current
        piece = str(rec.get("piece") or ref)
        if found is None:
            since = int(time.time() - float(rec.get("since") or time.time()))
            return held(f"benchbook: held this {verb} once: the re-run of {piece} at "
                         f"{commit[:7] if commit else ref} has not reported ({since} s since its report, {wait:g} s "
                         f"waited here; a failed run is retried, which takes longer). {_VERBS[verb][0]} after its "
                         f"verdict line; if none comes, {_verify(piece, commit, rec)} re-runs it and decides. "
                         f"{_VERBS[verb][1]} again goes through without waiting.")
        line, waiting = found
        if not clean(line):
            return held(f"{line}\nbenchbook: held this {verb} once: {next_step(line, piece, commit, rec)} Or "
                         f"{verb} again to go ahead anyway.")
        if waiting:
            given.append(line)
    if given:
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "\n".join(given)}}
    return None


_CLAIM = re.compile(r"\((c:[0-9a-f]+)")
_FAILED_RUN = re.compile(r"failed run (e:[0-9a-f]+)")
_RUNS = re.compile(r"runs (e:[0-9a-f]+), (e:[0-9a-f]+)")
_FINAL = re.compile(r"; the claim is (retracted|refuted)\b")


def _verify(piece: str, commit: str | None, rec: dict[str, Any]) -> str:
    reporter = rec.get("reporter")
    by = f" --reported-by {shlex.quote(reporter)}" if isinstance(reporter, str) and reporter else ""
    return f"`benchbook --agent lead check verify {shlex.quote(piece)} {commit or '<sha>'}{by}`"


def _invalidate(run: str) -> str:
    return f"`benchbook --agent lead decide {run} invalidated --oracle <environment|human> --rationale \"...\"`"


# The gate knows only that a failure may not be the piece's; the lead knows why, and the oracle records it.
_ORACLE = ("Pick the oracle by the cause: environment when the run's environment spoiled it (the machine, the "
           "network), human for anything else (a flaky test, a broken check).")


def next_step(line: str, piece: str, commit: str | None, rec: dict[str, Any]) -> str:
    """What the lead can do about a verdict that is not clean, with the commands to run. In the third boundary
    pilot the message offered only a person's decision; the lead ran check verify without --reported-by, which
    recorded a pass and decided nothing."""
    claim = m[1] if (m := _CLAIM.search(line)) else "<claim>"
    person = (f"a person decides (`benchbook decide {claim} verified|refuted --oracle human --as human --evidence "
              "<attempt ids> --rationale \"...\"`; `benchbook get " + claim + "` lists the attempts)")
    if "tests weakened or check declarations changed" in line:
        return f"a test or [checks] changed, so a re-run cannot verify it; {person}."
    if "the claim was already verified" in line:  # verified is final: neither verified nor refuted can follow
        return ("another report, or a run that did not know this report's start, verified the claim, and verified is "
                "final: if the commit is not the work the claim reports, a person retracts it (`benchbook decide "
                f"{claim} retracted --oracle human --as human --rationale \"...\"`).")
    if final := _FINAL.search(line):  # neither a re-run nor verified|refuted can change it
        return (f"the claim of this report is {final[1]}, which is final: the implementer fixes it and reports a new "
                "commit.")
    if "then passed on a retry" in line and (failed := _FAILED_RUN.search(line)):
        return (f"the runs disagree. If the failure is not the piece's (a flaky test, the machine), invalidate the "
                f"failed run and re-run it yourself, which decides: {_invalidate(failed[1])}, then "
                f"{_verify(piece, commit, rec)}. {_ORACLE} Otherwise {person}.")
    if "with a different failure" in line and (runs := _RUNS.search(line)):
        return (f"the two runs failed on different tests. If neither failure is the piece's, invalidate both "
                f"({_invalidate(runs[1])} and {_invalidate(runs[2])}) and re-run it yourself: "
                f"{_verify(piece, commit, rec)}. {_ORACLE} Otherwise the implementer fixes it and reports a new "
                f"commit, or {person}.")
    if "again on a retry" in line:
        return f"it failed twice the same way: the implementer fixes it and reports a new commit, or {person}."
    if "re-run failed" in line:
        return (f"the implementer fixes it and reports a new commit. If the failure is not the piece's, invalidate "
                f"the failed run and re-run it yourself: {_invalidate('<failed run>')}, then "
                f"{_verify(piece, commit, rec)}. {_ORACLE} Or {person}.")
    if "needs review" in line or "attempts disagree" in line:
        return f"{person}."
    return f"re-run it yourself, which decides: {_verify(piece, commit, rec)}; or {person}."


def _deny(reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}
