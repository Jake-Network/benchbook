# Benchmark cost breakdown

Written by `python -m bench.analyze_cost`. Every number is labelled. **Measured** numbers come from the API usage in the run's stream or from evals.jsonl. **Estimated** numbers are the chars/4 estimate of block text (`benchbook.core.tokens.estimate_tokens`). A measured increase of an agent's prompt between two model calls is split between the blocks that entered in between by their share of the estimate. That split is the only estimated part of a measured figure, and the `unsplit` column of section 4 shows how much needed none.

## Runs

| run | model calls (lead + subagents) | session tokens (measured) | lead tokens (measured) | prompt classes reconcile | all classes reconcile | usage source |
|---|---|---|---|---|---|---|
| A-1 | 4 + 111 | 1,149,953 | 251,718 | yes | yes | transcripts |
| A-2 | 4 + 106 | 1,091,745 | 242,181 | yes | yes | transcripts |
| A-3 | 4 + 110 | 1,155,808 | 265,062 | yes | yes | transcripts |
| C-1 | 12 + 521 | 6,817,665 | 418,190 | yes | yes | transcripts |
| C-2 | 12 + 507 | 6,559,442 | 432,665 | yes | yes | transcripts |
| C-3 | 12 + 498 | 6,648,533 | 427,100 | yes | yes | transcripts |

6 of 6 runs reconcile per-message usage with the final totals in every token class. 6 of 6 reconcile the three prompt classes, which is what the attribution below uses. Session tokens are the final result event's `modelUsage` (lead and subagents). Lead tokens are its `usage`, which covers the lead's own API calls only and is what `tokens total` in report.md shows. A stream message carries the output count from the start of its response, so output tokens reconcile only from saved transcripts.

## Against an earlier batch

Mean per run. The earlier values are that batch's metrics.json; these are recomputed from the runs above with the same definitions (measured).

| configuration | metric | earlier | this batch | this / earlier |
|---|---|---|---|---|
| A | evaluations | 238.3 | 238 | 1.00 |
| A | duplicate ratio | 0.5342 | 0.5018 | 0.94 |
| A | lead context max (tokens) | 83,509 | 87,956 | 1.05 |
| A | tokens total (lead, as in report.md) | 241,078 | 252,987 | 1.05 |
| A | API cost (USD) | 2.266 | 2.217 | 0.98 |
| C | evaluations | 233.3 | 222.3 | 0.95 |
| C | duplicate ratio | 0.5025 | 0.5053 | 1.01 |
| C | lead context max (tokens) | 85,913 | 58,525 | 0.68 |
| C | tokens total (lead, as in report.md) | 1,057,520 | 425,985 | 0.40 |
| C | API cost (USD) | 4.252 | 3.907 | 0.92 |

## 1. Session totals per configuration

Mean per run. All measured.

| configuration | runs | session tokens | lead prompt tokens | subagent prompt tokens | output tokens | lead calls | subagent calls | subagents | first prompt of the lead | first prompt of a subagent |
|---|---|---|---|---|---|---|---|---|---|---|
| A | 3 | 1,132,502 | 195,236 | 796,787 | 140,478 | 4.0 | 109.0 | 47.7 | 9,001 | 6,178 |
| C | 3 | 6,675,213 | 409,222 | 6,059,472 | 206,519 | 12.0 | 508.7 | 48.0 | 12,524 | 7,707 |

Token classes of the session, mean per run (measured). Cache reads are billed at a fraction of the other input classes, so the token ratio between configurations is not their cost ratio.

| configuration | input | cache creation | cache read | output | cache read share | API cost (USD) |
|---|---|---|---|---|---|---|
| A | 226 | 245,316 | 746,482 | 140,478 | 65.9% | 2.2172 |
| C | 1,041 | 464,200 | 6,003,453 | 206,519 | 89.9% | 3.9072 |

## 2. Prompt tokens by what was read

Mean per run, with the share of the configuration's prompt tokens. A block is counted once for every model call whose prompt contained it. Totals are measured; the split inside one increase is by character share.

| what | A | C |
|---|---|---|
| first prompt of the lead, read by each of its calls | 36,004 (3.6%) | 150,288 (2.3%) |
| first prompt of each subagent, read by each of its calls | 673,724 (67.9%) | 3,920,294 (60.6%) |
| benchbook check_tried | 0 (0.0%) | 345,287 (5.3%) |
| benchbook record_experiment | 0 (0.0%) | 434,250 (6.7%) |
| benchbook brief | 0 (0.0%) | 418,732 (6.5%) |
| benchbook tasks | 0 (0.0%) | 552,701 (8.5%) |
| benchbook other | 0 (0.0%) | 12,152 (0.2%) |
| evaluation Bash | 122,700 (12.4%) | 432,372 (6.7%) |
| other Bash | 0 (0.0%) | 8,605 (0.1%) |
| subagent delegation | 41,910 (4.2%) | 22,726 (0.4%) |
| subagent report | 117,323 (11.8%) | 139,456 (2.2%) |
| model text and thinking | 363 (0.0%) | 13,618 (0.2%) |
| skill and system text | 0 (0.0%) | 2,194 (0.0%) |
| other tool | 0 (0.0%) | 16,021 (0.2%) |
| **all prompt tokens (measured)** | 992,024 | 6,468,694 |

## 3. Model calls by what triggered them

Mean per run: model calls, and the prompt tokens those calls were billed (measured). A call is triggered by the tool calls of the response before it; a response with several kinds of tool call splits its follow-up call evenly between them.

| trigger | A | C |
|---|---|---|
| benchbook check_tried | 0.0 calls, 0 (0.0%) | 76.8 calls, 909,157 (14.1%) |
| benchbook record_experiment | 0.0 calls, 0 (0.0%) | 100.8 calls, 1,372,152 (21.2%) |
| benchbook brief | 0.0 calls, 0 (0.0%) | 24.4 calls, 263,612 (4.1%) |
| benchbook tasks | 0.0 calls, 0 (0.0%) | 92.5 calls, 1,147,261 (17.7%) |
| benchbook other | 0.0 calls, 0 (0.0%) | 2.9 calls, 120,781 (1.9%) |
| evaluation Bash | 61.3 calls, 502,301 (50.6%) | 154.4 calls, 1,888,100 (29.2%) |
| other Bash | 0.0 calls, 0 (0.0%) | 3.0 calls, 32,301 (0.5%) |
| subagent delegation | 3.0 calls, 186,235 (18.8%) | 3.0 calls, 131,378 (2.0%) |
| other tool | 0.0 calls, 0 (0.0%) | 0.5 calls, 7,290 (0.1%) |
| start of an agent | 48.7 calls, 303,488 (30.6%) | 49.0 calls, 382,460 (5.9%) |
| continuation without a tool call | 0.0 calls, 0 (0.0%) | 13.3 calls, 214,201 (3.3%) |

## 4. Context growth by block category

Mean per run. `estimated` is chars/4 of the blocks, `measured` is their share of the measured prompt increases, `unsplit` is the part of `measured` from increases with a single category.

| configuration | category | blocks | estimated tokens | measured tokens | unsplit | measured / estimated |
|---|---|---|---|---|---|---|
| A | evaluation Bash | 476.7 | 28,824 | 109,593 | 94,280 | 3.80 |
| A | subagent delegation | 47.7 | 10,467 | 20,657 | 0 | 1.97 |
| A | subagent report | 47.7 | 29,500 | 58,299 | 0 | 1.98 |
| A | model text and thinking | 18.7 | 105 | 319 | 0 | 3.05 |
| C | benchbook check_tried | 333.3 | 15,963 | 53,810 | 3,114 | 3.37 |
| C | benchbook record_experiment | 444.7 | 29,040 | 103,964 | 32,974 | 3.58 |
| C | benchbook brief | 87.3 | 18,996 | 47,804 | 5,350 | 2.52 |
| C | benchbook tasks | 198.0 | 27,453 | 73,713 | 68,515 | 2.69 |
| C | benchbook other | 12.0 | 956 | 2,481 | 841 | 2.60 |
| C | evaluation Bash | 458.0 | 26,543 | 82,524 | 41,132 | 3.11 |
| C | other Bash | 12.0 | 177 | 844 | 0 | 4.77 |
| C | subagent delegation | 48.0 | 2,343 | 4,551 | 0 | 1.94 |
| C | subagent report | 48.0 | 13,618 | 26,461 | 0 | 1.94 |
| C | model text and thinking | 99.0 | 2,903 | 8,170 | 0 | 2.81 |
| C | skill and system text | 13.3 | 787 | 2,194 | 0 | 2.79 |
| C | other tool | 2.0 | 197 | 1,456 | 0 | 7.39 |

## 5. The lead's largest prompt

Mean per run: the first prompt plus the measured increases up to the largest prompt, split by character share.

| part | A | C |
|---|---|---|
| first prompt (measured) | 9,001 | 12,524 |
| benchbook brief | 0 | 1,957 |
| benchbook tasks | 0 | 8,377 |
| benchbook other | 0 | 2,481 |
| other Bash | 0 | 599 |
| subagent delegation | 20,657 | 4,551 |
| subagent report | 58,299 | 26,461 |
| model text and thinking | 0 | 118 |
| other tool | 0 | 1,456 |
| **largest prompt (measured)** | 87,956 | 58,525 |

## 6. Repeated and nearby evaluations

From evals.jsonl (measured). Each evaluation is compared with the ones that finished before it in the same run. `near` counts evaluations with no earlier identical config but an earlier one with the same non-numeric fields and every numeric field within the tolerance.

| run | evaluations | duplicate ratio | exact repeat | replicate | near at 10% | near at 25% | near at 50% |
|---|---|---|---|---|---|---|---|
| A-1 | 236 | 47.5% | 1 | 87 | 6 | 37 | 112 |
| A-2 | 238 | 71.4% | 2 | 141 | 0 | 4 | 44 |
| A-3 | 240 | 31.7% | 3 | 53 | 2 | 50 | 139 |
| C-1 | 229 | 68.6% | 0 | 121 | 0 | 9 | 45 |
| C-2 | 199 | 38.7% | 0 | 61 | 0 | 14 | 73 |
| C-3 | 239 | 44.4% | 0 | 82 | 0 | 19 | 106 |

## Hypotheses (spec §10)

A verdict is computed from the stated measure: supported at 50% or more, contradicted below 20%, partly supported in between, undetermined when an input it needs is missing.

### Hypothesis 1: Recording and looking up spend agent turns: every attempt costs a separate check_tried and a separate record call.

**Verdict: partly supported** (prompt tokens of the model calls that follow check_tried or record_experiment, as a share of C's session-token gap over A: 41.2%).

- C made 166.7 check_tried and 222.3 record_experiment tool calls for 222.3 evaluations per run (measured). They were followed by 177.6 model calls, 2.2 tool calls per model call: the agents batch several lookups or records into one turn.
- Model calls triggered by check_tried or record_experiment: 177.6 of 520.7 per run (34.1%), billed 2,281,309 prompt tokens (34.2% of C's session tokens; measured).
- Model calls triggered by any benchbook tool: 297.4 per run (57.1%), billed 3,812,964 prompt tokens (57.1% of C's session tokens; measured).
- C used 5,542,711 more session tokens per run than A (6,675,213 against 1,132,502; measured). The calls that follow a lookup or a record account for 41.2% of that gap, the calls that follow any benchbook tool for 68.8%.
- Model calls per run: C 520.7, A 113.0. First prompt of a subagent: C 7,707, A 6,178 tokens (measured), read again by every one of its calls.

### Hypothesis 2: The exact hash misses nearby configurations; agents that read result files avoid similar configurations by eye.

**Verdict: contradicted** (near configs (within 25%) as a share of C's repeated or nearly repeated evaluations, set to zero when B has at least as many near configs as C: 13.7%).

- C per run: 0.0 exact repeats (same config, code and seed), 88.0 replicates (same config and code, a new seed) and 14.0 evaluations within 25% of an earlier config on every numeric field, out of 222.3 (measured from evals.jsonl).
- Of C's evaluations that repeat or nearly repeat an earlier one, 13.7% are near configs, which an exact hash cannot see; the rest have an identical config, which it does see.
- The benchmark's duplicate ratio (50.5% in C) counts an evaluation when its (config, code) occurs twice, whatever the seed: replicates raise it and near configs never do.
- Near configs per run by tolerance: 10%: A 2.7, C 0.0; 25%: A 30.3, C 14.0; 50%: A 98.3, C 74.7.

### Hypothesis 3: The brief grows the lead's context.

**Verdict: undetermined** (tokens of brief calls and results in the lead's largest prompt, as a share of the gap between C's and A's largest lead prompt: n/a).

- C's largest lead prompt: 58,525 tokens per run (measured), of which 12,524 were there at the first call (system prompt, tool definitions, the lead skill and the task).
- Of the growth after that, brief calls and results account for 1,957 tokens, all benchbook tool calls and results for 12,816, subagent reports for 26,461 (measured increases, split inside an increase by character share).
- C's largest lead prompt exceeds A's by -29,431 tokens (87,956 in A). The brief accounts for -6.6% of that gap, all benchbook tool calls and results for -43.5%, and the larger first prompt (+3,523 tokens) for -12.0%. The parts need not add up to the gap: A's lead prompt holds 58,299 tokens of subagent reports against C's 26,461.

## What these numbers do not cover

- System prompt, tool definitions, skill text and system reminders are not in the stream. They are inside each agent's first prompt (measured as a whole) and inside the increases, where they are split over the visible blocks or, with none, counted as `not in the stream`.
- Thinking is forwarded without its text, so its tokens are split over the visible blocks of the same increase.
- Output tokens are reported per session and per lead only. Blocks written after an agent's last model call (a subagent's closing report, the lead's structured output) were never part of a prompt and are left out of the tables; they come to A 38,843, C 5,772 estimated tokens per run.

### Injected context seen in the saved transcripts

Lines of type `attachment` by attachment type, summed over the lead and its subagents. `estimated` is chars/4 of the text the transcript records as rendered into the prompt (0 when it records none).

| run | attachment type | lines | estimated tokens |
|---|---|---|---|
| A-1 | agent_listing_delta | 48 | 20,448 |
| A-1 | budget_usd | 68 | 1,868 |
| A-1 | credential_org | 48 | 0 |
| A-1 | date | 48 | 1,008 |
| A-1 | deferred_tools_record | 46 | 0 |
| A-1 | environment | 48 | 10,608 |
| A-1 | model | 48 | 2,208 |
| A-1 | prompt_snapshot | 96 | 0 |
| A-1 | remote_session_change | 48 | 7,296 |
| A-1 | session_context | 48 | 168 |
| A-1 | structured_output | 1 | 0 |
| A-2 | agent_listing_delta | 49 | 20,874 |
| A-2 | budget_usd | 62 | 1,734 |
| A-2 | credential_org | 49 | 0 |
| A-2 | date | 49 | 1,029 |
| A-2 | deferred_tools_record | 42 | 0 |
| A-2 | environment | 49 | 10,829 |
| A-2 | model | 49 | 2,254 |
| A-2 | prompt_snapshot | 98 | 0 |
| A-2 | remote_session_change | 49 | 7,448 |
| A-2 | session_context | 49 | 168 |
| A-2 | structured_output | 1 | 0 |
| A-3 | agent_listing_delta | 49 | 20,874 |
| A-3 | budget_usd | 66 | 1,864 |
| A-3 | credential_org | 49 | 0 |
| A-3 | date | 49 | 1,029 |
| A-3 | deferred_tools_record | 45 | 0 |
| A-3 | environment | 49 | 10,829 |
| A-3 | model | 49 | 2,254 |
| A-3 | prompt_snapshot | 98 | 0 |
| A-3 | remote_session_change | 49 | 7,448 |
| A-3 | session_context | 49 | 168 |
| A-3 | structured_output | 1 | 0 |
| C-1 | agent_listing_delta | 1 | 626 |
| C-1 | budget_usd | 472 | 13,486 |
| C-1 | command_permissions | 1 | 0 |
| C-1 | credential_org | 49 | 0 |
| C-1 | date | 49 | 1,029 |
| C-1 | deferred_tools_delta | 1 | 293 |
| C-1 | deferred_tools_record | 196 | 0 |
| C-1 | environment | 49 | 10,829 |
| C-1 | hook_blocking_error | 13 | 1,235 |
| C-1 | mcp_instructions_delta | 49 | 10,682 |
| C-1 | model | 49 | 2,254 |
| C-1 | prompt_snapshot | 98 | 0 |
| C-1 | remote_session_change | 49 | 7,448 |
| C-1 | session_context | 49 | 168 |
| C-1 | silent_turn_reminder | 1 | 39 |
| C-1 | structured_output | 1 | 0 |
| C-2 | agent_listing_delta | 1 | 626 |
| C-2 | budget_usd | 462 | 13,483 |
| C-2 | command_permissions | 1 | 0 |
| C-2 | credential_org | 49 | 0 |
| C-2 | date | 49 | 1,029 |
| C-2 | deferred_tools_delta | 1 | 293 |
| C-2 | deferred_tools_record | 187 | 0 |
| C-2 | environment | 49 | 10,829 |
| C-2 | hook_blocking_error | 9 | 855 |
| C-2 | mcp_instructions_delta | 49 | 10,682 |
| C-2 | model | 49 | 2,254 |
| C-2 | prompt_snapshot | 98 | 0 |
| C-2 | remote_session_change | 49 | 7,448 |
| C-2 | session_context | 49 | 168 |
| C-2 | silent_turn_reminder | 1 | 39 |
| C-2 | structured_output | 1 | 0 |
| C-3 | agent_listing_delta | 1 | 626 |
| C-3 | budget_usd | 444 | 12,964 |
| C-3 | command_permissions | 1 | 0 |
| C-3 | credential_org | 49 | 0 |
| C-3 | date | 49 | 1,029 |
| C-3 | deferred_tools_delta | 1 | 293 |
| C-3 | deferred_tools_record | 208 | 0 |
| C-3 | environment | 49 | 10,829 |
| C-3 | hook_blocking_error | 18 | 1,710 |
| C-3 | mcp_instructions_delta | 49 | 10,682 |
| C-3 | model | 49 | 2,254 |
| C-3 | prompt_snapshot | 98 | 0 |
| C-3 | remote_session_change | 49 | 7,448 |
| C-3 | session_context | 49 | 168 |
| C-3 | silent_turn_reminder | 1 | 39 |
| C-3 | structured_output | 1 | 0 |
