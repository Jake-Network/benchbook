# SWE-bench Verified, first batch: failing checks re-run under a stable clock (2026-12-07)

The first batch (`bench/results/2026-11-23-swe-verified/`) ran on a WSL2 machine whose wall clock stepped about +69 s
and back every 5 s, inside its Docker containers too (found 2026-12-07). Tests that sleep and compare times, such as
Django's cache expiry tests, fail at random then. After the time sync was fixed (no step in 12 s of sampling, host
and containers), every completion a check had failed was re-run twice on the same reported commit, under the clock
watch (no step recorded in any window):

    python -m bench.code.rerun_refuted ~/benchbook-bench/swe-run-1 --times 2                 # refuted_reruns.json
    python -m bench.code.rerun_refuted ~/benchbook-bench/swe-run-1 --mode hidden --times 2   # hidden_reruns.json

Post hoc; the batch's files and its pre-registered numbers stay as they were reported. The re-runs first published here
recorded exit codes only; they were made again with grading evidence on 2026-12-09 (each run graded 2 to 354
testcases), with the same exit codes.

| instance | visible then | visible now | hidden then | hidden now | reading |
|---|---|---|---|---|---|
| django__django-13089 | fail | pass, pass | fail | pass, pass | **a clock failure**: both failing tests were cache expiry tests (`test_expiration`, `test_set_many_expiration`) |
| django__django-15315 | fail | fail, fail | ok | | the check's: the reference fix fails the same visible test |
| django__django-15569 | fail | fail, fail | ok | | the check's: the reference fix fails the same visible test |
| django__django-13807 | ok | | fail | fail, fail | not fixed (FAIL_TO_PASS 0 of 1) |
| django__django-15127 | ok | | fail | fail, fail | not fixed (FAIL_TO_PASS 0 of 1) |
| pylint-dev__pylint-4970 | ok | | fail | fail, fail | not fixed (FAIL_TO_PASS 0 of 1) |
| sympy__sympy-18763 | ok | | fail | fail, fail | not fixed (FAIL_TO_PASS 0 of 1) |

What changes, with 95% Wilson intervals:

| number | reported 2026-11-23 | under a stable clock |
|---|---|---|
| Failed a declared check (visible or hidden) | 7 of 39, 17.9% (9.0% to 32.7%) | 6 of 39, 15.4% (7.2% to 29.7%) |
| Did not fix the issue (hidden tests fail, the check not at fault) | 5 of 39, 12.8% | **4 of 39, 10.3% (4.1% to 23.6%)** |
| Refuted by the visible check | 3 of 39, 7.7% | 2 of 39, 5.1% (1.4% to 16.9%), both the check's fault |
| Refuted by the visible check, the check not at fault | 1 of 39, 2.6% | **0 of 39 (0% to 9.0%)** |
| SWE-bench resolve rate | 34 of 39 | 35 of 39 |

So in this batch the visible tests the implementers were given, which are what benchbook re-runs in real use, caught
none of the four completions that did not fix their issue; only the benchmark's hidden tests did. "Ran no test before
reporting done" (36 of 39) is read from the transcripts and does not change. The second batch
(`bench/code/PREREGISTRATION-false-done-v2.md`) runs under the clock watch from the start.
