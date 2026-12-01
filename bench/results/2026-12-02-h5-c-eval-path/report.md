# benchbook benchmark report

| configuration | runs | evaluations | duplicate ratio | lost results | lead context max (tokens) | tokens total | API cost (USD) | final best | best per 1k tokens | lead report tokens (estimated) | delivered worker reports |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A baseline (text to lead) | 3 | 118.3 ± 2.9 | 0.3127 ± 0.17 | 0 ± 0 | 4.752e+04 ± 1.3e+03 | 1.403e+05 ± 4e+03 | 1.159 ± 0.05 | 2.636 ± 2.6e-05 | 0.01879 ± 0.00054 | 1.62e+04 ± 2.7e+02 | 24 ± 0 |
| C benchbook | 3 | 110.7 ± 6.1 | 0.3256 ± 0.12 | 0 ± 0 | 4.183e+04 ± 2.4e+03 | 3.562e+05 ± 9.1e+04 | 1.11 ± 0.043 | 2.636 ± 0 | 0.007699 ± 0.0018 | 7496 ± 2e+02 | 24 ± 0 |

Values are mean ± sample standard deviation over runs.

## Best-so-far vs cumulative tokens

![curve](curve.png)

0 of 6 runs reconcile assistant-message usage with the final total. Their steps use observed API usage checkpoints and the best evaluation completed by each checkpoint. Other runs contribute only their measured endpoint.

## Metric definitions

- duplicate ratio: evaluations whose (config, code) was evaluated at least twice / all evaluations
- lost results: evaluations that ran but appear neither in the lead's final report nor in a
  persistent record (ledger for C, result files for B). Real runs match individual receipt IDs,
  status and evaluation data.
- lead context max: largest prompt the lead saw (dry: simulated; real: max input+cache tokens of
  a top-level assistant turn)

- lead report tokens: token estimate of Agent/Task result payloads in the lead stream,
  once per successful tool result. Compare delivered report counts with workers × rounds.

## Conditions

```json
{
  "model": "claude-sonnet-5-5",
  "max_budget_usd": 5.0,
  "execute": true,
  "rebuilt_from": [
    "/home/jaewook/benchbook-bench/costac-runs/analysis/runs/A-1",
    "/home/jaewook/benchbook-bench/costac-runs/analysis/runs/A-2",
    "/home/jaewook/benchbook-bench/costac-runs/analysis/runs/A-3",
    "/home/jaewook/benchbook-bench/costac-runs/analysis/runs/C-1",
    "/home/jaewook/benchbook-bench/costac-runs/analysis/runs/C-2",
    "/home/jaewook/benchbook-bench/costac-runs/analysis/runs/C-3"
  ],
  "failed": []
}
```
