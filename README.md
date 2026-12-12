# benchbook

<!-- mcp-name: io.github.Jake-Network/benchbook -->

**Don't take a coding agent's DONE on its word.** benchbook re-runs your tests on the commit a coding subagent reports as
done and gives your lead agent the verdict.

[![PyPI](https://img.shields.io/pypi/v/benchbook)](https://pypi.org/project/benchbook/)
[![Python](https://img.shields.io/pypi/pyversions/benchbook)](https://pypi.org/project/benchbook/)
[![License](https://img.shields.io/pypi/l/benchbook)](https://github.com/Jake-Network/benchbook/blob/main/LICENSE)

<p align="center"><img src="https://raw.githubusercontent.com/Jake-Network/benchbook/main/docs/assets/demo.gif" width="800" alt="A subagent reports DONE without running the tests; benchbook re-runs them on that commit and the report does not hold"></p>

Whether a coding agent runs the tests before it reports done changes from release to release. On SWE-bench Verified,
with the same model and the same prompt, which gave the test command, 36 of 39 Claude Code 2.1.330 implementers
reported done without running a single test; two weeks later every Claude Code 2.1.337 implementer ran them, 59 of
59 with the same prompt and 60 of 60 with one sentence of it removed
([first batch](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-11-23-swe-verified/README.md),
[second batch](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-08-false-done-v2/README.md)). benchbook does not depend on either. It
catches what your own checks can catch: when a subagent ends its report with `DONE <sha>`, it re-runs the checks your project declares on
that commit, in a clean worktree and in the background. The verdict reaches the lead with its next prompt or tool
result once the re-run ends, and with the Claude Code plugin the lead's `git merge` or `git cherry-pick` of that
commit waits for it.

## Start

```bash
uvx --python 3.13 benchbook install   # the benchbook CLI and its Claude Code hook plugin; no Docker
cd your-repo && benchbook init        # proposes your test and lint commands as the checks to re-run
```

Then work as usual. The one convention: a subagent ends its report with `DONE <sha>`. In Codex, Cursor, Gemini CLI,
OpenCode and Pi the lead runs the re-run itself, `benchbook check verify <piece> <sha>`
([harnesses](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md)).

<details>
<summary>If the first re-run does not start</summary>

- Keep `--python 3.13`: without it uv may pick a free-threaded Python, and the install stops at
  `pixeltable-pgserver` with "no wheels with a free-threading compatible ABI tag".
- Claude Code must find `benchbook` on its PATH; `uv tool update-shell` adds uv's tool folder.
- `benchbook init` must have found at least one check to declare.
- benchbook must tell which piece of work the commit belongs to: the commit is on exactly one local branch, or the
  report has a `piece: <name>` line.
- `benchbook status` shows what was verified and whether the hooks ran.

</details>

Did benchbook catch a DONE that did not hold, or miss one? A
[field report](https://github.com/Jake-Network/benchbook/issues/new?template=field-report.yml) decides what gets built
next; [CONTRIBUTING.md](https://github.com/Jake-Network/benchbook/blob/main/CONTRIBUTING.md) covers bugs and pull requests.

### Or see the experiment side in a few seconds

`benchbook demo` runs the verification cycle on scripted values in a temporary ledger, with no model calls, API key,
GPU or Docker. Four workers record a baseline, a lucky single run and a configuration that replicates. The demo
then shows why only one of them is verified. Until a release includes it, run it from a clone; after that it is
`uvx --python 3.13 benchbook demo`.

```bash
git clone https://github.com/Jake-Network/benchbook && cd benchbook
DIST="$(mktemp -d)"
uv build --wheel --out-dir "$DIST" && uvx --python 3.13 --from "$DIST"/benchbook-*.whl benchbook demo
```

To try the [CPU walkthrough](https://github.com/Jake-Network/benchbook/blob/main/examples/python-speedup/README.md) with that same wheel, run this in the same shell:

```bash
bash examples/python-speedup/walkthrough.sh uvx --python 3.13 --from "$DIST"/benchbook-*.whl benchbook
```

```text
Simulation · scripted workers · no model calls
...
  best observed           0.95  e:…  by worker-2, seed 0 (one run)
    why not verified      inconclusive (rerun): ... mean 0.76 over 3 runs, independent reruns 0.665.
  best verified           0.79  c:…  evidence mean over 3 runs, independent reruns 0.785
    compared with         e:… (mean 0.7, n 1), epsilon 0.01
  next run compared with  0.95 e:…, epsilon 0.01: the best single run in the scope (the default)
```

`--serve` shows the same ledger in the viewer, and `--report demo.html` writes it to one offline file
([demo](https://github.com/Jake-Network/benchbook/blob/main/docs/demo.md)).

<p align="center"><img src="https://raw.githubusercontent.com/Jake-Network/benchbook/main/docs/assets/research-demo.gif" width="720" alt="A 30-second silent loop of benchbook demo, a simulation with scripted workers and no model calls: four workers record runs and method A scores 0.95 once; reruns by other workers average 0.665 for A, which is refused, and 0.785 for B, which is verified; the viewer shows best observed 0.95 next to best verified 0.79; the verified claim's page lists its runs and baseline; the offline HTML report"></p>

## What you get

- **A re-run before the report counts.** The reported commit is checked out in a clean worktree and your declared
  checks run on it. The verdict (verified, or the failing check) reaches the lead with its next prompt or tool result.
- **Merges wait for the verdict.** With the Claude Code plugin, a lead's `git merge` or `git cherry-pick` of a
  reported commit waits for its re-run and is held once unless the re-run passed cleanly.
- **Failed approaches stay visible.** A refuted completion leaves its failure signature in the brief, so the next
  subagent does not repeat it.
- **Evidence on the pull request.** The [GitHub Action](https://github.com/Jake-Network/benchbook/blob/main/integrations/github-action/README.md) re-runs each piece a
  pull request completes and keeps one summary comment on it.
- **A record outside the lead's context.** Check runs and completion reports go to a local Postgres ledger the
  moment they end; the lead reads a short brief and queries the rest by SQL.

Hooks never write to stderr and exit 0, except the completion gate, which exits 2 to keep a task open, and a worker's
report with over 600 characters besides the ids of records it wrote, which the SubagentStop hook sends back once for a
shorter rewrite; outside a benchbook project they do nothing.

## Also for experiment swarms

The same ledger serves agents that run experiments: each worker records every evaluation, failures included, and
hands back record ids instead of a long report. The same experiment (config, code and seed) is refused, a new seed
counts as a replicate. By default, new runs are scored against the best single run, even if it is unverified.
A verified improvement must pass the rerun rule against its comparison baseline. In code implementation
as in experiments, a failed approach stays in the brief with its failure signature.

```bash
benchbook install --no-cli --mcp   # adds the MCP server, the worker agent and the lead skill
benchbook init --goal "Minimise validation loss" --metric val_loss --direction min
```

Then in Claude Code `/benchbook-mcp:benchbook-lead Minimise val_loss of train.py; 3 rounds, 4 workers`, and
`benchbook serve` to watch at http://127.0.0.1:7466. On many GPUs: [autoresearch](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch.md).

`benchbook status` and the viewer put the best single run next to the best verified improvement, with the reason
they differ, and `benchbook report` writes them to a Markdown or offline HTML file. To try the cycle on your own
CPU, [examples/python-speedup](https://github.com/Jake-Network/benchbook/blob/main/examples/python-speedup/README.md) runs it with real timings in about ten seconds,
and its README shows where your evaluation command, metric and direction go.

## Commands for the lead

```bash
benchbook status                  # verified, undecided, reported only, mismatched; open findings; hook health
benchbook brief --here            # what the subagents have done on this branch, in a token budget
benchbook serve                   # the same pieces in a browser (http://127.0.0.1:7466), each with its latest re-run
benchbook sql "SELECT ..."        # anything else, read-only
benchbook get c:7f3a91c2          # one record in at most 400 tokens
```

Codex, Cursor, Gemini CLI, OpenCode and Pi get the brief and the check recording
([harnesses](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md)); a Python SDK and the CLI work without any harness.

## Measured so far

- **Whether implementers test before reporting done changed between releases.** SWE-bench Verified,
  `claude-sonnet-5-5` with the same prompt: 36 of 39 Claude Code 2.1.330 implementers reported done without running
  a test (2026-11-23), 0 of 59 on Claude Code 2.1.337, and 0 of 60 with one sentence of the prompt removed (2026-12-08) ([results](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md#coding-work)).
- **A re-run catches only what your checks cover.** Completions that did not fix their issue: 4 of 39 in the first
  batch, 4 of 59 and 4 of 60 in the two arms of the second. The visible tests the implementers were given, which are what benchbook would re-run,
  caught none of them; only the benchmark's hidden tests did
  ([first batch, re-checked](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-07-swe-verified-recheck/README.md),
  [second batch](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-08-false-done-v2/README.md)).
- **Experiment swarms: the lead reads less than half the report tokens**, and its peak context is lower at 8 and 16
  workers ([results](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md#benchmark-experiment-swarms)).
- **Experiment swarms: about the same API cost as plain subagents** (0.96x at 8 workers, 3 runs each).
- **In one real swarm the best run and the verified result differed.** A 14-worker SciFact retrieval swarm's best
  dev run was 0.83148, a single run never submitted for verification. The configuration it verified by rerun had a
  dev mean of 0.79399 over three seeds by two agents
  ([field record](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-11-scifact-field-case/README.md); one owner's run, not a benchmark).
- **Memory across restarts is not proven.** In four one-trial pilots a lead reading the brief answered fewer state
  questions than one keeping progress files.

Methods, every pilot and the raw reports: [docs/results.md](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md).

## What it fits

- **Code implementation with a test suite**, split across subagents or sessions, each piece ending at a commit the
  checks can judge.
- **Experiments** that are all three: **A number per attempt** (every attempt yields a metric), **Re-runnable** (the
  same config runs again with only the seed changed) and **One space, explored together** (several workers search
  it at once).

## Works with

- **Your orchestrator.** Claude Code, Codex, Cursor or your own loop runs and routes the agents; benchbook records
  what they did.
- **Your tests and reviewers.** A re-run checks exactly what your declared checks cover, so better checks give
  stronger evidence.
- **Agent memory and tracing.** mem0 or Letta remember for one agent, and benchbook is the shared record of a swarm;
  records can carry a `trace_ref` to your observability tool.

## Docs

Each page and when to read it:

- [Concepts](https://github.com/Jake-Network/benchbook/blob/main/docs/concepts.md): how the ledger, briefs, claims and verification work, and the honest limits.
  Read this first.
- [Coding work](https://github.com/Jake-Network/benchbook/blob/main/docs/code.md): pieces, `DONE <sha>` re-runs and the false completion rate; start here for a
  coding swarm. In depth: [re-runs](https://github.com/Jake-Network/benchbook/blob/main/docs/code-verify.md), [the brief](https://github.com/Jake-Network/benchbook/blob/main/docs/code-brief.md),
  [pieces and path occupancy](https://github.com/Jake-Network/benchbook/blob/main/docs/code-pieces.md), [out-of-scope findings](https://github.com/Jake-Network/benchbook/blob/main/docs/code-findings.md),
  [CI evidence](https://github.com/Jake-Network/benchbook/blob/main/docs/code-ci.md).
- [Claude Code](https://github.com/Jake-Network/benchbook/blob/main/docs/claude-code.md): what each hook does in a session, installing the two plugins, the lead
  and worker loop.
- [Other harnesses](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md): what Codex, Cursor, Gemini CLI, OpenCode and Pi record, and how to
  install each.
- [GitHub Action](https://github.com/Jake-Network/benchbook/blob/main/integrations/github-action/README.md): re-run each piece a pull request completes and keep
  one summary comment on it.
- [autoresearch on many GPUs](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch.md): many autoresearch agents on one shared ledger;
  [skills](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch-skills.md) such as pi-autoresearch record into it too.
- [Demo](https://github.com/Jake-Network/benchbook/blob/main/docs/demo.md) and [reports](https://github.com/Jake-Network/benchbook/blob/main/docs/report.md): the verification cycle on scripted values in a few
  seconds, and the results of a project as a Markdown or offline HTML file.
- [Python speed-up example](https://github.com/Jake-Network/benchbook/blob/main/examples/python-speedup/README.md): the same cycle on real CPU timings, with the
  places to put your own evaluation.
- [Circle-packing demo](https://github.com/Jake-Network/benchbook/blob/main/examples/circle-packing/README.md): an experiment swarm on a CPU, scripted in one
  minute or with Claude Code.
- [Results](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md): every measurement with its method and raw reports.
- [Schema and SQL](https://github.com/Jake-Network/benchbook/blob/main/docs/schema.md): the tables and the read-only `v_*` views `benchbook sql` reads.
- [Python SDK](https://github.com/Jake-Network/benchbook/blob/main/docs/sdk.md): the `Ledger` API, for your own loop without a harness.
- [Several machines](https://github.com/Jake-Network/benchbook/blob/main/docs/multi-machine.md): one shared Postgres, the read-only role and per-agent tokens.
- [Releasing](https://github.com/Jake-Network/benchbook/blob/main/docs/releasing.md): how a `v*` tag becomes a PyPI release.

License: Apache-2.0.
