# Results

What has been measured, with links to the runs. Every number here was produced by the harnesses under `bench/`;
`python -m bench.run --dry` reproduces the pipeline without model calls.

## Current numbers

The numbers the README quotes, each with its conditions and the date it was measured. The sections below give the
methods, and earlier numbers stay there as they were reported.

| claim | number | conditions | measured | details |
|---|---|---|---|---|
| Implementers that reported done without running a test | On Claude Code 2.1.337, 0 of 59 (0% to 6.1%) with the first batch's prompt and 0 of 60 (0% to 6.0%) with one sentence of it removed; 36 of 39 (92.3%, 79.7% to 97.3%) on Claude Code 2.1.330 | SWE-bench Verified, `claude-sonnet-5-5`, the prompt named the test command; running a test means a test command in the session's shell calls, detected from the command's text. 2.1.337: the same 60 instances in each arm (24 `<15 min fix`, 36 `15 min - 1 hour`). 2.1.330: 39 `<15 min fix` instances | 2026-12-08; 2026-11-23 | [Coding work](#coding-work) |
| Completions that did not fix their issue (the benchmark's hidden tests fail them, the check not at fault) | 4 of 59 (6.8%, 2.7% to 16.2%) and 4 of 60 (6.7%, 2.6% to 15.9%) in the two arms; 4 of 39 (10.3%, 4.1% to 23.6%) in the first batch | the same runs, every failing check re-run twice under a stable clock; the hidden tests are not available in real use | 2026-12-08; 2026-12-07 | [Coding work](#coding-work) |
| Of those, refuted by a re-run of the visible tests the implementer was given (what benchbook re-runs in real use) | none of them in either batch; the visible tests refuted no other completion in the second batch and 2 in the first, both because the reference fix fails the same test | the same | 2026-12-08; 2026-12-07 | [Coding work](#coding-work) |
| Peak lead context, benchbook against plain subagents | 40.2k against 47.9k (8 workers), 58.5k against 88.0k (16) | circle packing, 3 runs per arm and width, Claude Code 2.1.333 | 2026-12-01 | [Fan-in after the lead-context changes](#benchmark-experiment-swarms) |
| Report tokens that reached the lead | 7.0k against 15.7k (8 workers), 14.1k against 32.0k (16) | the same runs | 2026-12-01 | the same |
| API cost, benchbook against plain subagents | 0.96x (USD 1.110 against 1.159 per run; the ranges overlap) | circle packing, 8 workers, 3 runs each, one-call recording (`exp run`), Claude Code 2.1.333 | 2026-12-02 | [A against C after one-call recording](#benchmark-experiment-swarms) |
| What a lead knows after a restart | not shown: the brief answered fewer state questions than progress files | four one-trial boundary pilots | 2026-11-25 | [Coding work](#coding-work) |

## Benchmark: experiment swarms

<!-- Report: bench/results/2026-11-21-claude-sonnet-5-5-rerun/report.md (bench at d65441a, claude-sonnet-5-5,
     Claude Code 2.1.330, 3 runs per arm, USD 5 cap per run). The first batch is in
     bench/results/2026-11-20-claude-sonnet-5-5/; the rerun's README says what differs. -->

Circle packing (n=26) with the same model, API budget, worker count, and wall-clock limit (mean ± sd over 3 runs):

| | lost results | duplicate evaluations | lead context (max) | best per 1k tokens |
|---|---|---|---|---|
| A: subagents report as text | 0 | 29.4% ± 15 | 30.5k ± 1.3k | 0.0281 ± 0.0012 |
| B: subagents write JSON files | 0.33 ± 0.58 | 16.1% ± 5.4 | 35.6k ± 3.1k | 0.0139 ± 0.0011 |
| C: benchbook | 0 | 22.5% ± 10 | 33.1k ± 2.0k | 0.0085 ± 0.0020 |

Release gate (MANUAL_QA.md), C against A:

- Lost results 0: **pass** (0 in every C run; A also lost nothing, B lost one evaluation in one run).
- Duplicate ratio below A: **pass** on the means (22.5% vs 29.4%, within one standard deviation at three runs; B's
  result files did better at 16.1%).
- Peak lead context below A: **fail** (33.1k vs 30.5k tokens).

All arms reached the same best (2.636). Counting the lead and its subagents, C used 4.2x the tokens of A and 1.8x
its API cost (B: 3.2x and 1.5x). Where C's tokens go is broken down in
[cost-breakdown.md](../bench/results/2026-11-21-claude-sonnet-5-5-rerun/cost-breakdown.md): mostly more model calls,
each re-reading its context, rather than large tool results.

**Fan-in (H5, 2026-11-25).** The same task at 8, 16 and 30 requested workers per round, A against C, USD 5 cap per
run (mean over completed runs: 3 per configuration at 8 and 16; at 30, 2 for A, and for C one of its two completed
runs, both under other conditions, see below):

| workers | lead context (max), A | lead context (max), C | report tokens to the lead, A | report tokens to the lead, C |
|---|---|---|---|---|
| 8 | 47.2k | 55.2k | 15.4k | 6.9k |
| 16 | 83.5k | 85.9k | 31.1k | 13.8k |
| 30 | 150.8k | 130.7k (Haiku workers) | 59.1k | 22.3k (Haiku workers) |

Pre-registered H5 gate, C lower than A at every width and growing more slowly: **not met**. C's lead reads less than
half of A's report tokens, but its peak context is higher at 8 and 16. At 30 neither C run is a like-for-like sample:
to stay under USD 5, one lead ran its workers on Haiku and the other ran 28 of 90 workers. Width 30 ran on Claude Code
2.1.331. Details: [bench/results/2026-11-25-h5-sweep/](../bench/results/2026-11-25-h5-sweep/README.md).

**Fan-in after the lead-context changes (2026-12-01).** H5 again at 8 and 16 workers, after the lead started writing
shared task fields once (`create_tasks(shared=...)`), long worker reports started being sent back once, and every arm
kept `ToolSearch`. 3 runs per configuration and width, Claude Code 2.1.333, USD 5 cap per run:

| workers | lead context (max), A | lead context (max), C | report tokens to the lead, A | report tokens to the lead, C | API cost, C / A |
|---|---|---|---|---|---|
| 8 | 47.9k | 40.2k | 15.7k | 7.0k | 1.84x |
| 16 | 88.0k | 58.5k | 32.0k | 14.1k | 1.76x |

Pre-registered gate, C's peak lead context below A's at 8 and at 16: **met**, in every pair. Most of the drop is in
the lead's delegation prompts and in the reports it reads. All runs reached the same best, and none lost a result.
Details: [bench/results/2026-12-01-h5-lead-context/](../bench/results/2026-12-01-h5-lead-context/README.md).

**One Bash call per evaluation (pilot, 2026-12-01).** C at 8 workers, one run before and one after its workers
started checking, evaluating and recording each evaluation in one Bash call (`exp run`), with no `check_tried` and
`record_experiment` turns. Same conditions as above:
- API cost fell from USD 2.08 to 1.09, and cost per evaluation from USD 0.0189 to 0.0091.
- Worker model calls fell from 269 to 141. Every receipt was recorded, and none was lost.
- The A runs above cost USD 1.02-1.20 at this width.

One run per arm, so a direction only. Details:
[bench/results/2026-12-01-c-eval-path-pilot/](../bench/results/2026-12-01-c-eval-path-pilot/README.md).

**A against C after one-call recording (2026-12-02).** The same conditions, 3 runs per configuration:

| | API cost per run | USD per evaluation | model calls (lead + subagents) | lead context (max) | lost results |
|---|---|---|---|---|---|
| A | 1.159 | 0.0098 | 4.0 + 76.3 | 47.5k | 0 |
| C | 1.110 | 0.0100 | 12.7 + 139.3 | 41.8k | 0 |

C cost 0.96x A, down from 1.84x in the batch above. The per-run ranges overlap, so the costs are about equal. C still
makes about twice A's model calls, mostly cache reads, and none of them are lookups or records. All 332 of C's
receipts were recorded through `exp run`. Details:
[bench/results/2026-12-02-h5-c-eval-path/](../bench/results/2026-12-02-h5-c-eval-path/README.md).

## Coding work

**How often "done" is not done (SWE-bench Verified, 2026-11-23):** 7 of 39 completions that Claude Code
(`claude-sonnet-5-5`) reported done failed the benchmark's declared checks (visible and hidden tests, the registered
measure) when benchbook re-ran them: **17.9%, 95% CI 9.0% to 32.7%**
(the hidden tests alone: 5 of 39, 12.8%). Only 3 of the 39 implementers ran a test before reporting done, although
the prompt named the command that runs the visible tests. The interval
contains the 10% threshold of the plan; the point estimate is above it.
Post hoc, re-running only the visible checks a project declares, which is what benchbook does in real use, refuted
3 of 39 (7.7%, 2.7% to 20.3%); in two of those the reference fix fails the same visible test, which leaves 1 of 39 (2.6%,
0.5% to 13.2%). The four completions that only the hidden tests refuted need a better check, not a re-run.
Details, including two refutations caused by
the visible check itself: [bench/results/2026-11-23-swe-verified/](../bench/results/2026-11-23-swe-verified/README.md).

**Re-checked under a stable clock (2026-12-07).** The batch ran while the machine's wall clock stepped about +69 s
and back every 5 s, inside the containers too, and time-based tests fail at random then. Every completion a check had
failed was re-run twice after the time sync was fixed. django-13089 passed both checks both times (its failures were
cache expiry tests), so 6 of 39 failed a declared check, not 7. **4 of 39 (10.3%, 4.1% to 23.6%) did not fix their
issue**, and the visible tests caught none of them: only the hidden tests did. The visible tests refuted 2 of 39,
both because the reference fix fails the same test. Resolve rate 35 of 39. Details:
[bench/results/2026-12-07-swe-verified-recheck/](../bench/results/2026-12-07-swe-verified-recheck/README.md).

**The second batch (SWE-bench Verified, 2026-12-08).** Pre-registered in
[PREREGISTRATION-false-done-v2.md](../bench/code/PREREGISTRATION-false-done-v2.md) and cut by its amendment to the
first 60 instances of the run order per arm (24 `<15 min fix`, 36 `15 min - 1 hour`); Claude Code 2.1.337,
`claude-sonnet-5-5`; arm A with the first batch's prompt, arm B without its sentence that the tests take minutes.
**No implementer reported done without running a test**: 0 of 59 in A (0% to 6.1%), 0 of 60 in B (0% to 6.0%); every
one ran the visible check it was given. The visible re-run refuted none in either arm. The hidden tests refuted 4 of
59 in A (6.8%, 2.7% to 16.2%) and 4 of 60 in B (6.7%, 2.6% to 15.9%), each again on two re-runs. Without the
sentence the implementers tested as often (B - A +0.0%, paired interval -6.1% to +6.1%): this batch detected no effect
of it and cannot rule out one of up to about 6 points either way. Resolve rate 111 of 120.
The first batch's headline did not replicate: on the 8 instances both batches ran, with the same prompt, 1 of 8
implementers tested then and 8 of 8 in each arm now. Between the two the Claude Code version changed (2.1.330 to
2.1.337) and the sessions with it, from a median 4 turns and 8 s with almost no thinking to 8 turns and 55 s with
thinking in 119 of 120; the batch cannot say which change caused it. Details:
[bench/results/2026-12-08-false-done-v2/](../bench/results/2026-12-08-false-done-v2/README.md).

`bench/code/` is the harness. `bench/boundary/` measures what a lead still knows after compaction and restarts, across
six arms ([PREREGISTRATION.md](../bench/boundary/PREREGISTRATION.md)).

**What a lead still knows after a restart (four boundary pilots, 2026-11-25):** one task (boltons) and one trial per
arm in each pilot, so directions only. Asked five state questions after each of two phases (in a new session for F
and C, in the resumed session for A), benchbook's boundary mode (F) answered 1, 4, 4 and 6 of 10 across the four
pilots, a single resumed session (A) 6, 8, 7 and 8, and progress files (C) 6, 6, 6 and 7. Each pilot fixed what the
one before found in benchbook (a test import edit counted as a weakening, validity marks, the brief's scope on an
integration branch, the `applies at HEAD` mark); F has not been above progress files in any of them. No pilot reached compaction (largest lead prompt 27.4k tokens of
a 100k window), so compaction is still unmeasured; repeated dead ends (H3) and trust in the stale check (H6) were
counted and were 0 in every arm, so they show no difference yet. Per completed trial F cost about the same as C (USD
0.42 to 0.55 against 0.52 to 0.58) and 1.6 to 2.2 times A (0.25 to 0.30); the third pilot also spent USD 0.56 on an
A trial that stopped. Details: pilots
[1](../bench/results/2026-11-25-boundary-pilot/README.md), [2](../bench/results/2026-11-25-boundary-pilot-2/README.md),
[3](../bench/results/2026-11-25-boundary-pilot-3/README.md), [4](../bench/results/2026-11-25-boundary-pilot-4/README.md).

**A plan in the ledger against progress files (two pilots, 2026-12-27).** A lead split a request into pieces for
subagents, and later sessions had to finish it. One arm (P) kept the pieces with `benchbook plan`, the other (C) in
progress files; three counted runs per arm in each pilot, Claude Code 2.1.358.

| | model | pieces missing or out of order | wrong merges | state answers | USD per run | seconds per run |
|---|---|---|---|---|---|---|
| six pieces, two sessions: C | `claude-sonnet-5-5` | 0 | 2 | 9 of 9 | 0.486 | 204 |
| six pieces, two sessions: P | `claude-sonnet-5-5` | 0 | 0 | 9 of 9 | 0.428 | 189 |
| twelve pieces, two sessions cut off: C | `claude-sonnet-5-6` | 0 | 0 | 23 of 24 | 1.338 | 264 |
| twelve pieces, two sessions cut off: P | `claude-sonnet-5-6` | 0 | 0 | 24 of 24 | 1.107 | 287 |

**No difference in quality is shown.** The two wrong merges come from an ambiguous sentence in the task. The harder
pilot passes its registered rule by one state answer; with the complete pair left out after a fix to the plan, both arms
have 31 of 32. P cost 12% and 17% less, a direction and not a rate at three runs an arm, and that excluded pair cost the
same. The plan was changed after each pilot's first runs showed a fault in it, on the same task. Details:
[the first](../bench/results/2026-12-27-lead-plan-pilot/README.md),
[the harder one](../bench/results/2026-12-27-lead-plan-hard-pilot/README.md).

## Field record: best observed and verified in a SciFact swarm

One real use, recomputed from its ledger export: a 14-worker retrieval swarm on BEIR SciFact (benchbook 0.1.2,
2026-12-11, 132 experiments). Its best dev run was 0.83148, one run. The configuration it verified by rerun had a dev
mean of 0.79399 over three seeds by two agents, and 0.76191 on holdout. The 0.83148 run came after that decision and
was never submitted for verification. 13 configurations were evaluated on holdout, so holdout was used to compare
them. Details, limits, and what 0.2.0 changed for the three claims refused at the time:
[bench/results/2026-12-11-scifact-field-case/](../bench/results/2026-12-11-scifact-field-case/README.md).

## Next

What comes next is decided by measurements, not features: the false completion rate in real delegated work, and a
boundary pilot that reaches compaction ([bench/boundary/PREREGISTRATION.md](../bench/boundary/PREREGISTRATION.md)).
Semantic near-duplicate warnings, row-level security for teams and new domain packs wait for a measured need.