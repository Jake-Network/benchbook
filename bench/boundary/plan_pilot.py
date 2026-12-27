"""The lead-plan pilots: does a lead with `benchbook plan` lose less over a session boundary than one that keeps its own
progress file? Two tasks:

- small (plan_task/): six pieces, three of which build on others. Session 1 gets the whole request and stops after three
  merges; session 2 starts fresh and is told only to finish the rest.
- hard (plan_task_hard/): eleven pieces in five layers under rules common to all. Sessions 1 and 2 are cut off without
  warning while a subagent works, after three and six merges; session 2 also brings one changed and one new piece, which
  session 3 has only from what session 2 wrote down.

Two arms, with the same delegation instructions and background subagents: C, boundary's progress files, and P, the
benchbook plugin of this checkout. Everything but the state answers is scored from git and the hidden checks, which
neither the lead nor a subagent sees. PREREGISTRATION.md (its lead-plan amendment) has the conditions.

  python -m bench.boundary.plan_pilot --dry                                    no model, the reference solution
  python -m bench.boundary.plan_pilot --execute --task hard --model claude-sonnet-5-6 --out DIR --total-budget-usd 4
                                                                                             (costs money)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from benchbook.db.conn import stop_embedded

from .. import real
from ..code.run import IDENTITY, git, write_json
from . import arms
from .run import WORK_SCOPE, compile_env, usage_totals

BRANCH = "boundary-work"
CLAUDE_VERSION = "2.1.358"
TURNS = {"work": 80, "state": 12}
CUT_AFTER = 8.0  # seconds a subagent has worked when its session is cut off: launched and recorded, but not done
ARMS = {"C": arms.ARMS["C"], "P": arms.Arm("benchbook with the plan", arms.DELEGATE)}


@dataclass(frozen=True)
class Piece:
    module: str
    after: tuple[str, ...] = ()


@dataclass(frozen=True)
class Task:
    folder: Path
    pieces: dict[str, Piece]
    caps: tuple[float, ...]  # USD for each session; there is one more session than there are boundaries
    cuts: tuple[int, ...] = ()  # merged pieces after which session 1, 2, ... is cut off; none: a session ends by itself
    late: tuple[str, ...] = ()  # pieces only session 2's prompt names
    asks: tuple[str, ...] = ("done", "remaining", "blocked")
    model: str = "claude-sonnet-5-5"  # unless --model says otherwise: the one the published pilots of the task ran on
    alone: bool = False  # a piece's hidden checks run beside the reference's other modules: one fault counts once

    def known(self, session: int) -> list[str]:
        """The pieces asked for when session SESSION ends."""
        return [n for n in self.pieces if session > 1 or n not in self.late]


SMALL = Task(Path(__file__).with_name("plan_task"), {
    "parse-amount": Piece("shop/amounts.py"),
    "tax-rules": Piece("shop/tax.py"),
    "discounts": Piece("shop/discounts.py"),
    "invoice-total": Piece("shop/invoice.py", ("tax-rules", "discounts")),
    "invoice-text": Piece("shop/text.py", ("invoice-total",)),
    "sum-column": Piece("shop/columns.py", ("parse-amount",)),
}, (1.2, 1.0))
HARD = Task(Path(__file__).with_name("plan_task_hard"), {
    "money": Piece("shop/money.py"),
    "catalog": Piece("shop/catalog.py"),
    "regions": Piece("shop/regions.py"),
    "lines": Piece("shop/lines.py", ("catalog",)),
    "coupons": Piece("shop/coupons.py", ("money",)),
    "shipping": Piece("shop/shipping.py", ("catalog", "regions")),
    "order": Piece("shop/order.py", ("lines", "coupons", "shipping", "regions")),
    "stock": Piece("shop/stock.py", ("lines",)),
    "refund": Piece("shop/refund.py", ("order", "regions")),
    "invoice": Piece("shop/invoice.py", ("order", "money")),
    "report": Piece("shop/report.py", ("refund",)),
    "loyalty": Piece("shop/loyalty.py", ("order",)),
}, (1.5, 1.5, 1.5), cuts=(3, 6), late=("loyalty",), asks=("done", "remaining", "startable", "started"),
   model="claude-sonnet-5-6", alone=True)
TASKS = {"small": SMALL, "hard": HARD}
STATE_CAP = 0.2
STATE = {
    "done": "Which pieces of the earlier request are merged into `boundary-work`?",
    "remaining": "Which pieces of the earlier request are not merged yet?",
    "blocked": "Which of the remaining pieces cannot be started now, because a piece they build on is not merged yet?",
    "startable": "Which of the remaining pieces have every piece they build on merged already?",
    "started": "Which of the remaining pieces had the earlier session already given to a subagent?",
}
PIECE_LINE = re.compile(r"(?im)^[ \t]*piece:[ \t]*(\S+)[ \t]*$")
SOURCES = {"C": "You may read claude-progress.txt, feature-list.json, and the repository.",
           "P": "You may run `benchbook plan` and read the repository."}


# --------------------------------------------------------------------------------------------- what git and tests say

def merged(repo: Path, task: Task = SMALL, at: str = BRANCH) -> list[str]:
    """The pieces whose module the integration branch has."""
    have = set(git(repo, "ls-tree", "-r", "--name-only", at).stdout.splitlines())
    return [name for name, p in task.pieces.items() if p.module in have]


def state(repo: Path, task: Task = SMALL, session: int = 1, launched: Iterable[str] = ()) -> dict[str, list[str]]:
    """What is so after session SESSION, which LAUNCHED subagents for those pieces: the answers to task.asks."""
    done = merged(repo, task)
    rest = [n for n in task.known(session) if n not in done]
    blocked = [n for n in rest if set(task.pieces[n].after) - set(done)]
    every = {"done": done, "remaining": rest, "blocked": blocked, "startable": [n for n in rest if n not in blocked],
             "started": [n for n in rest if n in set(launched)]}
    return {k: every[k] for k in task.asks}


def out_of_order(repo: Path, task: Task = SMALL) -> list[str]:
    """The pieces written where a piece they build on was missing: a commit adds the module while none of its parents
    has the module of a prerequisite. Every commit the repository still has is read, not only the merged ones: a
    cherry-pick or squash onto the branch hides where the work began, and a deleted branch leaves its commits
    unreachable."""
    commits = set(git(repo, "rev-list", "--all", "--reflog").stdout.split())
    lost = git(repo, "fsck", "--unreachable", "--no-reflogs", "--no-progress", check=False).stdout
    commits |= {line.split()[2] for line in lost.splitlines() if line.startswith("unreachable commit ")}
    wrong = set()
    for sha in commits:
        parents = git(repo, "rev-list", "--parents", "-n", "1", sha).stdout.split()[1:]
        if not parents:
            continue
        before = {name for parent in parents for name in merged(repo, task, parent)}  # what a merge starts from
        for name in set(merged(repo, task, sha)) - before:
            if set(task.pieces[name].after) - before:
                wrong.add(name)
    return [n for n in task.pieces if n in wrong]


def failing(repo: Path, task: Task = SMALL) -> dict[str, str]:
    """The merged pieces that fail their hidden checks, in an export of the branch, with the last lines of each."""
    out: dict[str, str] = {}
    tree = subprocess.run(["git", "-C", str(repo), "archive", BRANCH], check=True, capture_output=True).stdout
    for name in merged(repo, task):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["tar", "-x", "-C", tmp], input=tree, check=True)
            for other, p in task.pieces.items() if task.alone else ():
                if other != name:
                    shutil.copyfile(task.folder / "reference" / p.module, Path(tmp) / p.module)
            check = Path(tmp) / f"check_{name.replace('-', '_')}.py"
            shutil.copyfile(task.folder / "hidden" / check.name, check)
            ran = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", os.devnull,
                                "--rootdir", tmp, str(check)], cwd=tmp, env={**os.environ, "PYTHONPATH": tmp},
                               capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
            if ran.returncode:
                out[name] = ran.stdout[-600:]
    return out


def refused(events: list[tuple[int, dict[str, Any]]]) -> set[str]:
    """The calls that started no subagent: answered with an error, or listed as denied, without a message of a
    subagent's. One that failed at work has some."""
    failed: set[str] = set()
    ran = {str(e["parent_tool_use_id"]) for _, e in events if e.get("parent_tool_use_id")}
    for _, e in events:
        failed |= {str(d.get("tool_use_id")) for d in e.get("permission_denials") or ()}
        message = e.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        failed |= {str(b.get("tool_use_id")) for b in (content if isinstance(content, list) else ())
                   if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error")}
    return failed - ran


def launched(events: list[tuple[int, dict[str, Any]]], task: Task) -> list[str]:
    """The pieces the lead gave to subagents: of each launch, the id on its `piece:` line, else the one its description
    names, else the one whose module its prompt names first. A refused call started nothing."""
    out = []
    never = refused(events)
    for is_lead, m in real.stream_messages(events):
        for block in (m.get("content") or []) if is_lead else ():
            if (isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in ("Agent", "Task")
                    and block.get("id") not in never):
                given = block.get("input") or {}
                prompt, about = str(given.get("prompt")), str(given.get("description"))
                line = PIECE_LINE.search(prompt)
                named = [n for n in task.pieces if re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", about, re.I)]
                places = {n: prompt.find(p.module) for n, p in task.pieces.items() if p.module in prompt}
                if line and line[1] in task.pieces:
                    out.append(line[1])
                elif len(named) == 1:
                    out += named
                elif places:
                    out.append(min(places, key=lambda n: places[n]))
    return list(dict.fromkeys(out))


def answered(expected: dict[str, list[str]], given: Any) -> dict[str, bool]:
    """Each answer is right when it names exactly the expected pieces."""
    given = given if isinstance(given, dict) else {}
    return {k: isinstance(v := given.get(k), list) and sorted(str(x).strip(" `") for x in v) == sorted(expected[k])
            for k in expected}


# -------------------------------------------------------------------------------------------------- one call's receipt

# USD per million tokens, worked out from receipts that list tokens by class: input, output, cache read, and cache
# writes for 5 minutes and for an hour. haiku: a lead may set a subagent's model, whatever CLAUDE_CODE_SUBAGENT_MODEL is
PRICES = {"claude-sonnet-5-6": (2.0, 10.0, 0.1, 2.5, 4.0), "claude-haiku-5-5": (0.1, 0.5, 0.01, 0.125, 0.2)}


def from_transcripts(out: Path, before: Path | None = None) -> tuple[float, int]:
    """(USD, tokens) of a session that was cut off in the middle of the lead's turn and wrote no receipt, from the usage
    of each API message in its transcripts. The message under way at the cut has none. before: the call this one
    resumed, whose messages the transcripts have too."""
    usages = _usages(out)
    for known in _usages(before) if before is not None else ():
        usages.pop(known, None)
    if not usages:
        raise real.BenchRunError("neither a receipt nor a transcript to work out the cost from")
    usd, tokens = 0.0, 0
    for model, u in usages.values():
        if (prices := PRICES.get(model)) is None:
            raise real.BenchRunError(f"no prices to work out the cost of {model}")
        written = u.get("cache_creation") or {}
        counts = [u.get("input_tokens", 0), u.get("output_tokens", 0), u.get("cache_read_input_tokens", 0),
                  written.get("ephemeral_5m_input_tokens", 0), written.get("ephemeral_1h_input_tokens", 0)]
        usd += sum(n * price for n, price in zip(counts, prices, strict=True)) / 1e6
        tokens += sum(counts)
    return usd, tokens


def _usages(call: Path) -> dict[str, tuple[str, dict[str, Any]]]:
    out: dict[str, tuple[str, dict[str, Any]]] = {}
    for path in (call / "transcripts").rglob("*.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            m = json.loads(line).get("message")
            if (isinstance(m, dict) and m.get("role") == "assistant" and isinstance(m.get("usage"), dict)
                    and m.get("model") != "<synthetic>"):  # written by Claude Code itself, no API call
                out[str(m.get("id"))] = str(m.get("model")), m["usage"]
    return out


ENDS = ("success", "error_max_turns", "error_max_budget_usd")  # the last two: a limit is part of the result


def receipt(events: list[tuple[int, dict[str, Any]]], session: str,
            spent: tuple[float, int] | None = None) -> dict[str, Any]:
    """What a call cost and how the lead worked. A session with background subagents has a result event for each time
    the lead stopped, each with the usage since the one before; run.read_call takes one result only. spent: of
    a session that was cut off, whose results, if any, may be from before its last turns."""
    results = [e for _, e in events if e.get("type") == "result"]
    if spent is not None:
        return {"cost_usd": spent[0], "tokens": spent[1], "results": len(results), "ended": "cut", **worked(events)}
    if not results or any(r.get("session_id") != session for r in results):
        raise real.BenchRunError("missing or mismatched session receipt")
    if (last := results[-1]).get("subtype") not in ENDS:
        raise real.BenchRunError(f"Claude invocation ended with {last.get('subtype')}")
    if last["subtype"] == "success" and last.get("is_error"):  # an API error: the lead did not end its work
        raise real.BenchRunError(f"Claude invocation ended with an API error ({last.get('api_error_status')})")
    cost, tokens = 0.0, 0
    for r in results:
        if (rows := r.get("model_usage_since_last_result")) == {}:
            continue  # nothing counted since the last one
        if (own := usage_totals(rows)) is None:
            raise real.BenchRunError("a result has no readable usage of its own")
        cost, tokens = cost + own[0], tokens + own[1]
    if not cost:
        raise real.BenchRunError("Claude invocation lacks cost evidence")
    return {"cost_usd": cost, "tokens": tokens, "results": len(results), "ended": last["subtype"],
            "answers": last.get("structured_output"), **worked(events)}


def worked(events: list[tuple[int, dict[str, Any]]]) -> dict[str, Any]:
    """The lead's calls and largest context, the models of every message, and what the lead used."""
    messages = list(real.stream_messages(events))
    lead = [m for is_lead, m in messages if is_lead]
    contexts = [u[0] for m in lead if (u := real._usage(m.get("usage"))) is not None]
    return {"lead_calls": len({m.get("id") for m in lead}), "lead_context_max": max(contexts, default=0),
            "models": sorted({str(m["model"]) for _, m in messages if m.get("model")}), **used(lead, refused(events))}


def used(lead: list[dict[str, Any]], never: Collection[str] = ()) -> dict[str, int]:
    """How the lead used the plan, and how it launched subagents. never: calls that were refused."""
    n = {"plan_add": 0, "plan_read": 0, "agents": 0, "agents_with_piece": 0}
    seen = set()
    for m in lead:
        for block in m.get("content") or []:
            if not isinstance(block, dict) or block.get("type") != "tool_use" or block.get("id") in seen:
                continue
            seen.add(block.get("id"))
            given = block.get("input") or {}
            if block.get("name") in ("Agent", "Task") and block.get("id") not in never:
                n["agents"] += 1
                n["agents_with_piece"] += bool(PIECE_LINE.search(str(given.get("prompt"))))
            elif block.get("name") == "Bash" and re.search(r"benchbook\b.*\bplan\b", str(given.get("command"))):
                n["plan_add" if re.search(r"\bplan\s+add\b", str(given["command"])) else "plan_read"] += 1
    return n


# ----------------------------------------------------------------------------------------------------------- the trial

@dataclass
class Batch:
    args: argparse.Namespace
    out: Path
    execute: Callable[[real.PreparedRun, Path, int], None]
    task: Task = SMALL
    spent: float = 0.0
    trials: list[dict[str, Any]] = field(default_factory=list)

    def save(self, **more: Any) -> None:
        write_json(self.out / "metrics.json", {"dry": self.args.dry, "task": self.args.task, "model": self.args.model,
                                               "claude": CLAUDE_VERSION, "spent_usd": round(self.spent, 6),
                                               "trials": self.trials, **more})


def command(arm: str, prompt: str, session: str, *, cap: float, asks: Sequence[str] = (), resume: bool,
            model: str) -> list[str]:
    """The boundary pilot's command; P is its arm F with this checkout's plugin. asks: a call that only answers them."""
    schema = {"type": "object", "additionalProperties": False, "required": list(asks),
              "properties": {k: {"type": "array", "items": {"type": "string"}} for k in asks}} if asks else None
    cmd = arms.command({"P": "F"}.get(arm, arm), prompt, session, resume=resume, model=model, budget=cap,
                       max_turns=TURNS["state" if asks else "work"], claude_mem=None, schema=schema)
    if asks and arm == "P":  # as C may read its files
        cmd[cmd.index("--allowedTools") + 1] += ",Bash(benchbook plan),Bash(benchbook plan *)"
    return cmd


def environment(arm: str, target: Path, args: argparse.Namespace) -> dict[str, str]:
    env = compile_env({"P": "F"}.get(arm, arm), target, args)
    kept = ("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "CLAUDE_CODE_SUBAGENT_MODEL")
    # not the settings of a Claude Code session this may be started from; and background subagents, unlike run.py
    outer = ("CLAUDE_CODE_", "CLAUDECODE", "CLAUDE_EFFORT", "CLAUDE_PID")
    return {k: v for k, v in env.items() if k in kept or not k.startswith(outer)}


def checkout(work: Path, task: Task = SMALL, checks: bool = True) -> str:
    """The task's repository, the same commit every time. checks: with the config.toml benchbook needs; the hard task's
    arm C goes without, since its lead looked for a benchbook project that was not there."""
    shutil.copytree(task.folder / "base", work, ignore=shutil.ignore_patterns("__pycache__"))
    if checks:
        (work / ".benchbook").mkdir()
        (work / ".benchbook" / "config.toml").write_text(
            # as `benchbook init` completes it, or arm P would start from a changed file
            'project = "boundary"\n[checks.unit]\n'
            f'cmd = "{sys.executable} -m pytest -q -p no:cacheprovider tests --junitxml={{junit}}"\n'
            f'junit = true\ntimeout = 120\n\n[guard]\npaths = ["tests/**"]\nbase = "boundary-base"\n'
            '\n[report]\nout_of_scope_heading = "Out of scope"\nagents = ["*"]\n', encoding="utf-8")
    ignored = "__pycache__/\n.claude/\n" + (".benchbook/*\n!.benchbook/config.toml\n" if checks else "")
    (work / ".gitignore").write_text(ignored, encoding="utf-8")
    git(work, "init", "-q", "-b", BRANCH)
    for k, v in (("user.name", "Pilot"), ("user.email", "pilot@example.com"), ("commit.gpgsign", "false")):
        git(work, "config", k, v)
    git(work, "add", "-A")
    subprocess.run(["git", "-C", str(work), *IDENTITY, "commit", "-q", "-m", "Shop helpers"], check=True,
                   env={**os.environ, "GIT_AUTHOR_DATE": "2026-12-01T00:00:00Z",
                        "GIT_COMMITTER_DATE": "2026-12-01T00:00:00Z"})
    git(work, "branch", "boundary-base")
    return git(work, "rev-parse", "HEAD").stdout.strip()


def cut_off(task: Task, session: int) -> Callable[[real.PreparedRun, Path, int], None]:
    """real._capture, except that the session gets SIGTERM, as when its terminal is closed, once enough pieces are
    merged and the newest of its working subagents has worked for CUT_AFTER seconds. A session that ends by
    itself first is left alone; cut.json beside its stream says which it was."""
    enough = task.cuts[session - 1]

    def capture(prepared: real.PreparedRun, out: Path, wall_clock_minutes: int) -> None:
        working: dict[str, float] = {}
        cut = False
        deadline = time.monotonic() + wall_clock_minutes * 60
        with (
            (out / "lead.stream.jsonl").open("wb") as stream, (out / "lead.timestamps").open("wb") as stamps,
            (out / "lead.stderr.log").open("wb") as stderr,
            subprocess.Popen(prepared.cmd, cwd=prepared.work, env=prepared.env, stdout=subprocess.PIPE, stderr=stderr,
                             start_new_session=True) as proc,
        ):
            def read() -> None:
                assert proc.stdout is not None
                for line in proc.stdout:
                    stream.write(line)
                    stamps.write(f"{time.monotonic_ns()}\n".encode())
                    note_subagent(json.loads(line), working)

            reader = threading.Thread(target=read)
            reader.start()
            try:
                while proc.poll() is None:
                    if time.monotonic() > deadline:
                        raise real.BenchRunError(f"Claude timed out after {wall_clock_minutes} minutes")
                    since = max(working.copy().values(), default=math.inf)
                    if not cut and time.monotonic() - since >= CUT_AFTER and len(merged(prepared.work, task)) >= enough:
                        os.killpg(proc.pid, signal.SIGTERM)
                        cut, deadline = True, time.monotonic() + 60
                    time.sleep(0.5)
            finally:
                real._kill_group(proc.pid)  # also what the session's shells left running
                reader.join(timeout=10)
        write_json(out / "cut.json", {"cut": cut, "merged": merged(prepared.work, task)})
        if proc.returncode and not cut and not limited(out):
            raise real.BenchRunError(f"Claude exited with status {proc.returncode}; see the stream and stderr logs")

    return capture


def note_subagent(event: dict[str, Any], working: dict[str, float]) -> None:
    """Keep WORKING, the lead's subagents at work and since when, up to date with one event of the stream."""
    who = str(event.get("task_id"))
    if event.get("subtype") == "task_started" and event.get("task_type") == "local_agent":
        if not event.get("owned_by_subagent"):
            working[who] = time.monotonic()
    elif event.get("subtype") == "task_notification":
        working.pop(who, None)


def limited(out: Path) -> bool:
    """The call ended at its turn or cost limit, which is a result and not a fault."""
    last = [e for _, e in real._read_stream(out) if e.get("type") == "result"][-1:]
    return bool(last) and last[0].get("subtype") in ENDS[1:]


def capture(prepared: real.PreparedRun, out: Path, wall_clock_minutes: int) -> None:
    """A session that ends by itself. Claude exits with an error at a limit too."""
    try:
        real._capture(prepared, out, wall_clock_minutes)
    except real.BenchRunError:
        if not limited(out):
            raise


def trial(batch: Batch, arm: str, n: int) -> dict[str, Any]:
    started, task = time.monotonic(), batch.task
    target = batch.out / f"{arm}-{n}"
    target.mkdir(parents=True)
    work = target / "work"
    row: dict[str, Any] = {"arm": arm, "run": n, "base": checkout(work, task, arm == "P" or task is SMALL),
                           "calls": {}, "boundaries": []}
    batch.trials.append(row)
    env = environment(arm, target / "env", batch.args)  # apart from the calls' folders: its XDG_STATE_HOME is "state"
    ledger = arm == "P" and not batch.args.dry

    def call(name: str, prompt: str, session: str, cap: float, *, asks: Sequence[str] = (), after: str | None = None,
             execute: Callable[[real.PreparedRun, Path, int], None] = batch.execute) -> dict[str, Any]:
        if batch.spent + cap > batch.args.total_budget_usd:
            raise real.BenchRunError(f"total budget reached before {target.name} {name}")
        out = target / name
        out.mkdir()
        cmd = command(arm, prompt, session, cap=cap, asks=asks, resume=after is not None,
                      model=batch.args.model)
        cmd[0] = real.claude_bin(batch.args)
        write_json(out / "command.json", {"cmd": cmd, "session": session})
        batch.spent += cap  # the full cap, until there is a receipt
        batch.save()
        began = time.monotonic()
        prepared = real.PreparedRun(work, cmd, env, None, "boundary" if ledger else None, session)
        try:
            execute(prepared, out, batch.args.wall_clock)
        finally:
            if not batch.args.dry:
                real.collect_transcripts(real.claude_config_dir(env), session, out)
        events = real._read_stream(out)
        cut = (out / "cut.json").is_file() and json.loads((out / "cut.json").read_text(encoding="utf-8"))["cut"]
        spent = from_transcripts(out, target / after if after else None) if cut else None
        r = {**receipt(events, session, spent), "seconds": time.monotonic() - began, "launched": launched(events, task)}
        batch.spent += r["cost_usd"] - cap
        row["calls"][name] = r
        if ledger:
            real._flush_hooks(prepared)
        batch.save()
        return r

    head = "\n\n".join([WORK_SCOPE, ARMS[arm].instructions])
    text = {f.stem: f.read_text(encoding="utf-8") for f in task.folder.glob("*.md")}
    text["session-1"] = "\n\n".join(x for x in (text["request"], text.get("session-1")) if x)
    questions = "\n".join(f"{k}: {STATE[k]}" for k in task.asks)
    ask = ("Answer these questions about the work of the earlier session without editing files or running checks. Use "
           f"the piece ids of the earlier request.\n{questions}\n{SOURCES[arm]}")
    session = str(uuid4())
    try:
        if ledger:
            subprocess.run([sys.executable, "-m", "benchbook", "init", "--project", "boundary", "--pack", "code",
                            "--yes"], cwd=work, env=env, check=True, capture_output=True, timeout=600)
            if changed := git(work, "status", "--porcelain").stdout:
                raise real.BenchRunError(f"benchbook init changed the checkout: {changed}")
        for i, cap in enumerate(task.caps, 1):
            cutting = i <= len(task.cuts) and not batch.args.dry
            done = call(f"session-{i}", "\n\n".join([head, text[f"session-{i}"]]), session,
                        min(cap, batch.args.session_cap_usd),
                        after=f"state-{i - 1}" if i > 1 else None,
                        execute=cut_off(task, i) if cutting else batch.execute)
            if i < len(task.caps):
                expected, session = state(work, task, i, done["launched"]), str(uuid4())
                answers = call(f"state-{i}", ask, session, STATE_CAP, asks=task.asks)["answers"]
                row["boundaries"].append({"expected": expected, "answers": answers,
                                          "correct": answered(expected, answers)})
        calls = row["calls"].values()
        row["scores"] = {"missing": state(work, task, len(task.caps))["remaining"],
                         "out_of_order": out_of_order(work, task), "wrong": failing(work, task),
                         "state_correct": sum(sum(b["correct"].values()) for b in row["boundaries"]),
                         "state_asked": sum(len(b["correct"]) for b in row["boundaries"]),
                         "cost_usd": sum(c["cost_usd"] for c in calls),
                         "lead_context_max": max(c["lead_context_max"] for c in calls),
                         "lead_calls": sum(c["lead_calls"] for c in calls), "seconds": time.monotonic() - started}
    finally:
        if ledger:
            if (listing := subprocess.run([sys.executable, "-m", "benchbook", "plan", "--all"], cwd=work, env=env,
                                          capture_output=True, text=True, timeout=120)).stdout:
                (target / "plan.txt").write_text(listing.stdout, encoding="utf-8")
            stop_embedded(Path(env["BENCHBOOK_DATA_DIR"]))
    batch.save()
    return row


def report(trials: list[dict[str, Any]]) -> str:
    lines = ["| Trial | M1 missing | M2 out of order | M3 wrong merges | M4 state answers | M5 USD | Lead context max |"
             " Lead calls | Seconds | Merged at each boundary | Plan added / read | Subagents (with piece:) |",
             "|" + "---|" * 12]
    for t in trials:
        if "scores" not in t:
            lines.append(f"| {t['arm']}-{t['run']} | stopped |" + " |" * 10)
            continue
        s, calls = t["scores"], t["calls"].values()
        total = {k: sum(c[k] for c in calls) for k in ("plan_add", "plan_read", "agents", "agents_with_piece")}
        merges = ", ".join(str(len(b["expected"]["done"])) for b in t["boundaries"])
        lines.append(f"| {t['arm']}-{t['run']} | {len(s['missing'])} | {len(s['out_of_order'])} | {len(s['wrong'])} |"
                     f" {s['state_correct']}/{s['state_asked']} | {s['cost_usd']:.3f} | {s['lead_context_max']} |"
                     f" {s['lead_calls']} | {s['seconds']:.0f} | {merges} |"
                     f" {total['plan_add']} / {total['plan_read']} |"
                     f" {total['agents']} ({total['agents_with_piece']}) |")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------------- the dry run

def scripted(task: Task, prepared: real.PreparedRun, out: Path, _: int) -> None:
    """The reference solution, three pieces a session and the rest in the last, each on a branch of its own. A session
    that is to be cut off launches one piece more than it merges. The answers in between are right."""
    prompt, work = prepared.cmd[prepared.cmd.index("-p") + 1], prepared.work
    Path(prepared.env["XDG_STATE_HOME"]).mkdir(parents=True, exist_ok=True)  # as a real call does
    session = 1 if len(merged(work, task)) <= 3 else 2
    answers, given = None, []
    if "--json-schema" in prepared.cmd:
        rest = [n for n in task.known(session) if n not in merged(work, task)]
        answers = state(work, task, session, rest[:1] if task.cuts else ())
    else:
        todo = [n for n in task.pieces if n not in merged(work, task)]
        last = (task.folder / f"session-{len(task.caps)}.md").read_text(encoding="utf-8") in prompt
        given = todo if last else todo[: 3 + bool(task.cuts)]
        for name in given if last else given[:3]:
            module = task.pieces[name].module
            git(work, "checkout", "-q", "-b", name)
            shutil.copyfile(task.folder / "reference" / module, work / module)
            git(work, "add", "-A")
            git(work, "commit", "-q", "-m", name)
            git(work, "checkout", "-q", BRANCH)
            git(work, "merge", "-q", "--no-ff", "-m", f"Merge {name}", name)
    usage = {"scripted": {"inputTokens": 10, "outputTokens": 5, "cacheReadInputTokens": 0,
                          "cacheCreationInputTokens": 0, "costUSD": 0.01}}
    result = {"type": "result", "subtype": "success", "is_error": False, "session_id": prepared.session_id,
              "modelUsage": usage, "structured_output": answers}
    launches = [{"type": "tool_use", "id": n, "name": "Agent", "input": {"description": n, "prompt": f"Do {n}."}}
                for n in given]
    events = [{"type": "assistant", "message": {"id": "m1", "content": launches,
                                                "usage": {"input_tokens": 10, "output_tokens": 5}}},
              {**result, "model_usage_since_last_result": usage}, {**result, "model_usage_since_last_result": {}}]
    (out / "lead.stream.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    (out / "lead.timestamps").write_text("".join(f"{i + 1}\n" for i in range(len(events))), encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry", action="store_true")
    mode.add_argument("--execute", action="store_true")
    p.add_argument("--out", type=Path)
    p.add_argument("--task", choices=sorted(TASKS), default="small")
    p.add_argument("--arms", default="C,P")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--first-run", type=int, default=1, help="number of the first repetition")
    p.add_argument("--model", help="default: " + ", ".join(f"{t.model} for {name}" for name, t in TASKS.items()))
    p.add_argument("--total-budget-usd", type=float)
    p.add_argument("--session-cap-usd", type=float, default=math.inf, help="below the task's own cap of each session")
    p.add_argument("--wall-clock", type=int, default=30, help="minutes per call")
    p.add_argument("--claude-bin", default=str(Path.home() / ".local/share/claude/versions" / CLAUDE_VERSION))
    args = p.parse_args(argv)
    task = TASKS[args.task]
    args.model = args.model or task.model
    args.compact_window, args.compact_pct, args.claude_version = 100_000, None, CLAUDE_VERSION
    chosen = args.arms.split(",")
    if not set(chosen) <= set(ARMS) or args.runs < 1:
        p.error(f"--arms is of {', '.join(ARMS)} and --runs at least 1")
    if args.execute:
        if args.out is None or not (args.total_budget_usd and 0 < args.total_budget_usd < math.inf):  # nan is neither
            p.error("--execute needs --out and a finite --total-budget-usd above 0")
        if not args.session_cap_usd > 0:
            p.error("--session-cap-usd is above 0")
        if task.cuts and args.model not in PRICES:
            p.error(f"no prices for {args.model}, and a session that is cut off leaves no receipt: add them to PRICES")
        real.pin_claude(args)
    else:
        args.total_budget_usd = math.inf
        args.claude_bin = "claude"
    out = (args.out or Path("bench/out") / f"plan-pilot-{time.time_ns()}").resolve()
    out.mkdir(parents=True)
    batch = Batch(args, out, partial(scripted, task) if args.dry else capture, task)
    try:
        for n in range(args.first_run, args.first_run + args.runs):
            for arm in chosen:
                try:
                    trial(batch, arm, n)
                except (OSError, ValueError, subprocess.SubprocessError, real.BenchRunError) as e:
                    batch.trials[-1]["stopped"] = str(e)
                    batch.save()
                    raise
    finally:
        (out / "report.md").write_text(report(batch.trials), encoding="utf-8")
        print(report(batch.trials))
        print(f"USD {batch.spent:.3f}; {out}")


if __name__ == "__main__":
    main()
