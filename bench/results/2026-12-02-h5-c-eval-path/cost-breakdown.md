# Benchmark cost breakdown

Written by `python -m bench.analyze_cost`. Every number is labelled. **Measured** numbers come from the API usage in the run's stream or from evals.jsonl. **Estimated** numbers are the chars/4 estimate of block text (`benchbook.core.tokens.estimate_tokens`). A measured increase of an agent's prompt between two model calls is split between the blocks that entered in between by their share of the estimate. That split is the only estimated part of a measured figure, and the `unsplit` column of section 4 shows how much needed none.

## Runs

| run | model calls (lead + subagents) | session tokens (measured) | lead tokens (measured) | prompt classes reconcile | all classes reconcile | usage source |
|---|---|---|---|---|---|---|
| A-1 | 4 + 59 | 591,842 | 142,187 | yes | yes | transcripts |
| A-2 | 4 + 64 | 629,642 | 135,775 | yes | yes | transcripts |
| A-3 | 4 + 106 | 942,434 | 143,058 | yes | yes | transcripts |
| C-1 | 15 + 134 | 1,830,026 | 459,689 | yes | yes | transcripts |
| C-2 | 11 + 135 | 1,714,234 | 289,086 | yes | yes | transcripts |
| C-3 | 12 + 149 | 1,885,568 | 319,717 | yes | yes | transcripts |

6 of 6 runs reconcile per-message usage with the final totals in every token class. 6 of 6 reconcile the three prompt classes, which is what the attribution below uses. Session tokens are the final result event's `modelUsage` (lead and subagents). Lead tokens are its `usage`, which covers the lead's own API calls only and is what `tokens total` in report.md shows. A stream message carries the output count from the start of its response, so output tokens reconcile only from saved transcripts.

## Against an earlier batch

Mean per run. The earlier values are that batch's metrics.json; these are recomputed from the runs above with the same definitions (measured).

| configuration | metric | earlier | this batch | this / earlier |
|---|---|---|---|---|
| A | evaluations | 120 | 118.3 | 0.99 |
| A | duplicate ratio | 0.3361 | 0.3127 | 0.93 |
| A | lead context max (tokens) | 47,886 | 47,524 | 0.99 |
| A | tokens total (lead, as in report.md) | 143,132 | 140,340 | 0.98 |
| A | API cost (USD) | 1.109 | 1.159 | 1.05 |
| C | evaluations | 112 | 110.7 | 0.99 |
| C | duplicate ratio | 0.4048 | 0.3256 | 0.80 |
| C | lead context max (tokens) | 40,220 | 41,825 | 1.04 |
| C | tokens total (lead, as in report.md) | 387,455 | 356,164 | 0.92 |
| C | API cost (USD) | 2.035 | 1.11 | 0.55 |

## 1. Session totals per configuration

Mean per run. All measured.

| configuration | runs | session tokens | lead prompt tokens | subagent prompt tokens | output tokens | lead calls | subagent calls | subagents | first prompt of the lead | first prompt of a subagent |
|---|---|---|---|---|---|---|---|---|---|---|
| A | 3 | 721,306 | 112,721 | 536,772 | 71,813 | 4.0 | 76.3 | 24.0 | 8,624 | 5,798 |
| C | 3 | 1,809,943 | 345,381 | 1,415,105 | 49,456 | 12.7 | 139.3 | 24.0 | 12,540 | 7,823 |

Token classes of the session, mean per run (measured). Cache reads are billed at a fraction of the other input classes, so the token ratio between configurations is not their cost ratio.

| configuration | input | cache creation | cache read | output | cache read share | API cost (USD) |
|---|---|---|---|---|---|---|
| A | 161 | 129,024 | 520,308 | 71,813 | 72.1% | 1.1594 |
| C | 304 | 158,810 | 1,601,372 | 49,456 | 88.5% | 1.1096 |

## 2. Prompt tokens by what was read

Mean per run, with the share of the configuration's prompt tokens. A block is counted once for every model call whose prompt contained it. Totals are measured; the split inside one increase is by character share.

| what | A | C |
|---|---|---|
| first prompt of the lead, read by each of its calls | 34,496 (5.3%) | 158,835 (9.0%) |
| first prompt of each subagent, read by each of its calls | 443,146 (68.2%) | 1,090,005 (61.9%) |
| benchbook brief | 0 (0.0%) | 82,198 (4.7%) |
| benchbook claims | 0 (0.0%) | 870 (0.0%) |
| benchbook tasks | 0 (0.0%) | 179,741 (10.2%) |
| benchbook other | 0 (0.0%) | 13,486 (0.8%) |
| evaluation Bash | 93,106 (14.3%) | 82,345 (4.7%) |
| other Bash | 0 (0.0%) | 34,926 (2.0%) |
| subagent delegation | 18,764 (2.9%) | 13,317 (0.8%) |
| subagent report | 59,199 (9.1%) | 85,520 (4.9%) |
| model text and thinking | 781 (0.1%) | 2,283 (0.1%) |
| other tool | 0 (0.0%) | 16,961 (1.0%) |
| **all prompt tokens (measured)** | 649,493 | 1,760,486 |

## 3. Model calls by what triggered them

Mean per run: model calls, and the prompt tokens those calls were billed (measured). A call is triggered by the tool calls of the response before it; a response with several kinds of tool call splits its follow-up call evenly between them.

| trigger | A | C |
|---|---|---|
| benchbook brief | 0.0 calls, 0 (0.0%) | 12.2 calls, 137,453 (7.8%) |
| benchbook claims | 0.0 calls, 0 (0.0%) | 0.7 calls, 29,129 (1.7%) |
| benchbook tasks | 0.0 calls, 0 (0.0%) | 51.0 calls, 580,358 (33.0%) |
| benchbook other | 0.0 calls, 0 (0.0%) | 2.7 calls, 86,964 (4.9%) |
| evaluation Bash | 52.3 calls, 397,629 (61.2%) | 29.8 calls, 337,359 (19.2%) |
| other Bash | 0.0 calls, 0 (0.0%) | 27.0 calls, 281,574 (16.0%) |
| subagent delegation | 3.0 calls, 104,097 (16.0%) | 3.0 calls, 93,364 (5.3%) |
| other tool | 0.0 calls, 0 (0.0%) | 0.7 calls, 13,993 (0.8%) |
| start of an agent | 25.0 calls, 147,767 (22.8%) | 25.0 calls, 200,292 (11.4%) |

## 4. Context growth by block category

Mean per run. `estimated` is chars/4 of the blocks, `measured` is their share of the measured prompt increases, `unsplit` is the part of `measured` from increases with a single category.

| configuration | category | blocks | estimated tokens | measured tokens | unsplit | measured / estimated |
|---|---|---|---|---|---|---|
| A | evaluation Bash | 288.0 | 16,199 | 58,454 | 42,780 | 3.61 |
| A | subagent delegation | 24.0 | 4,735 | 9,319 | 0 | 1.97 |
| A | subagent report | 24.0 | 14,954 | 29,436 | 0 | 1.97 |
| A | model text and thinking | 24.3 | 221 | 557 | 0 | 2.52 |
| C | benchbook brief | 35.3 | 7,605 | 18,319 | 7,116 | 2.41 |
| C | benchbook claims | 2.0 | 143 | 417 | 0 | 2.92 |
| C | benchbook tasks | 102.0 | 16,703 | 40,848 | 38,941 | 2.45 |
| C | benchbook other | 10.0 | 1,182 | 3,121 | 1,278 | 2.64 |
| C | evaluation Bash | 167.3 | 12,963 | 35,955 | 7,968 | 2.77 |
| C | other Bash | 62.7 | 4,117 | 11,629 | 5,679 | 2.82 |
| C | subagent delegation | 24.0 | 1,167 | 2,273 | 0 | 1.95 |
| C | subagent report | 24.0 | 7,223 | 14,072 | 0 | 1.95 |
| C | model text and thinking | 36.0 | 266 | 728 | 0 | 2.73 |
| C | other tool | 2.7 | 199 | 1,514 | 0 | 7.60 |

## 5. The lead's largest prompt

Mean per run: the first prompt plus the measured increases up to the largest prompt, split by character share.

| part | A | C |
|---|---|---|
| first prompt (measured) | 8,624 | 12,540 |
| benchbook brief | 0 | 1,949 |
| benchbook claims | 0 | 417 |
| benchbook tasks | 0 | 5,427 |
| benchbook other | 0 | 3,121 |
| other Bash | 0 | 370 |
| subagent delegation | 9,319 | 2,273 |
| subagent report | 29,436 | 14,072 |
| model text and thinking | 144 | 141 |
| other tool | 0 | 1,514 |
| **largest prompt (measured)** | 47,524 | 41,825 |

## 6. Repeated and nearby evaluations

From evals.jsonl (measured). Each evaluation is compared with the ones that finished before it in the same run. `near` counts evaluations with no earlier identical config but an earlier one with the same non-numeric fields and every numeric field within the tolerance.

| run | evaluations | duplicate ratio | exact repeat | replicate | near at 10% | near at 25% | near at 50% |
|---|---|---|---|---|---|---|---|
| A-1 | 120 | 22.5% | 2 | 19 | 1 | 26 | 70 |
| A-2 | 115 | 51.3% | 4 | 43 | 4 | 10 | 32 |
| A-3 | 120 | 20.0% | 1 | 18 | 5 | 34 | 69 |
| C-1 | 104 | 45.2% | 0 | 37 | 0 | 4 | 31 |
| C-2 | 116 | 30.2% | 0 | 26 | 2 | 6 | 41 |
| C-3 | 112 | 22.3% | 0 | 18 | 1 | 15 | 43 |

## 7. Evaluation and recording paths

Integrated receipts have matching evaluator and ledger records marked `exp_run`. Their share uses all evaluator receipts as the denominator. MCP calls count observed `check_tried` and `record_experiment` calls in saved transcripts, including retries. Unmatched evaluator receipts have no exact match in the arm's archived report, files, or ledger and handback notes. Scripted runs and missing evidence are marked unconfirmed where the recording path cannot be determined.

| run | evaluator receipts | integrated receipts (share) | MCP fallback calls | unmatched receipts |
|---|---|---|---|---|
| A-1 | 120 | 0 (0.0%) | 0 | 0 |
| A-2 | 115 | 0 (0.0%) | 0 | 0 |
| A-3 | 120 | 0 (0.0%) | 0 | 0 |
| C-1 | 104 | 104 (100.0%) | 0 | 0 |
| C-2 | 116 | 116 (100.0%) | 0 | 0 |
| C-3 | 112 | 112 (100.0%) | 0 | 0 |

## Hypotheses (spec §10)

A verdict is computed from the stated measure: supported at 50% or more, contradicted below 20%, partly supported in between, undetermined when an input it needs is missing.

### Hypothesis 1: Recording and looking up spend agent turns: every attempt costs a separate check_tried and a separate record call.

**Verdict: contradicted** (prompt tokens of the model calls that follow check_tried or record_experiment, as a share of C's session-token gap over A: 0.0%).

- C made 0.0 check_tried and 0.0 record_experiment tool calls for 110.7 evaluations per run (measured). They were followed by 0.0 model calls, n/a tool calls per model call: close to one turn for each.
- Model calls triggered by check_tried or record_experiment: 0.0 of 152.0 per run (0.0%), billed 0 prompt tokens (0.0% of C's session tokens; measured).
- Model calls triggered by any benchbook tool: 66.5 per run (43.8%), billed 833,905 prompt tokens (46.1% of C's session tokens; measured).
- C used 1,088,637 more session tokens per run than A (1,809,943 against 721,306; measured). The calls that follow a lookup or a record account for 0.0% of that gap, the calls that follow any benchbook tool for 76.6%.
- Model calls per run: C 152.0, A 80.3. First prompt of a subagent: C 7,823, A 5,798 tokens (measured), read again by every one of its calls.

### Hypothesis 2: The exact hash misses nearby configurations; agents that read result files avoid similar configurations by eye.

**Verdict: partly supported** (near configs (within 25%) as a share of C's repeated or nearly repeated evaluations, set to zero when B has at least as many near configs as C: 23.6%).

- C per run: 0.0 exact repeats (same config, code and seed), 27.0 replicates (same config and code, a new seed) and 8.3 evaluations within 25% of an earlier config on every numeric field, out of 110.7 (measured from evals.jsonl).
- Of C's evaluations that repeat or nearly repeat an earlier one, 23.6% are near configs, which an exact hash cannot see; the rest have an identical config, which it does see.
- The benchmark's duplicate ratio (32.6% in C) counts an evaluation when its (config, code) occurs twice, whatever the seed: replicates raise it and near configs never do.
- Near configs per run by tolerance: 10%: A 3.3, C 1.0; 25%: A 23.3, C 8.3; 50%: A 57.0, C 38.3.

### Hypothesis 3: The brief grows the lead's context.

**Verdict: undetermined** (tokens of brief calls and results in the lead's largest prompt, as a share of the gap between C's and A's largest lead prompt: n/a).

- C's largest lead prompt: 41,825 tokens per run (measured), of which 12,540 were there at the first call (system prompt, tool definitions, the lead skill and the task).
- Of the growth after that, brief calls and results account for 1,949 tokens, all benchbook tool calls and results for 10,915, subagent reports for 14,072 (measured increases, split inside an increase by character share).
- C's largest lead prompt exceeds A's by -5,698 tokens (47,524 in A). The brief accounts for -34.2% of that gap, all benchbook tool calls and results for -191.5%, and the larger first prompt (+3,916 tokens) for -68.7%. The parts need not add up to the gap: A's lead prompt holds 29,436 tokens of subagent reports against C's 14,072.

## What these numbers do not cover

- System prompt, tool definitions, skill text and system reminders are not in the stream. They are inside each agent's first prompt (measured as a whole) and inside the increases, where they are split over the visible blocks or, with none, counted as `not in the stream`.
- Thinking is forwarded without its text, so its tokens are split over the visible blocks of the same increase.
- Output tokens are reported per session and per lead only. Blocks written after an agent's last model call (a subagent's closing report, the lead's structured output) were never part of a prompt and are left out of the tables; they come to A 19,723, C 3,669 estimated tokens per run.

### Injected context seen in the saved transcripts

Lines of type `attachment` by attachment type, summed over the lead and its subagents. `estimated` is chars/4 of the text the transcript records as rendered into the prompt (0 when it records none).

| run | attachment type | lines | estimated tokens |
|---|---|---|---|
| A-1 | agent_listing_delta | 25 | 9,800 |
| A-1 | budget_usd | 39 | 1,061 |
| A-1 | credential_org | 25 | 0 |
| A-1 | date | 25 | 525 |
| A-1 | deferred_tools_record | 21 | 0 |
| A-1 | environment | 25 | 5,525 |
| A-1 | model | 25 | 1,150 |
| A-1 | prompt_snapshot | 50 | 0 |
| A-1 | remote_session_change | 25 | 3,800 |
| A-1 | session_context | 25 | 167 |
| A-1 | structured_output | 1 | 0 |
| A-2 | agent_listing_delta | 25 | 9,800 |
| A-2 | budget_usd | 44 | 1,200 |
| A-2 | credential_org | 25 | 0 |
| A-2 | date | 25 | 525 |
| A-2 | deferred_tools_record | 6 | 0 |
| A-2 | environment | 25 | 5,525 |
| A-2 | model | 25 | 1,150 |
| A-2 | prompt_snapshot | 50 | 0 |
| A-2 | remote_session_change | 25 | 3,800 |
| A-2 | session_context | 25 | 167 |
| A-2 | structured_output | 1 | 0 |
| A-3 | agent_listing_delta | 25 | 9,800 |
| A-3 | budget_usd | 86 | 2,345 |
| A-3 | credential_org | 25 | 0 |
| A-3 | date | 25 | 525 |
| A-3 | deferred_tools_record | 67 | 0 |
| A-3 | environment | 25 | 5,525 |
| A-3 | model | 25 | 1,150 |
| A-3 | prompt_snapshot | 50 | 0 |
| A-3 | remote_session_change | 25 | 3,800 |
| A-3 | session_context | 25 | 167 |
| A-3 | structured_output | 1 | 0 |
| C-1 | agent_listing_delta | 1 | 592 |
| C-1 | budget_usd | 125 | 3,440 |
| C-1 | command_permissions | 1 | 0 |
| C-1 | credential_org | 25 | 0 |
| C-1 | date | 25 | 525 |
| C-1 | deferred_tools_delta | 1 | 293 |
| C-1 | deferred_tools_record | 51 | 0 |
| C-1 | environment | 25 | 5,525 |
| C-1 | mcp_instructions_delta | 25 | 5,450 |
| C-1 | model | 25 | 1,150 |
| C-1 | prompt_snapshot | 50 | 0 |
| C-1 | remote_session_change | 25 | 3,800 |
| C-1 | session_context | 25 | 167 |
| C-1 | silent_turn_reminder | 1 | 39 |
| C-1 | structured_output | 1 | 0 |
| C-2 | agent_listing_delta | 1 | 592 |
| C-2 | budget_usd | 122 | 3,422 |
| C-2 | command_permissions | 1 | 0 |
| C-2 | credential_org | 25 | 0 |
| C-2 | date | 25 | 525 |
| C-2 | deferred_tools_delta | 1 | 293 |
| C-2 | deferred_tools_record | 62 | 0 |
| C-2 | environment | 25 | 5,525 |
| C-2 | mcp_instructions_delta | 25 | 5,450 |
| C-2 | model | 25 | 1,150 |
| C-2 | prompt_snapshot | 50 | 0 |
| C-2 | remote_session_change | 25 | 3,800 |
| C-2 | session_context | 25 | 167 |
| C-2 | silent_turn_reminder | 1 | 39 |
| C-2 | structured_output | 1 | 0 |
| C-3 | agent_listing_delta | 1 | 592 |
| C-3 | budget_usd | 137 | 3,821 |
| C-3 | command_permissions | 1 | 0 |
| C-3 | credential_org | 25 | 0 |
| C-3 | date | 25 | 525 |
| C-3 | deferred_tools_delta | 1 | 293 |
| C-3 | deferred_tools_record | 56 | 0 |
| C-3 | environment | 25 | 5,525 |
| C-3 | mcp_instructions_delta | 25 | 5,450 |
| C-3 | model | 25 | 1,150 |
| C-3 | prompt_snapshot | 50 | 0 |
| C-3 | remote_session_change | 25 | 3,800 |
| C-3 | session_context | 25 | 167 |
| C-3 | silent_turn_reminder | 2 | 78 |
| C-3 | structured_output | 1 | 0 |
