# Benchmark cost breakdown

Written by `python -m bench.analyze_cost`. Every number is labelled. **Measured** numbers come from the API usage in the run's stream or from evals.jsonl. **Estimated** numbers are the chars/4 estimate of block text (`benchbook.core.tokens.estimate_tokens`). A measured increase of an agent's prompt between two model calls is split between the blocks that entered in between by their share of the estimate. That split is the only estimated part of a measured figure, and the `unsplit` column of section 4 shows how much needed none.

## Runs

| run | model calls (lead + subagents) | session tokens (measured) | lead tokens (measured) | prompt classes reconcile | all classes reconcile | usage source |
|---|---|---|---|---|---|---|
| C-1 | 11 + 141 | 1,752,433 | 279,818 | yes | yes | transcripts |

1 of 1 runs reconcile per-message usage with the final totals in every token class. 1 of 1 reconcile the three prompt classes, which is what the attribution below uses. Session tokens are the final result event's `modelUsage` (lead and subagents). Lead tokens are its `usage`, which covers the lead's own API calls only and is what `tokens total` in report.md shows. A stream message carries the output count from the start of its response, so output tokens reconcile only from saved transcripts.

## 1. Session totals per configuration

Mean per run. All measured.

| configuration | runs | session tokens | lead prompt tokens | subagent prompt tokens | output tokens | lead calls | subagent calls | subagents | first prompt of the lead | first prompt of a subagent |
|---|---|---|---|---|---|---|---|---|---|---|
| C | 1 | 1,752,433 | 269,800 | 1,433,138 | 49,495 | 11.0 | 141.0 | 24.0 | 12,533 | 7,825 |

Token classes of the session, mean per run (measured). Cache reads are billed at a fraction of the other input classes, so the token ratio between configurations is not their cost ratio.

| configuration | input | cache creation | cache read | output | cache read share | API cost (USD) |
|---|---|---|---|---|---|---|
| C | 304 | 154,832 | 1,547,802 | 49,495 | 88.3% | 1.0892 |

## 2. Prompt tokens by what was read

Mean per run, with the share of the configuration's prompt tokens. A block is counted once for every model call whose prompt contained it. Totals are measured; the split inside one increase is by character share.

| what | C |
|---|---|
| first prompt of the lead, read by each of its calls | 137,863 (8.1%) |
| first prompt of each subagent, read by each of its calls | 1,103,325 (64.8%) |
| benchbook brief | 90,148 (5.3%) |
| benchbook tasks | 166,619 (9.8%) |
| benchbook other | 3,122 (0.2%) |
| evaluation Bash | 66,691 (3.9%) |
| other Bash | 47,670 (2.8%) |
| subagent delegation | 9,940 (0.6%) |
| subagent report | 66,119 (3.9%) |
| model text and thinking | 2,422 (0.1%) |
| other tool | 9,020 (0.5%) |
| **all prompt tokens (measured)** | 1,702,938 |

## 3. Model calls by what triggered them

Mean per run: model calls, and the prompt tokens those calls were billed (measured). A call is triggered by the tool calls of the response before it; a response with several kinds of tool call splits its follow-up call evenly between them.

| trigger | C |
|---|---|
| benchbook brief | 16.5 calls, 196,288 (11.5%) |
| benchbook tasks | 51.0 calls, 579,088 (34.0%) |
| benchbook other | 1.0 calls, 27,176 (1.6%) |
| evaluation Bash | 22.5 calls, 255,314 (15.0%) |
| other Bash | 32.5 calls, 346,374 (20.3%) |
| subagent delegation | 3.0 calls, 91,515 (5.4%) |
| other tool | 0.5 calls, 6,850 (0.4%) |
| start of an agent | 25.0 calls, 200,333 (11.8%) |

## 4. Context growth by block category

Mean per run. `estimated` is chars/4 of the blocks, `measured` is their share of the measured prompt increases, `unsplit` is the part of `measured` from increases with a single category.

| configuration | category | blocks | estimated tokens | measured tokens | unsplit | measured / estimated |
|---|---|---|---|---|---|---|
| C | benchbook brief | 44.0 | 9,351 | 22,391 | 10,630 | 2.39 |
| C | benchbook tasks | 102.0 | 15,609 | 38,996 | 37,117 | 2.50 |
| C | benchbook other | 4.0 | 315 | 767 | 0 | 2.43 |
| C | evaluation Bash | 124.0 | 11,104 | 29,481 | 2,011 | 2.65 |
| C | other Bash | 74.0 | 7,473 | 19,180 | 4,589 | 2.57 |
| C | subagent delegation | 24.0 | 1,167 | 2,302 | 0 | 1.97 |
| C | subagent report | 24.0 | 7,545 | 14,885 | 0 | 1.97 |
| C | model text and thinking | 45.0 | 332 | 882 | 0 | 2.66 |
| C | other tool | 2.0 | 123 | 902 | 0 | 7.33 |

## 5. The lead's largest prompt

Mean per run: the first prompt plus the measured increases up to the largest prompt, split by character share.

| part | C |
|---|---|
| first prompt (measured) | 12,533 |
| benchbook brief | 2,736 |
| benchbook tasks | 5,539 |
| benchbook other | 767 |
| other Bash | 264 |
| subagent delegation | 2,302 |
| subagent report | 14,885 |
| model text and thinking | 96 |
| other tool | 902 |
| **largest prompt (measured)** | 40,024 |

## 6. Repeated and nearby evaluations

From evals.jsonl (measured). Each evaluation is compared with the ones that finished before it in the same run. `near` counts evaluations with no earlier identical config but an earlier one with the same non-numeric fields and every numeric field within the tolerance.

| run | evaluations | duplicate ratio | exact repeat | replicate | near at 10% | near at 25% | near at 50% |
|---|---|---|---|---|---|---|---|
| C-1 | 120 | 36.7% | 0 | 34 | 0 | 16 | 50 |

## 7. Evaluation and recording paths

Integrated receipts have matching evaluator and ledger records marked `exp_run`. Their share uses all evaluator receipts as the denominator. MCP calls count observed `check_tried` and `record_experiment` calls in saved transcripts, including retries. Unmatched evaluator receipts have no exact match in the arm's archived report, files, or ledger and handback notes. Scripted runs and missing evidence are marked unconfirmed where the recording path cannot be determined.

| run | evaluator receipts | integrated receipts (share) | MCP fallback calls | unmatched receipts |
|---|---|---|---|---|
| C-1 | 120 | 120 (100.0%) | 0 | 0 |

## Hypotheses (spec §10)

A verdict is computed from the stated measure: supported at 50% or more, contradicted below 20%, partly supported in between, undetermined when an input it needs is missing.

### Hypothesis 1: Recording and looking up spend agent turns: every attempt costs a separate check_tried and a separate record call.

**Verdict: undetermined** (prompt tokens of the model calls that follow check_tried or record_experiment, as a share of C's session-token gap over A: n/a).

- C made 0.0 check_tried and 0.0 record_experiment tool calls for 120.0 evaluations per run (measured). They were followed by 0.0 model calls, n/a tool calls per model call: close to one turn for each.
- Model calls triggered by check_tried or record_experiment: 0.0 of 152.0 per run (0.0%), billed 0 prompt tokens (0.0% of C's session tokens; measured).
- Model calls triggered by any benchbook tool: 68.5 per run (45.1%), billed 802,552 prompt tokens (45.8% of C's session tokens; measured).
- No A run among the inputs: the gap this hypothesis explains cannot be computed.

### Hypothesis 2: The exact hash misses nearby configurations; agents that read result files avoid similar configurations by eye.

**Verdict: partly supported** (near configs (within 25%) as a share of C's repeated or nearly repeated evaluations, set to zero when B has at least as many near configs as C: 32.0%).

- C per run: 0.0 exact repeats (same config, code and seed), 34.0 replicates (same config and code, a new seed) and 16.0 evaluations within 25% of an earlier config on every numeric field, out of 120.0 (measured from evals.jsonl).
- Of C's evaluations that repeat or nearly repeat an earlier one, 32.0% are near configs, which an exact hash cannot see; the rest have an identical config, which it does see.
- The benchmark's duplicate ratio (36.7% in C) counts an evaluation when its (config, code) occurs twice, whatever the seed: replicates raise it and near configs never do.
- Near configs per run by tolerance: 10%: C 0.0; 25%: C 16.0; 50%: C 50.0.

### Hypothesis 3: The brief grows the lead's context.

**Verdict: undetermined** (tokens of brief calls and results in the lead's largest prompt, as a share of the gap between C's and A's largest lead prompt: n/a).

- C's largest lead prompt: 40,024 tokens per run (measured), of which 12,533 were there at the first call (system prompt, tool definitions, the lead skill and the task).
- Of the growth after that, brief calls and results account for 2,736 tokens, all benchbook tool calls and results for 9,042, subagent reports for 14,885 (measured increases, split inside an increase by character share).
- No A run among the inputs: the gap this hypothesis explains cannot be computed.

## What these numbers do not cover

- System prompt, tool definitions, skill text and system reminders are not in the stream. They are inside each agent's first prompt (measured as a whole) and inside the increases, where they are split over the visible blocks or, with none, counted as `not in the stream`.
- Thinking is forwarded without its text, so its tokens are split over the visible blocks of the same increase.
- Output tokens are reported per session and per lead only. Blocks written after an agent's last model call (a subagent's closing report, the lead's structured output) were never part of a prompt and are left out of the tables; they come to C 3,922 estimated tokens per run.

### Injected context seen in the saved transcripts

Lines of type `attachment` by attachment type, summed over the lead and its subagents. `estimated` is chars/4 of the text the transcript records as rendered into the prompt (0 when it records none).

| run | attachment type | lines | estimated tokens |
|---|---|---|---|
| C-1 | agent_listing_delta | 1 | 592 |
| C-1 | budget_usd | 128 | 3,530 |
| C-1 | command_permissions | 1 | 0 |
| C-1 | credential_org | 25 | 0 |
| C-1 | date | 25 | 525 |
| C-1 | deferred_tools_delta | 1 | 293 |
| C-1 | deferred_tools_record | 51 | 0 |
| C-1 | environment | 25 | 5,550 |
| C-1 | mcp_instructions_delta | 25 | 5,450 |
| C-1 | model | 25 | 1,150 |
| C-1 | prompt_snapshot | 50 | 0 |
| C-1 | remote_session_change | 25 | 3,800 |
| C-1 | session_context | 25 | 167 |
| C-1 | silent_turn_reminder | 1 | 39 |
| C-1 | structured_output | 1 | 0 |
