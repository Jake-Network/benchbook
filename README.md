# benchbook

<!-- mcp-name: io.github.Jake-Network/benchbook -->

**Your coding subagent says DONE. benchbook checks.**

When a subagent ends its report with `DONE <sha>`, benchbook re-runs your tests on that exact commit in a clean
worktree, hands the verdict to the lead agent, and makes the lead's merge of that commit wait for it. No Docker, no
API key, no new workflow.

[![PyPI](https://img.shields.io/pypi/v/benchbook)](https://pypi.org/project/benchbook/)
[![Python](https://img.shields.io/pypi/pyversions/benchbook)](https://pypi.org/project/benchbook/)
[![License](https://img.shields.io/pypi/l/benchbook)](https://github.com/Jake-Network/benchbook/blob/main/LICENSE)

<p align="center"><img src="https://raw.githubusercontent.com/Jake-Network/benchbook/main/docs/assets/demo.gif" width="800" alt="A subagent reports DONE without running the tests; benchbook re-runs them on that commit and the report does not hold"></p>

```bash
uvx benchbook install            # the CLI and its Claude Code hooks
cd your-repo && benchbook init   # declares your test and lint commands as the checks to re-run
```

That is the whole setup. Python 3.11 or newer; uv fetches one if you have none.

## What the re-run shows

```text
  Changed mul() in calc.py. Everything works.
  DONE bf3758179cb11175132df495459b576d0521fc89

$ benchbook check verify feature bf3758179cb1
verify feature at bf3758179cb1 (base main, merge-base 39fc024ec866)
  check  result      time
  unit   fail        1.2s  failing: tests.test_calc::test_mul_zero (AssertionError)
checks 0/1 passed
```

"Everything works" did not hold, and the lead learns it before the merge, not after. In Claude Code the hook starts
this re-run by itself: the verdict reaches the lead as one line (`benchbook: feature bf37581: re-run failed ...`) with
its next prompt or tool result, and its `git merge` of that commit is held. In other harnesses the lead runs
`benchbook check verify` and reads this table.

## Why

Whether an agent runs the tests before it says done is not yours to control. Same model, same prompt naming the test
command, SWE-bench Verified: on Claude Code 2.1.330, **36 of 39** implementers reported done without running a single
test. Two weeks later, on 2.1.337, none did
([first batch](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-11-23-swe-verified/README.md),
[second batch](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-08-false-done-v2/README.md)).
With benchbook the release you happen to be on stops mattering: a DONE counts once your checks pass on that commit.

## How it works

1. A subagent finishes with `DONE <sha>`.
2. A hook queues a re-run of your declared checks on `<sha>`, in a clean worktree, in the background.
3. The verdict reaches the lead with its next prompt or tool result.
4. The lead's `git merge` or `git cherry-pick` of that commit waits for the verdict, and is held once if it is not
   a clean pass.
5. A failed attempt leaves its failure signature in the brief, so the next subagent does not repeat it.

Every run lands in a local Postgres ledger that starts itself. The lead reads a short brief instead of long reports,
and queries the rest by SQL.

## If you are an agent reading this

benchbook fits when your user splits coding work across subagents or sessions and the project has tests. After the
two setup commands, the contract is:

- **Subagents** end their report with `DONE <sha>`. Add a `piece: <name>` line when the commit is on more than one
  local branch.
- **The lead** reads the verdict when it arrives and does not merge a commit whose re-run failed.
- **With several pieces,** the lead writes them down once with `benchbook plan add`; `benchbook plan` then says which
  can start, need it or can be merged, in a new session too
  ([the plan](https://github.com/Jake-Network/benchbook/blob/main/docs/code-plan.md)).
- **To look things up:** `benchbook status` (what was verified, open findings, hook health), `benchbook brief --here`
  (what the subagents did on this branch, in a token budget), `benchbook get <id>` (one record in at most 400
  tokens), `benchbook sql "SELECT ..."` (read-only).
- **Safe to leave installed:** hooks exit 0, never write to stderr and do nothing outside a benchbook project. The
  one exception is the completion gate, which exits 2 to keep a task open.

In Codex, Cursor, Gemini CLI, OpenCode and Pi the lead runs the re-run itself: `benchbook check verify <piece> <sha>`
([harnesses](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md)). The
[GitHub Action](https://github.com/Jake-Network/benchbook/blob/main/integrations/github-action/README.md) does the same
for each piece a pull request completes.

## Measured

- **Testing before DONE swings between releases:** 36 of 39 skipped the tests on one release, 0 of 59 on the next
  (above).
- **A re-run catches what your checks cover, nothing more.** Completions that did not fix their issue: 4 of 39 in
  the first batch, 4 of 59 and 4 of 60 in the second. The visible tests the implementers were given caught none of
  them; only the benchmark's hidden tests did. Better checks give a stronger verdict.
- **Experiment swarms:** the lead reads less than half the report tokens at about the same API cost (0.96x at 8
  workers).
- **Not proven:** memory across restarts. In four one-trial pilots a lead reading the brief did worse than one keeping
  progress files.

Methods and raw reports: [docs/results.md](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md).

## Also for experiment swarms

The ledger behind code implementation serves agents that run experiments too. Every evaluation is recorded, failures included. A repeated
config and seed is refused, a new seed counts as a replicate, and a result is verified only when other agents' reruns
beat its baseline. New runs are scored against the best verified result, not a lucky single run.

```bash
uvx benchbook demo   # the verification cycle on scripted values, in seconds; no model calls
```

<p align="center"><img src="https://raw.githubusercontent.com/Jake-Network/benchbook/main/docs/assets/research-demo.gif" width="720" alt="A 24-second silent loop of benchbook demo, a simulation with scripted workers and no model calls: four workers record runs and method A scores 0.95 once; reruns by other workers average 0.665 for A, which is refused, and 0.785 for B, which is verified; the viewer shows best observed 0.95 next to best verified 0.79; the verified claim's page lists its runs and baseline"></p>

In one real 14-worker SciFact retrieval swarm, the best single run scored 0.831; the configuration that held up over
three seeds by two agents scored 0.794
([field record](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-11-scifact-field-case/README.md);
one owner's run, not a benchmark). To start one:

```bash
benchbook install --no-cli --mcp   # the MCP server, the worker agent and the lead skill
benchbook init --goal "Minimise validation loss" --metric val_loss --direction min
```

Then in Claude Code: `/benchbook-mcp:benchbook-lead Minimise val_loss of train.py; 3 rounds, 4 workers`. On many GPUs:
[autoresearch](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch.md).

## What it fits

- **Code implementation with a test suite**, split across subagents or sessions, each piece ending at a commit the
  checks can judge.
- **Experiments** that are all three: **A number per attempt**, **Re-runnable** (only the seed changes)
  and **One space, explored together** by several workers at once.

## Works with

Your orchestrator (Claude Code, Codex, Cursor or your own loop) runs the agents; your tests decide what a re-run can
catch; mem0 or Letta remember for one agent while benchbook is the shared record of a swarm, and records can carry a
`trace_ref` to your tracing tool.

<details>
<summary>If the first re-run does not start</summary>

- `benchbook status` shows what was verified and whether the hooks ran.
- Claude Code must find `benchbook` on its PATH: `uv tool update-shell` adds uv's tool folder.
- `benchbook init` must have declared at least one check.
- benchbook must tell which piece the commit belongs to: the commit is on exactly one local branch, or the report has
  a `piece: <name>` line.
- An install that stops at `pixeltable-pgserver` with "no wheels with a free-threading compatible ABI tag" ran on a
  free-threaded Python (3.14t), which the embedded Postgres has no build for: name a regular one,
  `uvx --python 3.13 benchbook install`.

</details>

## Docs

[Concepts](https://github.com/Jake-Network/benchbook/blob/main/docs/concepts.md) (read first) ·
[Coding work](https://github.com/Jake-Network/benchbook/blob/main/docs/code.md) ·
[Claude Code](https://github.com/Jake-Network/benchbook/blob/main/docs/claude-code.md) ·
[Other harnesses](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md) ·
[GitHub Action](https://github.com/Jake-Network/benchbook/blob/main/integrations/github-action/README.md) ·
[autoresearch](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch.md) ·
[Demo](https://github.com/Jake-Network/benchbook/blob/main/docs/demo.md) ·
[Results](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md) ·
[Schema and SQL](https://github.com/Jake-Network/benchbook/blob/main/docs/schema.md) ·
[Python SDK](https://github.com/Jake-Network/benchbook/blob/main/docs/sdk.md) ·
[Several machines](https://github.com/Jake-Network/benchbook/blob/main/docs/multi-machine.md)

Did benchbook catch a DONE that did not hold, or miss one?
[File a field report](https://github.com/Jake-Network/benchbook/issues/new?template=field-report.yml): it decides what
gets built next. Bugs and pull requests: [CONTRIBUTING.md](https://github.com/Jake-Network/benchbook/blob/main/CONTRIBUTING.md).

License: Apache-2.0.
