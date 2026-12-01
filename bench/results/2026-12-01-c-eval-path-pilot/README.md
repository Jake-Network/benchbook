# C evaluation-path pilot for PR #48 (2026-12-01)

The pilot registered in `bench/boundary/PREREGISTRATION.md`, Amendment dated 2026-12-01 ("C evaluation-path
pilot"). It compares configuration C before and after PR #48:
- Old C runs the evaluator in Bash, then records each receipt with `check_tried` and `record_experiment`.
- New C checks, evaluates and records each evaluation in one allowed Bash call, `python tools/benchbook_eval.py`
  around `exp run`.

Circle packing (n=26), 8 workers per round, 3 rounds, about 5 evaluations per task. `claude-sonnet-5-5` for the lead
and subagents, USD 5 cap per run, Claude Code 2.1.333. **One run per arm, so a direction, not a measurement.**
**USD 3.17 spent**, with no stopped runs.

| | old C (`b66e27e`) | new C (`eb19529`) |
|---|---|---|
| API cost (USD) | 2.08 | **1.09** |
| evaluations | 110 | 120 |
| USD per evaluation | 0.0189 | **0.0091** |
| model calls, lead + workers | 13 + 269 | 11 + 141 |
| session tokens (measured) | 3.63M | 1.75M |
| `check_tried` + `record_experiment` calls | 99 + 110 | 0 + 0 |
| Bash evaluation calls | 112 | 98 (every one with the 600000 ms timeout) |
| evaluator receipts recorded by `exp run` (integrated) | 0 of 110 | 120 of 120 |
| unmatched (lost) receipts | 0 | 0 |
| `recorded: false`, `in_progress`, `--recover` | n/a | 0, 0, 0 |
| largest lead prompt | 41.5k | 40.0k |
| final best | 2.635932 | 2.635977 |
| duplicate ratio | 30.9% | 36.7% |
| worker reports sent back by the hook | 2 | 0 |

- **Cost per evaluation fell by 52%** (USD 0.0189 to 0.0091), and worker model calls fell by 48% (269 to 141).
  All 209 MCP lookup and record calls are gone. 15 of the 98 Bash calls chained several evaluations, so a worker
  read several receipts after one call.
- **New C's cost is in the range of arm A at the same width.** The H5 re-measurement's width-8 A runs cost USD
  1.02-1.20, and its C runs cost USD 2.00-2.08, the C/A ratio of 1.84x in docs/results.md. Old C's USD 2.08 here is
  inside that C range. This pilot has no A run, so the ratio is not re-measured.
- Every evaluation was recorded through the integrated path. No receipt was lost, recovered or captured by the hook.
- Not seen in this run: the recovery path, the in-progress answer, and a worker without the Bash timeout. All
  workers set it.
- The lead's largest prompt and the final best did not change materially. The duplicate ratio rose (30.9% to
  36.7%). With one run per arm, that difference does not separate the arms.

## Files

- `cost-breakdown-old.md`, `cost-breakdown-new.md`: `python -m bench.analyze_cost` over each run (section 7 counts the
  recording paths).
- `metrics-old.json`, `metrics-new.json`: each run's `metrics.json`.

## Where the runs came from

Raw output (streams, transcripts, ledgers) stays outside the repository, under `costpilot-runs/` in the bench
directory: `old-C-try1/C-1` and `new-C-try1/C-1`.
- Each run is one `bench.run --configs C --workers 8 --runs 1 --rounds 3 --evals 5 --model claude-sonnet-5-5
  --max-budget-usd 5 --claude-version 2.1.333 --execute`.
- Each ran from a detached worktree at its commit, built with `SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0+costpilot`.
- Old ran from 23:48 to 23:52 KST and new from 23:53 to 23:56 KST.
- The old run was checked for the CLI version, the model and 24 delivered reports before the new run started.
