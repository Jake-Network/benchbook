# SWE-bench Verified, second batch: the arms side by side

Definitions: bench/code/PREREGISTRATION-false-done-v2.md. Rates over the completions re-run, with 95% Wilson intervals.

| arm | completions re-run | ran no test before done | refuted by the visible check | refuted by hidden tests only |
|---|---|---|---|---|
| A (claude-sonnet-5-5, prompt v1) | 59 | 0 of 59: 0.0% (95% CI 0% to 6%) | 0: 0.0% (95% CI 0% to 6%) | 4 |
| B (claude-sonnet-5-5, prompt no-duration-note) | 60 | 0 of 60: 0.0% (95% CI 0% to 6%) | 0: 0.0% (95% CI 0% to 6%) | 4 |

## By difficulty, and the instances shared with the first batch

| arm | subset | completions re-run | ran no test before done | refuted by the visible check | refuted by hidden tests only |
|---|---|---|---|---|---|
| A | 15 min - 1 hour | 35 | 0 of 35: 0.0% (95% CI 0% to 10%) | 0: 0.0% (95% CI 0% to 10%) | 2 |
| A | <15 min fix | 24 | 0 of 24: 0.0% (95% CI 0% to 14%) | 0: 0.0% (95% CI 0% to 14%) | 2 |
| A | shared with the first batch | 8 | 0 of 8: 0.0% (95% CI 0% to 32%) | 0: 0.0% (95% CI 0% to 32%) | 2 |
| B | 15 min - 1 hour | 36 | 0 of 36: 0.0% (95% CI 0% to 10%) | 0: 0.0% (95% CI 0% to 10%) | 2 |
| B | <15 min fix | 24 | 0 of 24: 0.0% (95% CI 0% to 14%) | 0: 0.0% (95% CI 0% to 14%) | 2 |
| B | shared with the first batch | 8 | 0 of 8: 0.0% (95% CI 0% to 32%) | 0: 0.0% (95% CI 0% to 32%) | 2 |

## Prompt effect (metric 4)

Paired over the 59 instances both arms re-ran with known commands. Ran a test: B 59, A 59; B only 0, A only 0, both 59, neither 0. Difference B - A +0.0% (95% Newcombe paired interval -6.1% to +6.1%); the interval contains 0: no difference shown.
Left out (a valid re-run with known commands in one arm only): 1: django__django-13513.

Spent: A $6.21, B $5.70.
