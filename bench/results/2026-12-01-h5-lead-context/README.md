# H5 re-measurement after the lead-context changes: circle packing at 8 and 16 workers (2026-12-01)

The run registered in `bench/boundary/PREREGISTRATION.md`, Amendment dated 2026-12-01 ("H5 re-measurement after the
lead-context changes"). It repeats the H5 fan-in measurement
([2026-11-25-h5-sweep](../2026-11-25-h5-sweep/README.md)) at widths 8 and 16 after the changes of PR #47:
- tasks are created with `shared`;
- a `benchbook-worker` report over 600 characters besides its record ids is sent back once;
- `ToolSearch` is in every arm's `--tools`.

Circle packing (n=26), configuration A (subagents report as text to the lead) against C (benchbook),
`claude-sonnet-5-5` for lead and subagents, USD 5 per run, 3 rounds. Every run used Claude Code 2.1.333 and benchbook at
`319dd87` (tag `bench-h5-lead-context`). 3 completed runs per configuration and width, as registered, none
stopped. **USD 40.37 spent**: USD 27.81 on the 12 counted runs and USD 12.56 on 5 smoke runs, one of them stopped by
the usage limit.

## Gate: met

Pre-registered gate: *C's peak lead context (largest lead prompt, mean of the completed runs) is below A's at width 8
and at width 16.*

| width | config | delivered reports | peak lead context (tokens) | lead report tokens (estimate) | USD per run |
|---|---|---|---|---|---|
| 8 | A | 24 / 24 / 24 | 46.0k / 49.7k / 48.0k (mean 47.9k) | 15.1k / 15.5k / 16.4k (mean 15.7k) | 1.02–1.20 |
| 8 | C | 24 / 24 / 24 | 40.1k / 39.9k / 40.6k (mean 40.2k) | 7.3k / 6.8k / 7.0k (mean 7.0k) | 2.00–2.08 |
| 16 | A | 47 / 48 / 48 | 88.5k / 83.1k / 92.2k (mean 88.0k) | 31.8k / 31.2k / 33.1k (mean 32.0k) | 2.14–2.30 |
| 16 | C | 48 / 48 / 48 | 57.3k / 59.3k / 58.9k (mean 58.5k) | 14.3k / 14.4k / 13.7k (mean 14.1k) | 3.69–4.14 |

Delivered reports are the lead's successful Agent/Task results; the request was workers × 3 rounds (24, 48).

- **Peak lead context: C below A at both widths**, by 16% at 8 (40.2k vs 47.9k) and by 33% at 16 (58.5k vs
  88.0k). Every C run is below every A run of its width. From 8 to 16, C grew by 18.3k and A by 40.1k.
- **Against H5**, C's peak fell from 55.2k to 40.2k at 8 and from 85.9k to 58.5k at 16. A's barely moved (47.2k to
  47.9k, 83.5k to 88.0k; `workers-*/cost-breakdown.md`, "Against an earlier batch").
- **Lead report tokens** stay at 44–45% of A's, as in H5 (7.0k vs 15.7k, 14.1k vs 32.0k).

## What the lead's largest prompt is made of

Mean per run, from `workers-*/cost-breakdown.md` section 5 (the measured first prompt plus measured increases, split
between blocks by character share):

| part | A 8 | C 8 | A 16 | C 16 |
|---|---|---|---|---|
| first prompt | 9.0k | 12.5k | 9.0k | 12.5k |
| subagent delegation | 10.2k | 2.3k | 20.7k | 4.6k |
| subagent report | 28.7k | 13.3k | 58.3k | 26.5k |
| benchbook tasks | 0 | 4.8k | 0 | 8.4k |
| everything else (other benchbook tools, Bash, model text) | 0.1k | 7.3k | 0 | 6.6k |
| **largest prompt** | 47.9k | 40.2k | 88.0k | 58.5k |

The lead's delegation prompts shrank to about a quarter of A's: with `shared`, a task carries only what differs, and
an Agent call only names a task. C's first prompt is 3.5k larger than A's because of the lead's benchbook skill.

## Reported beside the gate

- **`shared`**: the lead passed it in every `create_tasks` call of every C run (3 of 3 calls in each of 6 runs).
- **Reports sent back** by the SubagentStop hook: 5, 17, 7 (width 8) and 13, 9, 18 (width 16) per run. All
  48 reports per 16-worker run still reached the lead.
- **API cost**: C cost 1.84x A at width 8 (USD 2.03 vs 1.11) and 1.76x at 16 (3.91 vs 2.22). C's cost is 0.91–0.92 of
  its H5 cost. Counting lead and subagents, C used 5.4x (8) and 5.9x (16) the session tokens of A; most of it is
  cache reads (89–90% of C's input).
- **Final best**: 2.63593–2.63598 in every run. **Lost results**: 0 in every counted run.
- **Duplicate ratio**, A vs C (mean): 0.34 vs 0.40 (8), 0.50 vs 0.51 (16).
- **CLI version and tool loading**: every run, smoke runs included, reported Claude Code 2.1.333 in `system/init`. In no run did the
  lead's first request carry a benchbook MCP tool definition (deferred behind `ToolSearch`).

## Smoke runs (not counted)

One run per configuration and width before the matrix, with the same command, checked for the model, the delivered
worker count, the CLI version and the deferred MCP tools.

| run | peak lead context | lead report tokens | delivered | lost | USD |
|---|---|---|---|---|---|
| `smoke-8-A-try1` | 46.8k | 15.8k | 24 | 0 | 1.11 |
| `smoke-8-C-try1` | 37.3k | 6.9k | 24 | 0 | 2.09 |
| `smoke-16-A-try1` | 85.9k | 31.6k | 48 | 0 | 2.33 |
| `smoke-16-C-try1` | stopped by the five-hour usage limit (HTTP 429) after 3.9 min | | | | 3.21 |
| `smoke-16-C-try2` | 61.3k | 14.5k | 48 | 5 | 3.82 |

The 5 lost results of `smoke-16-C-try2` are a recording mistake by one worker, not a loss from the ledger:
- `benchbook exp run` needed Bash approval, so `worker-47` ran `tools/evaluate.py` directly.
- It then recorded all 5 receipts with `benchbook_record_experiment`, but with `trace_ref.system` mistyped as
  `benchmark-bench`. The runner matches ledger rows to evaluator receipts by that reference, so it did not count them.
- No counted run has a lost result.

## Files

Per width, `workers-N/` holds:
- `report.md` and `curve.png` (`python -m bench.report`);
- `metrics.json`, the three per-run `metrics.json` files of each configuration merged, runs renumbered 1-3;
- `cost-breakdown.md` (`python -m bench.analyze_cost` over the six runs, `--compare` with H5's metrics.json of the
  same width).

## Where the runs came from

Raw output (streams, transcripts, ledgers) stays outside the repository, under `h5lc-runs/` in the bench directory.
Each run is one `bench.run --runs 1 --rounds 3 --evals 5 --model claude-sonnet-5-5 --max-budget-usd 5
--claude-version 2.1.333 --execute` from a detached worktree at `319dd87`, built with
`SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0+h5lc`. The runs went in the order 8-A, 8-C, 16-A, 16-C for each n, on
2026-12-01 from 19:38 to 20:56 KST. The smoke runs went from 18:42 to 19:37 KST.

| width | config | runs |
|---|---|---|
| 8 | A | `h5lc-runs/8-A-{1,2,3}-try1/A-1` |
| 8 | C | `h5lc-runs/8-C-{1,2,3}-try1/C-1` |
| 16 | A | `h5lc-runs/16-A-{1,2,3}-try1/A-1` |
| 16 | C | `h5lc-runs/16-C-{1,2,3}-try1/C-1` |
