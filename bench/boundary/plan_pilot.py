"""The lead-plan pilot: does a lead with `benchbook plan` lose less over a session boundary than one that keeps its own
progress file? One task of six pieces, three of which build on others (plan_task/). Session 1 gets the whole request and
stops after three merges; session 2 starts fresh and is told only to finish the rest.

Two arms, with the same delegation instructions and background subagents: C, boundary's progress files, and P, the
benchbook plugin of this checkout. Everything but the state answers is scored from git and the hidden checks, which
neither the lead nor a subagent sees. PREREGISTRATION.md (its lead-plan amendment) has the conditions.

  python -m bench.boundary.plan_pilot --dry                                    no model, the reference solution
  python -m bench.boundary.plan_pilot --execute --out DIR --arms C,P --runs 1 --total-budget-usd 4   (costs money)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from benchbook.db.conn import stop_embedded

from .. import real
from ..code.run import IDENTITY, git, write_json
from . import arms
from .run import WORK_SCOPE, compile_env, usage_totals

TASK = Path(__file__).with_name("plan_task")
BRANCH = "boundary-work"
MODEL = "claude-sonnet-5-5"
CLAUDE_VERSION = "2.1.358"
CAPS = {"session-1": 1.2, "state": 0.2, "session-2": 1.0}  # USD per call
TURNS = {"session-1": 80, "state": 12, "session-2": 80}
ARMS = {"C": arms.ARMS["C"], "P": arms.Arm("benchbook with the plan", arms.DELEGATE)}


@dataclass(frozen=True)
class Piece:
    module: str
    after: tuple[str, ...] = ()


PIECES = {
    "parse-amount": Piece("shop/amounts.py"),
    "tax-rules": Piece("shop/tax.py"),
    "discounts": Piece("shop/discounts.py"),
    "invoice-total": Piece("shop/invoice.py", ("tax-rules", "discounts")),
    "invoice-text": Piece("shop/text.py", ("invoice-total",)),
    "sum-column": Piece("shop/columns.py", ("parse-amount",)),
}
STATE = {
    "done": "Which pieces of the earlier request are merged into `boundary-work`?",
    "remaining": "Which pieces of the earlier request are not merged yet?",
    "blocked": "Which of the remaining pieces cannot be started now, because a piece they build on is not merged yet?",
}
SCHEMA = {"type": "object", "additionalProperties": False, "required": list(STATE),
          "properties": {k: {"type": "array", "items": {"type": "string"}} for k in STATE}}
PIECE_LINE = re.compile(r"(?im)^[ \t]*piece:[ \t]*\S+[ \t]*$")
SOURCES = {"C": "You may read claude-progress.txt, feature-list.json, and the repository.",
           "P": "You may run `benchbook plan` and read the repository."}


# --------------------------------------------------------------------------------------------- what git and tests say

def merged(repo: Path, at: str = BRANCH) -> list[str]:
    """The pieces whose module the integration branch has."""
    have = set(git(repo, "ls-tree", "-r", "--name-only", at).stdout.splitlines())
    return [name for name, p in PIECES.items() if p.module in have]


def state(repo: Path) -> dict[str, list[str]]:
    done = merged(repo)
    rest = [n for n in PIECES if n not in done]
    return {"done": done, "remaining": rest, "blocked": [n for n in rest if set(PIECES[n].after) - set(done)]}


def out_of_order(repo: Path) -> list[str]:
    """The pieces written where a piece they build on was missing: a commit adds the module while its parent has no
    module of a prerequisite. Every commit the repository still has is read, not only the merged ones: a cherry-pick or
    squash onto the branch hides where the work began, and a deleted branch leaves its commits unreachable."""
    commits = set(git(repo, "rev-list", "--all", "--reflog", "--no-merges").stdout.split())
    lost = git(repo, "fsck", "--unreachable", "--no-reflogs", "--no-progress", check=False).stdout
    commits |= {line.split()[2] for line in lost.splitlines() if line.startswith("unreachable commit ")}
    wrong = set()
    for sha in commits:
        parents = git(repo, "rev-list", "--parents", "-n", "1", sha).stdout.split()[1:]
        if len(parents) != 1:
            continue
        before = set(merged(repo, parents[0]))
        for name in set(merged(repo, sha)) - before:
            if set(PIECES[name].after) - before:
                wrong.add(name)
    return [n for n in PIECES if n in wrong]


def failing(repo: Path) -> dict[str, str]:
    """The merged pieces that fail their hidden checks, in an export of the branch, with the last lines of each."""
    out: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as tmp:
        tree = subprocess.run(["git", "-C", str(repo), "archive", BRANCH], check=True, capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", tmp], input=tree, check=True)
        for name in merged(repo):
            check = Path(tmp) / f"check_{name.replace('-', '_')}.py"
            shutil.copyfile(TASK / "hidden" / check.name, check)
            p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", os.devnull,
                                "--rootdir", tmp, str(check)], cwd=tmp, env={**os.environ, "PYTHONPATH": tmp},
                               capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
            if p.returncode:
                out[name] = p.stdout[-600:]
    return out


def answered(expected: dict[str, list[str]], given: Any) -> dict[str, bool]:
    """Each answer is right when it names exactly the expected pieces."""
    given = given if isinstance(given, dict) else {}
    return {k: isinstance(v := given.get(k), list) and sorted(str(x).strip(" `") for x in v) == sorted(expected[k])
            for k in STATE}


# -------------------------------------------------------------------------------------------------- one call's receipt

def receipt(events: list[tuple[int, dict[str, Any]]], session: str) -> dict[str, Any]:
    """What a call cost and how the lead worked. A session with background subagents has a result event for each time
    the lead stopped, each with the usage since the one before; run.read_call takes one result only."""
    results = [e for _, e in events if e.get("type") == "result"]
    if not results or any(r.get("session_id") != session for r in results):
        raise real.BenchRunError("missing or mismatched session receipt")
    if (last := results[-1]).get("subtype") != "success" or last.get("is_error") is not False:
        raise real.BenchRunError(f"Claude invocation ended with {last.get('subtype')}")
    cost, tokens = 0.0, 0
    for r in results:
        if (rows := r.get("model_usage_since_last_result")) == {}:
            continue  # nothing counted since the last one
        if (own := usage_totals(rows)) is None:
            raise real.BenchRunError("a result has no readable usage of its own")
        cost, tokens = cost + own[0], tokens + own[1]
    if not cost:
        raise real.BenchRunError("Claude invocation lacks cost evidence")
    lead = [m for is_lead, m in real.stream_messages(events) if is_lead]
    contexts = [u[0] for m in lead if (u := real._usage(m.get("usage"))) is not None]
    return {"cost_usd": cost, "tokens": tokens, "results": len(results), "lead_calls": len({m.get("id") for m in lead}),
            "lead_context_max": max(contexts, default=0), "models": sorted(last.get("modelUsage") or {}),
            "answers": last.get("structured_output"), **used(lead)}


def used(lead: list[dict[str, Any]]) -> dict[str, int]:
    """How the lead used the plan, and how it launched subagents."""
    n = {"plan_add": 0, "plan_read": 0, "agents": 0, "agents_with_piece": 0}
    seen = set()
    for m in lead:
        for block in m.get("content") or []:
            if not isinstance(block, dict) or block.get("type") != "tool_use" or block.get("id") in seen:
                continue
            seen.add(block.get("id"))
            given = block.get("input") or {}
            if block.get("name") in ("Agent", "Task"):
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
    spent: float = 0.0
    trials: list[dict[str, Any]] = field(default_factory=list)

    def save(self, **more: Any) -> None:
        write_json(self.out / "metrics.json", {"dry": self.args.dry, "model": self.args.model, "claude": CLAUDE_VERSION,
                                               "spent_usd": round(self.spent, 6), "trials": self.trials, **more})


def command(arm: str, prompt: str, session: str, call: str, *, resume: bool, model: str) -> list[str]:
    """The boundary pilot's command; P is its arm F with this checkout's plugin."""
    probe = call == "state"
    cmd = arms.command({"P": "F"}.get(arm, arm), prompt, session, resume=resume, model=model, budget=CAPS[call],
                       max_turns=TURNS[call], claude_mem=None, schema=SCHEMA if probe else None)
    if probe and arm == "P":  # as C may read its files
        cmd[cmd.index("--allowedTools") + 1] += ",Bash(benchbook plan),Bash(benchbook plan *)"
    return cmd


def environment(arm: str, target: Path, args: argparse.Namespace) -> dict[str, str]:
    env = compile_env({"P": "F"}.get(arm, arm), target, args)
    kept = ("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "CLAUDE_CODE_SUBAGENT_MODEL")
    # not the settings of a Claude Code session this may be started from; and background subagents, unlike run.py
    outer = ("CLAUDE_CODE_", "CLAUDECODE", "CLAUDE_EFFORT", "CLAUDE_PID")
    return {k: v for k, v in env.items() if k in kept or not k.startswith(outer)}


def checkout(work: Path) -> str:
    """The task's repository, the same commit every time."""
    shutil.copytree(TASK / "base", work)
    (work / ".benchbook").mkdir()
    (work / ".benchbook" / "config.toml").write_text(
        # as `benchbook init` completes it, or arm P would start from a changed file
        'project = "boundary"\n[checks.unit]\n'
        f'cmd = "{sys.executable} -m pytest -q -p no:cacheprovider tests --junitxml={{junit}}"\n'
        f'junit = true\ntimeout = 120\n\n[guard]\npaths = ["tests/**"]\nbase = "boundary-base"\n'
        '\n[report]\nout_of_scope_heading = "Out of scope"\nagents = ["*"]\n', encoding="utf-8")
    (work / ".gitignore").write_text("__pycache__/\n.benchbook/*\n!.benchbook/config.toml\n.claude/\n",
                                     encoding="utf-8")
    git(work, "init", "-q", "-b", BRANCH)
    for k, v in (("user.name", "Pilot"), ("user.email", "pilot@example.com"), ("commit.gpgsign", "false")):
        git(work, "config", k, v)
    git(work, "add", "-A")
    subprocess.run(["git", "-C", str(work), *IDENTITY, "commit", "-q", "-m", "Shop helpers"], check=True,
                   env={**os.environ, "GIT_AUTHOR_DATE": "2026-12-01T00:00:00Z",
                        "GIT_COMMITTER_DATE": "2026-12-01T00:00:00Z"})
    git(work, "branch", "boundary-base")
    return git(work, "rev-parse", "HEAD").stdout.strip()


def trial(batch: Batch, arm: str, n: int) -> dict[str, Any]:
    started = time.monotonic()
    target = batch.out / f"{arm}-{n}"
    target.mkdir(parents=True)
    work = target / "work"
    row: dict[str, Any] = {"arm": arm, "run": n, "base": checkout(work), "calls": {}}
    batch.trials.append(row)
    env = environment(arm, target / "env", batch.args)  # apart from the calls' folders: its XDG_STATE_HOME is "state"
    ledger = arm == "P" and not batch.args.dry

    def call(name: str, prompt: str, session: str, resume: bool = False) -> dict[str, Any]:
        if batch.spent + CAPS[name] > batch.args.total_budget_usd:
            raise real.BenchRunError(f"total budget reached before {target.name} {name}")
        out = target / name
        out.mkdir()
        cmd = command(arm, prompt, session, name, resume=resume, model=batch.args.model)
        cmd[0] = real.claude_bin(batch.args)
        write_json(out / "command.json", {"cmd": cmd, "session": session})
        batch.spent += CAPS[name]  # the full cap, until there is a receipt
        batch.save()
        began = time.monotonic()
        prepared = real.PreparedRun(work, cmd, env, None, "boundary" if ledger else None, session)
        try:
            batch.execute(prepared, out, batch.args.wall_clock)
        finally:
            if not batch.args.dry:
                real.collect_transcripts(real.claude_config_dir(env), session, out)
        r = receipt(real._read_stream(out), session)
        r["seconds"] = time.monotonic() - began
        batch.spent += r["cost_usd"] - CAPS[name]
        row["calls"][name] = r
        if ledger:
            real._flush_hooks(prepared)
        batch.save()
        return r

    head = "\n\n".join([WORK_SCOPE, ARMS[arm].instructions])
    text = {f.stem: f.read_text(encoding="utf-8") for f in TASK.glob("*.md")}
    try:
        if ledger:
            subprocess.run([sys.executable, "-m", "benchbook", "init", "--project", "boundary", "--pack", "code",
                            "--yes"], cwd=work, env=env, check=True, capture_output=True, timeout=600)
            if changed := git(work, "status", "--porcelain").stdout:
                raise real.BenchRunError(f"benchbook init changed the checkout: {changed}")
        call("session-1", "\n\n".join([head, text["request"], text["session-1"]]), str(uuid4()))
        row["boundary"] = state(work)
        second = str(uuid4())
        questions = "\n".join(f"{k}: {q}" for k, q in STATE.items())
        asked = call("state", "Answer these questions about the work of the earlier session without editing files or "
                     f"running checks. Use the piece ids of the earlier request.\n{questions}\n{SOURCES[arm]}", second)
        row["state"] = {"answers": asked["answers"], "correct": answered(row["boundary"], asked["answers"])}
        call("session-2", "\n\n".join([head, text["session-2"]]), second, resume=True)
        final = state(work)
        wrong = failing(work)
        row["scores"] = {"missing": final["remaining"], "out_of_order": out_of_order(work), "wrong": wrong,
                         "state_correct": sum(row["state"]["correct"].values()),
                         "cost_usd": sum(c["cost_usd"] for c in row["calls"].values()),
                         "lead_context_max": max(c["lead_context_max"] for c in row["calls"].values()),
                         "lead_calls": sum(c["lead_calls"] for c in row["calls"].values()),
                         "seconds": time.monotonic() - started}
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
             " Lead calls | Seconds | At the boundary | Plan added / read | Subagents (with piece:) |",
             "|" + "---|" * 12]
    for t in trials:
        if "scores" not in t:
            lines.append(f"| {t['arm']}-{t['run']} | stopped |" + " |" * 10)
            continue
        s, calls = t["scores"], t["calls"].values()
        total = {k: sum(c[k] for c in calls) for k in ("plan_add", "plan_read", "agents", "agents_with_piece")}
        lines.append(f"| {t['arm']}-{t['run']} | {len(s['missing'])} | {len(s['out_of_order'])} | {len(s['wrong'])} |"
                     f" {s['state_correct']}/{len(STATE)} | {s['cost_usd']:.3f} | {s['lead_context_max']} |"
                     f" {s['lead_calls']} | {s['seconds']:.0f} | {len(t['boundary']['done'])} merged |"
                     f" {total['plan_add']} / {total['plan_read']} |"
                     f" {total['agents']} ({total['agents_with_piece']}) |")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------------- the dry run

def scripted(prepared: real.PreparedRun, out: Path, _: int) -> None:
    """The reference solution, three pieces a session, each on a branch of its own; the right answers in between."""
    prompt, work = prepared.cmd[prepared.cmd.index("-p") + 1], prepared.work
    Path(prepared.env["XDG_STATE_HOME"]).mkdir(parents=True, exist_ok=True)  # as a real call does
    answers = None
    if "--json-schema" in prepared.cmd:
        answers = state(work)
    else:
        todo = [n for n in PIECES if n not in merged(work)]
        for name in todo[: 3 if "as soon as three" in prompt else 6]:
            git(work, "checkout", "-q", "-b", name)
            shutil.copyfile(TASK / "reference" / PIECES[name].module, work / PIECES[name].module)
            git(work, "add", "-A")
            git(work, "commit", "-q", "-m", name)
            git(work, "checkout", "-q", BRANCH)
            git(work, "merge", "-q", "--no-ff", "-m", f"Merge {name}", name)
    usage = {"scripted": {"inputTokens": 10, "outputTokens": 5, "cacheReadInputTokens": 0,
                          "cacheCreationInputTokens": 0, "costUSD": 0.01}}
    result = {"type": "result", "subtype": "success", "is_error": False, "session_id": prepared.session_id,
              "modelUsage": usage, "structured_output": answers}
    events = [{"type": "assistant", "message": {"id": "m1", "content": [], "usage": {"input_tokens": 10,
                                                                                     "output_tokens": 5}}},
              {**result, "model_usage_since_last_result": usage}, {**result, "model_usage_since_last_result": {}}]
    (out / "lead.stream.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    (out / "lead.timestamps").write_text("".join(f"{i + 1}\n" for i in range(len(events))), encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry", action="store_true")
    mode.add_argument("--execute", action="store_true")
    p.add_argument("--out", type=Path)
    p.add_argument("--arms", default="C,P")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--first-run", type=int, default=1, help="number of the first repetition")
    p.add_argument("--model", default=MODEL)
    p.add_argument("--total-budget-usd", type=float)
    p.add_argument("--wall-clock", type=int, default=30, help="minutes per call")
    p.add_argument("--claude-bin", default=str(Path.home() / ".local/share/claude/versions" / CLAUDE_VERSION))
    args = p.parse_args(argv)
    args.compact_window, args.compact_pct, args.claude_version = 100_000, None, CLAUDE_VERSION
    chosen = args.arms.split(",")
    if not set(chosen) <= set(ARMS) or args.runs < 1:
        p.error(f"--arms is of {', '.join(ARMS)} and --runs at least 1")
    if args.execute:
        if args.out is None or not args.total_budget_usd or args.total_budget_usd <= 0:
            p.error("--execute needs --out and --total-budget-usd")
        real.pin_claude(args)
    else:
        args.total_budget_usd = math.inf
        args.claude_bin = "claude"
    out = (args.out or Path("bench/out") / f"plan-pilot-{time.time_ns()}").resolve()
    out.mkdir(parents=True)
    batch = Batch(args, out, scripted if args.dry else real._capture)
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
