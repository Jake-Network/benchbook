# benchbook benchmark report

| configuration | runs | evaluations | duplicate ratio | lost results | lead context max (tokens) | tokens total | API cost (USD) | final best | best per 1k tokens | lead report tokens (estimated) | delivered worker reports |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A baseline (text to lead) | 3 | 238 ± 2 | 0.5018 ± 0.2 | 0 ± 0 | 8.796e+04 ± 4.6e+03 | 2.53e+05 ± 1.1e+04 | 2.217 ± 0.084 | 2.636 ± 0 | 0.01043 ± 0.00047 | 3.201e+04 ± 9.7e+02 | 47.67 ± 0.58 |
| C benchbook | 3 | 222.3 ± 21 | 0.5053 ± 0.16 | 0 ± 0 | 5.853e+04 ± 1e+03 | 4.26e+05 ± 7.3e+03 | 3.907 ± 0.23 | 2.636 ± 0 | 0.006189 ± 0.00011 | 1.413e+04 ± 3.8e+02 | 48 ± 0 |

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
  "workers": 16,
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
    "h5lc-runs/16-A-1-try1/A-1",
    "h5lc-runs/16-A-2-try1/A-1:A-2",
    "h5lc-runs/16-A-3-try1/A-1:A-3",
    "h5lc-runs/16-C-1-try1/C-1",
    "h5lc-runs/16-C-2-try1/C-1:C-2",
    "h5lc-runs/16-C-3-try1/C-1:C-3"
  ],
  "failed": []
}
```
