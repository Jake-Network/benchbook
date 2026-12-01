# A against C after one-call recording, circle packing at 8 workers (2026-12-02)

The run registered in `bench/boundary/PREREGISTRATION.md`, Amendment dated 2026-12-01 ("A against C after PR #48 at
width 8"). It re-measures the C/A API cost ratio after C's workers started checking, evaluating and recording each
evaluation in one Bash call (`python tools/benchbook_eval.py` around `exp run`, PR #48). The
[pilot](../2026-12-01-c-eval-path-pilot/README.md) before it had one run per arm.

Conditions: circle packing (n=26), configurations A (subagents report as text) and C (benchbook), 8 workers, 3
rounds, `claude-sonnet-5-5` for lead and subagents, USD 5 cap per run, Claude Code 2.1.333. benchbook and the runner
at `aa05698`. 3 completed runs per configuration, none stopped by its budget. **USD 9.08 spent**: USD 6.81 on the six
counted runs, USD 1.13 on the A smoke run, USD 1.09 on a C run repeated under the usage-limit rule (below) and USD
0.05 on nine tries stopped by the five-hour usage limit.

## Result

| | A | C | C / A |
|---|---|---|---|
| API cost per run (USD) | 1.11 / 1.16 / 1.21 (mean 1.159) | 1.06 / 1.14 / 1.13 (mean 1.110) | **0.96x** |
| evaluations per run (mean) | 118.3 | 110.7 | |
| USD per evaluation (mean cost / mean evaluations) | 0.0098 | 0.0100 | 1.02x |
| model calls per run, lead + subagents | 4.0 + 76.3 | 12.7 + 139.3 | 1.89x |
| session tokens per run (measured) | 0.72M | 1.81M (88.5% cache reads) | 2.51x |
| output tokens per run | 71.8k | 49.5k | 0.69x |
| `check_tried` + `record_experiment` calls | | 0 | |
| receipts recorded through `exp run` / lost | | 332 of 332 / 0 | |
| lost results | 0 | 0 | |
| peak lead context (mean) | 47.5k | 41.8k | 0.88x |
| lead report tokens (mean) | 16.2k | 7.5k | 0.46x |
| duplicate ratio (mean) | 31.3% | 32.6% | |
| final best | 2.63593-2.63598 | 2.63593 | |

- **C now costs about what A costs at 8 workers.** C's mean was 0.96x A's, down from 1.84x in the
  [H5 re-measurement](../2026-12-01-h5-lead-context/README.md). C's own cost fell from USD 2.035 to 1.110 (0.55x),
  and A's moved from 1.109 to 1.159 (`cost-breakdown.md`, "Against an earlier batch"). The ranges overlap: C-2
  (1.14) cost more than A-1 (1.11). The claim is "about equal", not "cheaper".
- **C still makes about twice A's model calls** and reads 2.5x its session tokens, but 88.5% of those are cache
  reads, and C's workers write 31% fewer output tokens. The remaining benchbook turns come from task tools and the
  brief (`cost-breakdown.md`, section 3), not from lookups and records.
- **Recording held.** All 332 evaluator receipts of the C runs were recorded through `exp run`, with no MCP record
  call, recovery or hook capture, and no run lost a result.
- The lead's peak context stays below A's, as in the H5 re-measurement.

## Usage-limit stops and the repeated C run

The five-hour usage limit was reached during this batch:
- `C-1-try1` finished, but two of its workers stopped on the limit mid-task. Under the amendment's rule it is kept
  and reported, and was repeated as `C-1-try2`, which is the counted C-1. It cost USD 1.09 with 107 evaluations,
  so counting it instead would not change the conclusion (C mean 1.121, 0.97x).
- The next run, A-2, stopped on the limit at try1 after USD 0.05. Tries 2-9 were refused at start before the reset.
  `A-2-try10` is the counted A-2.

## Files

- `report.md`, `curve.png`: `python -m bench.report`.
- `metrics.json`: the six counted runs, rebuilt with `bench.real.parse`.
- `cost-breakdown.md`: `python -m bench.analyze_cost` over the six runs, `--compare` with the H5 re-measurement's
  width-8 metrics.json.

## Where the runs came from

Raw output stays outside the repository, under `costac-runs/` in the bench directory:
- counted runs: `A-1-try1`, `C-1-try2`, `A-2-try10`, `C-2-try1`, `A-3-try1`, `C-3-try1`;
- smoke run: `smoke-A-try1`;
- kept and not counted: `C-1-try1` and `A-2-try1` to `A-2-try9`.

Each run is one `bench.run --configs <A|C> --workers 8 --runs 1 --rounds 3 --evals 5 --model claude-sonnet-5-5
--max-budget-usd 5 --claude-version 2.1.333 --execute` from a detached worktree at `aa05698`, built with
`SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0+costac`. The runs went from 2026-12-02 00:00 to 04:42 KST, with the wait for the
usage-limit reset in between. C's smoke run is the pilot's `new-C-try1`, whose code `aa05698` does not change.
