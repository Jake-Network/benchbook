# autoresearch on many GPUs

[karpathy/autoresearch](https://github.com/karpathy/autoresearch) gives one agent one GPU: it edits `train.py`,
trains for a fixed 5 minutes, and keeps the commit if `val_bpb` went down. `benchbook ar` attaches a shared ledger
to any autoresearch checkout (upstream or a fork) so that agents on many GPUs work as one lab:

- **No repeated runs.** The same code (comments and formatting ignored) never runs twice on the same hardware
  class; it is refused before the GPU starts. Ideas in progress are visible to everyone.
- **Nothing lost.** Every run `benchbook ar run` starts is recorded, crashes, timeouts and interruptions included.
  If the database is unreachable the run waits in a local queue for the next command.
- **Only replicated results become the baseline.** A run that beats the verified best is a *candidate*; two other
  agents re-run it, and only if the mean still wins is it *verified* and handed to everyone by `benchbook ar sync`.

## Scenarios

| | situation | what to do |
|---|---|---|
| S1 | one machine, N GPUs | `integrations/autoresearch/launch_local.sh N`: one git worktree and one agent per GPU, local embedded Postgres |
| S2 | several machines | the same `BENCHBOOK_DATABASE_URL` and `BENCHBOOK_PROJECT` everywhere ([Several machines](multi-machine.md)) |
| S3 | you already ran autoresearch alone | `benchbook ar import results.tsv --hw <gpu class> --agent <name>`: `train.py` comes from git, `--hw` is required; old keeps become candidates |
| S4 | macOS, MLX, Windows or AMD fork | see [Forks](#forks) |
| S5 | you run an autoresearch skill (pi-autoresearch, uditgoenka/autoresearch, codex-autoresearch) | `benchbook ar gate on --from <skill>` once, then `benchbook ar import --from <skill> ...` after each run ([Autoresearch skills](autoresearch-skills.md)) |

S1:

```bash
cd autoresearch && uv run prepare.py                     # once
uv tool install benchbook
bash /path/to/benchbook/integrations/autoresearch/launch_local.sh 4   # prints 4 commands, one per GPU
benchbook serve                                              # viewer at http://127.0.0.1:7466: lineage, knobs, diffs
```

Run each printed command in its own terminal (or `AR_TMUX=1` for tmux windows).

S2, on every machine:

```bash
export BENCHBOOK_DATABASE_URL=postgresql://benchbook:...@db-host:5432/benchbook   # TLS for a managed Postgres
export BENCHBOOK_PROJECT=autoresearch BENCHBOOK_AGENT=gpu0-$(hostname) CUDA_VISIBLE_DEVICES=0   # unique per GPU and machine
cd autoresearch && benchbook ar init && claude "Read program.benchbook.md and start."
```

`.benchbook/config.toml` can be committed; the URL never goes into it.

## Comparison groups (partitions)

Results are compared only within a **partition**, `<hardware class>/<prepare.py hash>` (e.g. `h100-80gb/1a2b3c4d`):
the time budget is fixed, so different GPUs or a fork that changes the evaluation give incomparable `val_bpb`.

The hardware class comes from `nvidia-smi` (`NVIDIA H100 80GB HBM3` → `h100-80gb`) or the CPU brand on macOS;
override it with `--hw` or `BENCHBOOK_AR_HW`. Code identity is a hash of `train.py`'s syntax tree (comments and
formatting ignored), knobs are its module-level `UPPER_CASE = value` constants, and a run's parent is `train.py` one
commit back, which builds the lineage tree.

## Commands

All run in the checkout root, accept `--json`, and exit 0 ok, 1 user error, 2 refused (duplicate or conflict),
3 nothing to do. `BENCHBOOK_AGENT` names the agent.

| command | what it does |
|---|---|
| `benchbook ar init [--project ID]` | creates the project (pack ml-research, metric val_bpb min), writes `program.benchbook.md`, `.benchbook/config.toml` and `.gitignore` entries |
| `benchbook ar brief` | ~1,500 tokens: noise, verified best, candidates, others' work in progress, knob history, notes |
| `benchbook ar claim "<idea>" [--knob K=V ...] [--force]` | announces the idea (15 min lease); refused if a live intent declares the same knob changes; a very similar description needs `--force` |
| `benchbook ar run -m "<idea>" [--cmd "uv run train.py"] [--timeout 600]` | refuses code that already ran or is running in the partition; runs the hashed bytes in a temporary copy, records the result, appends to `results.tsv`. Prints `KEEP`, `DISCARD`, `INVALID` (over the time budget) or `CRASH` |
| `benchbook ar replicate --auto [--max 1]` | runs a replication or calibration task meant for you in a temporary directory; exit 3 when there is none |
| `benchbook ar sync [--trust verified\|candidate]` | adopts the partition's verified best when it beats your code or yours builds on a refuted candidate; commits `train.py` |
| `benchbook ar note "<text>"` / `benchbook ar idea "<text>"` | an observation (evidence: your last run) / a hypothesis for later |
| `benchbook ar import [results.tsv] --hw <class>` | records an existing results.tsv (code from `git show <commit>:train.py`) as first runs; improvements become candidates |
| `benchbook ar import --from <skill> [path] --hw <class> [--metric NAME]` | the same for an autoresearch skill's run log; importing again adds nothing |
| `benchbook ar gate on [--from <skill>] [--project ID]` | turns the reproduction gate on (see [Autoresearch skills](autoresearch-skills.md)); safe to repeat |
| `benchbook ar status [--all]` | per partition: verified best, candidates, in flight, replication queue, verdicts, duplicates blocked, GPU minutes on replication |
| `benchbook ar referee [--interval 30] [--once]` | applies the referee rules on a timer; optional, every `ar run/replicate/sync` already does |

The agents' loop is in `program.benchbook.md`: replicate → sync → brief → claim → edit and commit → run → keep or
reset → note.

## The referee

A deterministic function (agent `referee`, no LLM) that runs after every `ar run`, `ar replicate` and `ar sync`:

- **Calibration.** A partition's first successful run is re-run twice by other agents; epsilon = max(2·sigma of
  the 3 values, `epsilon_floor`), and that code becomes the first verified best.
- **Candidates.** A first run that beats the verified best by epsilon gets `replicates` re-runs by other agents.
  It is verified when every run succeeded and both the mean of all runs and of the replications alone beat the
  verified best by epsilon, refuted otherwise, and inconclusive when a run failed.
- **Suspicious values** (below `sanity_min`, or a gain over `sanity_max_gain`) get an observation and are
  replicated as usual. A new verified best cancels queued replications that can no longer win.

Upstream fixes the seed to 42, so the ledger's `seed` holds the replication number (0 = first run).

### Settings

Set by `benchbook ar init`; change them with `benchbook settings set KEY VALUE --as lead` or `Ledger.update_settings`.

| setting | default | meaning |
|---|---|---|
| `replicates` | 2 | replications per candidate |
| `replicate_max_queue` | 4 | candidates waiting for replication per partition; a better one pushes out the weakest |
| `epsilon_floor` | 0.0005 | smallest improvement that counts |
| `sanity_min`, `sanity_max_gain` | 0.5, 0.1 | suspicious-result thresholds |
| `knob_ignore` | `["H100_BF16_PEAK_FLOPS"]` | constants left out of knob changes |
| `outcome_baseline` | `verified` | `improved` means better than the verified best |
| `time_budget_s` | `TIME_BUDGET` in `prepare.py`, else 300 | a run over it by more than `time_budget_slack_s` (30) of training time or `time_budget_overhead_s` (240) of wall clock is `invalid`; 0 turns the check off |

Replication costs GPU time: by default 10 minutes per candidate plus 10 of calibration per partition.
`ar status` and the viewer show the share spent on replication.

## Trust model

With the owner's URL, anyone who connects can write. `benchbook ar` does not support the writer login and
per-agent tokens ([Several machines](multi-machine.md#per-agent-tokens)) yet, so keep the database on a network only
the GPU machines reach. Replication limits what a made-up value can do: a single run never becomes the shared
baseline, and suspicious values are flagged. Validity is checked only against the time budget: `val_bpb` is what
`train.py` prints, so a made-up value that reproduces is verified.

## Forks

| fork type | what to pass |
|---|---|
| different run command | `--cmd "python train.py"` on `ar run` and `ar replicate` |
| different summary format | `--parse-regex '^(\w+)=([-\d.eE+]+)$'` (two groups: key, number) |
| no `nvidia-smi` (MLX, ROCm) | `BENCHBOOK_AR_HW=m3-max-128gb` (any stable name for comparable machines) |

## FAQ

**Does an agent wait for verification?** No. KEEP means the run beat its parent by epsilon, as upstream's keep, and
the agent builds on it at once. Separately, a run that beats the verified best is a candidate (it may print
DISCARD); `sync` adopts it once verified.

**What happens when `benchbook ar run` is killed?** Ctrl-C, SIGTERM and SIGHUP kill the training and record an
error ("interrupted"); retry with `--retry-failed`. After SIGKILL nothing is recorded and the intent expires.

**What if an agent runs `uv run train.py` directly?** The ledger does not see it; `program.benchbook.md` forbids it.

**One agent alone?** It works, but nothing gets verified: replication needs other agents.
