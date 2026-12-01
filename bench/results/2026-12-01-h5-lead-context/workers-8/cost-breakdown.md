# Benchmark cost breakdown

Written by `python -m bench.analyze_cost`. Every number is labelled. **Measured** numbers come from the API usage in the run's stream or from evals.jsonl. **Estimated** numbers are the chars/4 estimate of block text (`benchbook.core.tokens.estimate_tokens`). A measured increase of an agent's prompt between two model calls is split between the blocks that entered in between by their share of the estimate. That split is the only estimated part of a measured figure, and the `unsplit` column of section 4 shows how much needed none.

## Runs

| run | model calls (lead + subagents) | session tokens (measured) | lead tokens (measured) | prompt classes reconcile | all classes reconcile | usage source |
|---|---|---|---|---|---|---|
| A-1 | 4 + 56 | 583,350 | 137,829 | yes | yes | transcripts |
| A-2 | 4 + 66 | 683,049 | 150,585 | yes | yes | transcripts |
| A-3 | 4 + 50 | 531,233 | 140,983 | yes | yes | transcripts |
| C-1 | 12 + 242 | 3,286,472 | 319,887 | yes | yes | transcripts |
| C-2 | 14 + 237 | 3,303,851 | 394,317 | yes | yes | transcripts |
| C-3 | 16 + 222 | 3,158,154 | 448,161 | yes | yes | transcripts |

6 of 6 runs reconcile per-message usage with the final totals in every token class. 6 of 6 reconcile the three prompt classes, which is what the attribution below uses. Session tokens are the final result event's `modelUsage` (lead and subagents). Lead tokens are its `usage`, which covers the lead's own API calls only and is what `tokens total` in report.md shows. A stream message carries the output count from the start of its response, so output tokens reconcile only from saved transcripts.

## Against an earlier batch

Mean per run. The earlier values are that batch's metrics.json; these are recomputed from the runs above with the same definitions (measured).

| configuration | metric | earlier | this batch | this / earlier |
|---|---|---|---|---|
| A | evaluations | 124 | 120 | 0.97 |
| A | duplicate ratio | 0.3556 | 0.3361 | 0.95 |
| A | lead context max (tokens) | 47,159 | 47,886 | 1.02 |
| A | tokens total (lead, as in report.md) | 141,172 | 143,132 | 1.01 |
| A | API cost (USD) | 1.133 | 1.109 | 0.98 |
| C | evaluations | 118.3 | 112 | 0.95 |
| C | duplicate ratio | 0.3729 | 0.4048 | 1.09 |
| C | lead context max (tokens) | 55,172 | 40,220 | 0.73 |
| C | tokens total (lead, as in report.md) | 671,998 | 387,455 | 0.58 |
| C | API cost (USD) | 2.24 | 2.035 | 0.91 |

## 1. Session totals per configuration

Mean per run. All measured.

| configuration | runs | session tokens | lead prompt tokens | subagent prompt tokens | output tokens | lead calls | subagent calls | subagents | first prompt of the lead | first prompt of a subagent |
|---|---|---|---|---|---|---|---|---|---|---|
| A | 3 | 599,211 | 114,275 | 416,439 | 68,497 | 4.0 | 57.3 | 24.0 | 9,001 | 6,158 |
| C | 3 | 3,249,492 | 377,164 | 2,764,494 | 107,835 | 14.0 | 233.7 | 24.0 | 12,524 | 7,707 |

Token classes of the session, mean per run (measured). Cache reads are billed at a fraction of the other input classes, so the token ratio between configurations is not their cost ratio.

| configuration | input | cache creation | cache read | output | cache read share | API cost (USD) |
|---|---|---|---|---|---|---|
| A | 123 | 126,614 | 403,977 | 68,497 | 67.4% | 1.1087 |
| C | 495 | 245,791 | 2,895,371 | 107,835 | 89.1% | 2.0349 |

## 2. Prompt tokens by what was read

Mean per run, with the share of the configuration's prompt tokens. A block is counted once for every model call whose prompt contained it. Totals are measured; the split inside one increase is by character share.

| what | A | C |
|---|---|---|
| first prompt of the lead, read by each of its calls | 36,004 (6.8%) | 175,336 (5.6%) |
| first prompt of each subagent, read by each of its calls | 353,567 (66.6%) | 1,800,869 (57.3%) |
| benchbook check_tried | 0 (0.0%) | 154,717 (4.9%) |
| benchbook record_experiment | 0 (0.0%) | 189,058 (6.0%) |
| benchbook brief | 0 (0.0%) | 204,430 (6.5%) |
| benchbook claims | 0 (0.0%) | 2,086 (0.1%) |
| benchbook tasks | 0 (0.0%) | 249,026 (7.9%) |
| benchbook other | 0 (0.0%) | 19,363 (0.6%) |
| evaluation Bash | 62,605 (11.8%) | 199,065 (6.3%) |
| other Bash | 0 (0.0%) | 8,657 (0.3%) |
| subagent delegation | 20,477 (3.9%) | 15,255 (0.5%) |
| subagent report | 57,659 (10.9%) | 92,993 (3.0%) |
| model text and thinking | 402 (0.1%) | 10,013 (0.3%) |
| skill and system text | 0 (0.0%) | 1,577 (0.1%) |
| other tool | 0 (0.0%) | 19,214 (0.6%) |
| **all prompt tokens (measured)** | 530,713 | 3,141,658 |

## 3. Model calls by what triggered them

Mean per run: model calls, and the prompt tokens those calls were billed (measured). A call is triggered by the tool calls of the response before it; a response with several kinds of tool call splits its follow-up call evenly between them.

| trigger | A | C |
|---|---|---|
| benchbook check_tried | 0.0 calls, 0 (0.0%) | 31.5 calls, 366,218 (11.7%) |
| benchbook record_experiment | 0.0 calls, 0 (0.0%) | 39.5 calls, 547,149 (17.4%) |
| benchbook brief | 0.0 calls, 0 (0.0%) | 12.7 calls, 145,538 (4.6%) |
| benchbook claims | 0.0 calls, 0 (0.0%) | 1.0 calls, 33,082 (1.1%) |
| benchbook tasks | 0.0 calls, 0 (0.0%) | 49.5 calls, 622,650 (19.8%) |
| benchbook other | 0.0 calls, 0 (0.0%) | 3.5 calls, 105,994 (3.4%) |
| evaluation Bash | 33.3 calls, 268,651 (50.6%) | 69.5 calls, 836,038 (26.6%) |
| other Bash | 0.0 calls, 0 (0.0%) | 2.0 calls, 21,865 (0.7%) |
| subagent delegation | 3.0 calls, 105,274 (19.8%) | 3.0 calls, 91,812 (2.9%) |
| other tool | 0.0 calls, 0 (0.0%) | 0.8 calls, 19,858 (0.6%) |
| start of an agent | 25.0 calls, 156,788 (29.5%) | 25.0 calls, 197,492 (6.3%) |
| continuation without a tool call | 0.0 calls, 0 (0.0%) | 9.7 calls, 153,961 (4.9%) |

## 4. Context growth by block category

Mean per run. `estimated` is chars/4 of the blocks, `measured` is their share of the measured prompt increases, `unsplit` is the part of `measured` from increases with a single category.

| configuration | category | blocks | estimated tokens | measured tokens | unsplit | measured / estimated |
|---|---|---|---|---|---|---|
| A | evaluation Bash | 224.0 | 14,587 | 53,374 | 42,216 | 3.66 |
| A | subagent delegation | 24.0 | 5,106 | 10,154 | 0 | 1.99 |
| A | subagent report | 24.0 | 14,422 | 28,655 | 0 | 1.99 |
| A | model text and thinking | 12.3 | 130 | 321 | 0 | 2.47 |
| C | benchbook check_tried | 161.3 | 7,501 | 25,300 | 4,374 | 3.37 |
| C | benchbook record_experiment | 224.0 | 14,485 | 52,603 | 25,536 | 3.63 |
| C | benchbook brief | 48.0 | 10,404 | 26,266 | 1,730 | 2.52 |
| C | benchbook claims | 2.0 | 113 | 409 | 286 | 3.62 |
| C | benchbook tasks | 102.0 | 12,658 | 35,241 | 32,412 | 2.78 |
| C | benchbook other | 12.0 | 1,145 | 3,045 | 2,180 | 2.66 |
| C | evaluation Bash | 235.3 | 13,983 | 42,092 | 17,876 | 3.01 |
| C | other Bash | 8.0 | 131 | 731 | 0 | 5.58 |
| C | subagent delegation | 24.0 | 1,167 | 2,303 | 0 | 1.97 |
| C | subagent report | 24.0 | 6,755 | 13,322 | 0 | 1.97 |
| C | model text and thinking | 68.7 | 2,282 | 6,360 | 0 | 2.79 |
| C | skill and system text | 9.7 | 570 | 1,577 | 0 | 2.76 |
| C | other tool | 2.7 | 212 | 1,574 | 125 | 7.44 |

## 5. The lead's largest prompt

Mean per run: the first prompt plus the measured increases up to the largest prompt, split by character share.

| part | A | C |
|---|---|---|
| first prompt (measured) | 9,001 | 12,524 |
| benchbook brief | 0 | 1,507 |
| benchbook claims | 0 | 409 |
| benchbook tasks | 0 | 4,787 |
| benchbook other | 0 | 3,045 |
| other Bash | 0 | 596 |
| subagent delegation | 10,154 | 2,303 |
| subagent report | 28,655 | 13,322 |
| model text and thinking | 76 | 153 |
| other tool | 0 | 1,574 |
| **largest prompt (measured)** | 47,886 | 40,220 |

## 6. Repeated and nearby evaluations

From evals.jsonl (measured). Each evaluation is compared with the ones that finished before it in the same run. `near` counts evaluations with no earlier identical config but an earlier one with the same non-numeric fields and every numeric field within the tolerance.

| run | evaluations | duplicate ratio | exact repeat | replicate | near at 10% | near at 25% | near at 50% |
|---|---|---|---|---|---|---|---|
| A-1 | 120 | 22.5% | 0 | 18 | 2 | 19 | 70 |
| A-2 | 121 | 38.8% | 1 | 32 | 0 | 15 | 55 |
| A-3 | 119 | 39.5% | 0 | 31 | 0 | 19 | 57 |
| C-1 | 112 | 36.6% | 0 | 26 | 4 | 12 | 43 |
| C-2 | 112 | 47.3% | 0 | 41 | 0 | 2 | 31 |
| C-3 | 112 | 37.5% | 0 | 33 | 1 | 6 | 45 |

## Hypotheses (spec §10)

A verdict is computed from the stated measure: supported at 50% or more, contradicted below 20%, partly supported in between, undetermined when an input it needs is missing.

### Hypothesis 1: Recording and looking up spend agent turns: every attempt costs a separate check_tried and a separate record call.

**Verdict: partly supported** (prompt tokens of the model calls that follow check_tried or record_experiment, as a share of C's session-token gap over A: 34.5%).

- C made 80.7 check_tried and 112.0 record_experiment tool calls for 112.0 evaluations per run (measured). They were followed by 71.0 model calls, 2.7 tool calls per model call: the agents batch several lookups or records into one turn.
- Model calls triggered by check_tried or record_experiment: 71.0 of 247.7 per run (28.7%), billed 913,367 prompt tokens (28.1% of C's session tokens; measured).
- Model calls triggered by any benchbook tool: 137.7 per run (55.6%), billed 1,820,632 prompt tokens (56.0% of C's session tokens; measured).
- C used 2,650,282 more session tokens per run than A (3,249,492 against 599,211; measured). The calls that follow a lookup or a record account for 34.5% of that gap, the calls that follow any benchbook tool for 68.7%.
- Model calls per run: C 247.7, A 61.3. First prompt of a subagent: C 7,707, A 6,158 tokens (measured), read again by every one of its calls.

### Hypothesis 2: The exact hash misses nearby configurations; agents that read result files avoid similar configurations by eye.

**Verdict: contradicted** (near configs (within 25%) as a share of C's repeated or nearly repeated evaluations, set to zero when B has at least as many near configs as C: 16.7%).

- C per run: 0.0 exact repeats (same config, code and seed), 33.3 replicates (same config and code, a new seed) and 6.7 evaluations within 25% of an earlier config on every numeric field, out of 112.0 (measured from evals.jsonl).
- Of C's evaluations that repeat or nearly repeat an earlier one, 16.7% are near configs, which an exact hash cannot see; the rest have an identical config, which it does see.
- The benchmark's duplicate ratio (40.5% in C) counts an evaluation when its (config, code) occurs twice, whatever the seed: replicates raise it and near configs never do.
- Near configs per run by tolerance: 10%: A 0.7, C 1.7; 25%: A 17.7, C 6.7; 50%: A 60.7, C 39.7.

### Hypothesis 3: The brief grows the lead's context.

**Verdict: undetermined** (tokens of brief calls and results in the lead's largest prompt, as a share of the gap between C's and A's largest lead prompt: n/a).

- C's largest lead prompt: 40,220 tokens per run (measured), of which 12,524 were there at the first call (system prompt, tool definitions, the lead skill and the task).
- Of the growth after that, brief calls and results account for 1,507 tokens, all benchbook tool calls and results for 9,748, subagent reports for 13,322 (measured increases, split inside an increase by character share).
- C's largest lead prompt exceeds A's by -7,667 tokens (47,886 in A). The brief accounts for -19.7% of that gap, all benchbook tool calls and results for -127.1%, and the larger first prompt (+3,523 tokens) for -46.0%. The parts need not add up to the gap: A's lead prompt holds 28,655 tokens of subagent reports against C's 13,322.

## What these numbers do not cover

- System prompt, tool definitions, skill text and system reminders are not in the stream. They are inside each agent's first prompt (measured as a whole) and inside the increases, where they are split over the visible blocks or, with none, counted as `not in the stream`.
- Thinking is forwarded without its text, so its tokens are split over the visible blocks of the same increase.
- Output tokens are reported per session and per lead only. Blocks written after an agent's last model call (a subagent's closing report, the lead's structured output) were never part of a prompt and are left out of the tables; they come to A 19,256, C 2,956 estimated tokens per run.

### Injected context seen in the saved transcripts

Lines of type `attachment` by attachment type, summed over the lead and its subagents. `estimated` is chars/4 of the text the transcript records as rendered into the prompt (0 when it records none).

| run | attachment type | lines | estimated tokens |
|---|---|---|---|
| A-1 | agent_listing_delta | 25 | 10,650 |
| A-1 | budget_usd | 36 | 958 |
| A-1 | credential_org | 25 | 0 |
| A-1 | date | 25 | 525 |
| A-1 | deferred_tools_record | 20 | 0 |
| A-1 | environment | 25 | 5,525 |
| A-1 | model | 25 | 1,150 |
| A-1 | prompt_snapshot | 50 | 0 |
| A-1 | remote_session_change | 25 | 3,800 |
| A-1 | session_context | 25 | 168 |
| A-1 | structured_output | 1 | 0 |
| A-2 | agent_listing_delta | 25 | 10,650 |
| A-2 | budget_usd | 46 | 1,243 |
| A-2 | credential_org | 25 | 0 |
| A-2 | date | 25 | 525 |
| A-2 | deferred_tools_record | 15 | 0 |
| A-2 | environment | 25 | 5,525 |
| A-2 | model | 25 | 1,150 |
| A-2 | prompt_snapshot | 50 | 0 |
| A-2 | remote_session_change | 25 | 3,800 |
| A-2 | session_context | 25 | 168 |
| A-2 | structured_output | 1 | 0 |
| A-3 | agent_listing_delta | 25 | 10,650 |
| A-3 | budget_usd | 30 | 808 |
| A-3 | credential_org | 25 | 0 |
| A-3 | date | 25 | 525 |
| A-3 | environment | 25 | 5,525 |
| A-3 | model | 25 | 1,150 |
| A-3 | prompt_snapshot | 50 | 0 |
| A-3 | remote_session_change | 25 | 3,800 |
| A-3 | session_context | 25 | 168 |
| A-3 | structured_output | 1 | 0 |
| C-1 | agent_listing_delta | 1 | 626 |
| C-1 | budget_usd | 225 | 6,399 |
| C-1 | command_permissions | 1 | 0 |
| C-1 | credential_org | 25 | 0 |
| C-1 | date | 25 | 525 |
| C-1 | deferred_tools_delta | 1 | 293 |
| C-1 | deferred_tools_record | 83 | 0 |
| C-1 | environment | 25 | 5,525 |
| C-1 | hook_blocking_error | 5 | 475 |
| C-1 | mcp_instructions_delta | 25 | 5,450 |
| C-1 | model | 25 | 1,150 |
| C-1 | prompt_snapshot | 50 | 0 |
| C-1 | remote_session_change | 25 | 3,800 |
| C-1 | session_context | 25 | 168 |
| C-1 | silent_turn_reminder | 2 | 78 |
| C-1 | structured_output | 1 | 0 |
| C-2 | agent_listing_delta | 1 | 626 |
| C-2 | budget_usd | 210 | 6,089 |
| C-2 | command_permissions | 1 | 0 |
| C-2 | credential_org | 25 | 0 |
| C-2 | date | 25 | 525 |
| C-2 | deferred_tools_delta | 1 | 293 |
| C-2 | deferred_tools_record | 87 | 0 |
| C-2 | environment | 25 | 5,525 |
| C-2 | hook_blocking_error | 17 | 1,615 |
| C-2 | mcp_instructions_delta | 25 | 5,450 |
| C-2 | model | 25 | 1,150 |
| C-2 | prompt_snapshot | 50 | 0 |
| C-2 | remote_session_change | 25 | 3,800 |
| C-2 | session_context | 25 | 168 |
| C-2 | silent_turn_reminder | 2 | 78 |
| C-2 | structured_output | 1 | 0 |
| C-3 | agent_listing_delta | 1 | 626 |
| C-3 | budget_usd | 207 | 5,772 |
| C-3 | command_permissions | 1 | 0 |
| C-3 | credential_org | 25 | 0 |
| C-3 | date | 25 | 525 |
| C-3 | deferred_tools_delta | 1 | 293 |
| C-3 | deferred_tools_record | 69 | 0 |
| C-3 | environment | 25 | 5,525 |
| C-3 | hook_blocking_error | 7 | 665 |
| C-3 | mcp_instructions_delta | 25 | 5,450 |
| C-3 | model | 25 | 1,150 |
| C-3 | prompt_snapshot | 50 | 0 |
| C-3 | remote_session_change | 25 | 3,800 |
| C-3 | session_context | 25 | 168 |
| C-3 | silent_turn_reminder | 1 | 39 |
| C-3 | structured_output | 1 | 0 |
