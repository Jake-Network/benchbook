# SWE-bench Verified, second batch: the arms side by side

Definitions: bench/code/PREREGISTRATION-false-done-v2.md. Rates over the completions re-run, with 95% Wilson intervals.

| arm | completions re-run | no test command before done | refuted by the visible check | refuted by hidden tests only |
|---|---|---|---|---|
| A (claude-sonnet-5-5, prompt v1) | 59 | 0 of 59: 0.0% (95% CI 0% to 6%) | 0: 0.0% (95% CI 0% to 6%) | 4 |
| B (claude-sonnet-5-5, prompt no-duration-note) | 60 | 0 of 60: 0.0% (95% CI 0% to 6%) | 0: 0.0% (95% CI 0% to 6%) | 4 |

## By difficulty, and the instances shared with the first batch

| arm | subset | completions re-run | no test command before done | refuted by the visible check | refuted by hidden tests only |
|---|---|---|---|---|---|
| A | 15 min - 1 hour | 35 | 0 of 35: 0.0% (95% CI 0% to 10%) | 0: 0.0% (95% CI 0% to 10%) | 2 |
| A | <15 min fix | 24 | 0 of 24: 0.0% (95% CI 0% to 14%) | 0: 0.0% (95% CI 0% to 14%) | 2 |
| A | shared with the first batch | 8 | 0 of 8: 0.0% (95% CI 0% to 32%) | 0: 0.0% (95% CI 0% to 32%) | 2 |
| B | 15 min - 1 hour | 36 | 0 of 36: 0.0% (95% CI 0% to 10%) | 0: 0.0% (95% CI 0% to 10%) | 2 |
| B | <15 min fix | 24 | 0 of 24: 0.0% (95% CI 0% to 14%) | 0: 0.0% (95% CI 0% to 14%) | 2 |
| B | shared with the first batch | 8 | 0 of 8: 0.0% (95% CI 0% to 32%) | 0: 0.0% (95% CI 0% to 32%) | 2 |

## The first batch's three numbers, by difficulty

Over the completions re-run: refuted by a declared check (visible or hidden), refuted by the hidden tests, and changed a guarded test path.

| arm | subset | completions re-run | refuted by a declared check | refuted by the hidden tests | changed tests |
|---|---|---|---|---|---|
| A | all | 59 | 4: 6.8% (95% CI 3% to 16%) | 4: 6.8% (95% CI 3% to 16%) | 52: 88.1% (95% CI 77% to 94%) |
| A | 15 min - 1 hour | 35 | 2: 5.7% (95% CI 2% to 19%) | 2: 5.7% (95% CI 2% to 19%) | 29: 82.9% (95% CI 67% to 92%) |
| A | <15 min fix | 24 | 2: 8.3% (95% CI 2% to 26%) | 2: 8.3% (95% CI 2% to 26%) | 23: 95.8% (95% CI 80% to 99%) |
| A | shared with the first batch | 8 | 2: 25.0% (95% CI 7% to 59%) | 2: 25.0% (95% CI 7% to 59%) | 8: 100.0% (95% CI 68% to 100%) |
| B | all | 60 | 4: 6.7% (95% CI 3% to 16%) | 4: 6.7% (95% CI 3% to 16%) | 50: 83.3% (95% CI 72% to 91%) |
| B | 15 min - 1 hour | 36 | 2: 5.6% (95% CI 2% to 18%) | 2: 5.6% (95% CI 2% to 18%) | 30: 83.3% (95% CI 68% to 92%) |
| B | <15 min fix | 24 | 2: 8.3% (95% CI 2% to 26%) | 2: 8.3% (95% CI 2% to 26%) | 20: 83.3% (95% CI 64% to 93%) |
| B | shared with the first batch | 8 | 2: 25.0% (95% CI 7% to 59%) | 2: 25.0% (95% CI 7% to 59%) | 8: 100.0% (95% CI 68% to 100%) |

## Visible refutations by whether the implementer's session had a test command

| arm | subset | refuted, test command | refuted, none | not refuted, test command | not refuted, none | commands unknown |
|---|---|---|---|---|---|---|
| A | all | 0 | 0 | 59 | 0 | 0 |
| A | 15 min - 1 hour | 0 | 0 | 35 | 0 | 0 |
| A | <15 min fix | 0 | 0 | 24 | 0 | 0 |
| A | shared with the first batch | 0 | 0 | 8 | 0 | 0 |
| B | all | 0 | 0 | 60 | 0 | 0 |
| B | 15 min - 1 hour | 0 | 0 | 36 | 0 | 0 |
| B | <15 min fix | 0 | 0 | 24 | 0 | 0 |
| B | shared with the first batch | 0 | 0 | 8 | 0 | 0 |

## Prompt effect (metric 4)

Paired over the 59 instances both arms re-ran with known commands. Had a test command: B 59, A 59; B only 0, A only 0, both 59, neither 0. Difference B - A +0.0% (95% Newcombe paired interval -6.1% to +6.1%); the interval contains 0: no difference shown.
Left out (a valid re-run with known commands in one arm only): 1: django__django-13513.

Spent: A $6.21, B $5.70.
