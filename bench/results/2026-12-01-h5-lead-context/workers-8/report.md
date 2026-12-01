# benchbook benchmark report

| configuration | runs | evaluations | duplicate ratio | lost results | lead context max (tokens) | tokens total | API cost (USD) | final best | best per 1k tokens | lead report tokens (estimated) | delivered worker reports |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A baseline (text to lead) | 3 | 120 ± 1 | 0.3361 ± 0.096 | 0 ± 0 | 4.789e+04 ± 1.9e+03 | 1.431e+05 ± 6.6e+03 | 1.109 ± 0.089 | 2.636 ± 3e-05 | 0.01844 ± 0.00084 | 1.566e+04 ± 6.4e+02 | 24 ± 0 |
| C benchbook | 3 | 112 ± 0 | 0.4048 ± 0.059 | 0 ± 0 | 4.022e+04 ± 3.7e+02 | 3.875e+05 ± 6.4e+04 | 2.035 ± 0.041 | 2.636 ± 0 | 0.006936 ± 0.0012 | 7005 ± 2.4e+02 | 24 ± 0 |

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
  "configs": "AC",
  "runs": 3,
  "dry": false,
  "workers": 8,
  "rounds": 3,
  "evals": 5,
  "budget": 40000,
  "max_budget_usd": 5.0,
  "drop_rate": 0.15,
  "compact_at": 3000,
  "seed": 0,
  "model": "claude-sonnet-5-5",
  "max_turns": 80,
  "wall_clock": 60,
  "execute": true,
  "claude_version": "2.1.333",
  "claude_bin": "/home/jaewook/.local/share/claude/versions/2.1.333",
  "claude_code": "2.1.333 (Claude Code)",
  "rebuilt_from": [
    "h5lc-runs/8-A-1-try1/A-1",
    "h5lc-runs/8-A-2-try1/A-1:A-2",
    "h5lc-runs/8-A-3-try1/A-1:A-3",
    "h5lc-runs/8-C-1-try1/C-1",
    "h5lc-runs/8-C-2-try1/C-1:C-2",
    "h5lc-runs/8-C-3-try1/C-1:C-3"
  ],
  "failed": []
}
```
