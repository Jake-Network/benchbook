# Benchmark cost breakdown

Written by `python -m bench.analyze_cost`. Every number is labelled. **Measured** numbers come from the API usage in the run's stream or from evals.jsonl. **Estimated** numbers are the chars/4 estimate of block text (`benchbook.core.tokens.estimate_tokens`). A measured increase of an agent's prompt between two model calls is split between the blocks that entered in between by their share of the estimate. That split is the only estimated part of a measured figure, and the `unsplit` column of section 4 shows how much needed none.

## Runs

| run | model calls (lead + subagents) | session tokens (measured) | lead tokens (measured) | prompt classes reconcile | all classes reconcile | usage source |
|---|---|---|---|---|---|---|
| C-1 | 13 + 269 | 3,626,663 | 350,040 | yes | yes | transcripts |

1 of 1 runs reconcile per-message usage with the final totals in every token class. 1 of 1 reconcile the three prompt classes, which is what the attribution below uses. Session tokens are the final result event's `modelUsage` (lead and subagents). Lead tokens are its `usage`, which covers the lead's own API calls only and is what `tokens total` in report.md shows. A stream message carries the output count from the start of its response, so output tokens reconcile only from saved transcripts.

## 1. Session totals per configuration

Mean per run. All measured.

| configuration | runs | session tokens | lead prompt tokens | subagent prompt tokens | output tokens | lead calls | subagent calls | subagents | first prompt of the lead | first prompt of a subagent |
|---|---|---|---|---|---|---|---|---|---|---|
| C | 1 | 3,626,663 | 339,850 | 3,180,387 | 106,426 | 13.0 | 269.0 | 24.0 | 12,191 | 7,705 |

Token classes of the session, mean per run (measured). Cache reads are billed at a fraction of the other input classes, so the token ratio between configurations is not their cost ratio.

| configuration | input | cache creation | cache read | output | cache read share | API cost (USD) |
|---|---|---|---|---|---|---|
| C | 564 | 251,843 | 3,267,830 | 106,426 | 90.1% | 2.0840 |

## 2. Prompt tokens by what was read

Mean per run, with the share of the configuration's prompt tokens. A block is counted once for every model call whose prompt contained it. Totals are measured; the split inside one increase is by character share.

| what | C |
|---|---|
| first prompt of the lead, read by each of its calls | 158,483 (4.5%) |
| first prompt of each subagent, read by each of its calls | 2,072,645 (58.9%) |
| benchbook check_tried | 192,508 (5.5%) |
| benchbook record_experiment | 229,162 (6.5%) |
| benchbook brief | 238,663 (6.8%) |
| benchbook tasks | 280,183 (8.0%) |
| benchbook other | 17,517 (0.5%) |
| evaluation Bash | 209,129 (5.9%) |
| other Bash | 3,556 (0.1%) |
| subagent delegation | 12,922 (0.4%) |
| subagent report | 81,687 (2.3%) |
| model text and thinking | 3,457 (0.1%) |
| skill and system text | 313 (0.0%) |
| other tool | 20,012 (0.6%) |
| **all prompt tokens (measured)** | 3,520,237 |

## 3. Model calls by what triggered them

Mean per run: model calls, and the prompt tokens those calls were billed (measured). A call is triggered by the tool calls of the response before it; a response with several kinds of tool call splits its follow-up call evenly between them.

| trigger | C |
|---|---|
| benchbook check_tried | 46.1 calls, 547,101 (15.5%) |
| benchbook record_experiment | 52.0 calls, 699,550 (19.9%) |
| benchbook brief | 11.3 calls, 121,130 (3.4%) |
| benchbook tasks | 44.3 calls, 546,432 (15.5%) |
| benchbook other | 4.2 calls, 129,109 (3.7%) |
| evaluation Bash | 93.1 calls, 1,140,712 (32.4%) |
| other Bash | 0.5 calls, 7,078 (0.2%) |
| subagent delegation | 3.0 calls, 92,447 (2.6%) |
| other tool | 0.5 calls, 7,078 (0.2%) |
| start of an agent | 25.0 calls, 197,111 (5.6%) |
| continuation without a tool call | 2.0 calls, 32,490 (0.9%) |

## 4. Context growth by block category

Mean per run. `estimated` is chars/4 of the blocks, `measured` is their share of the measured prompt increases, `unsplit` is the part of `measured` from increases with a single category.

| configuration | category | blocks | estimated tokens | measured tokens | unsplit | measured / estimated |
|---|---|---|---|---|---|---|
| C | benchbook check_tried | 198.0 | 8,850 | 30,231 | 276 | 3.42 |
| C | benchbook record_experiment | 220.0 | 14,532 | 53,401 | 11,248 | 3.67 |
| C | benchbook brief | 46.0 | 9,813 | 25,275 | 0 | 2.58 |
| C | benchbook tasks | 102.0 | 12,926 | 36,077 | 29,727 | 2.79 |
| C | benchbook other | 16.0 | 1,844 | 4,714 | 919 | 2.56 |
| C | evaluation Bash | 224.0 | 12,932 | 39,342 | 28,354 | 3.04 |
| C | other Bash | 2.0 | 35 | 296 | 0 | 8.47 |
| C | subagent delegation | 24.0 | 1,167 | 2,283 | 0 | 1.96 |
| C | subagent report | 24.0 | 7,036 | 13,771 | 0 | 1.96 |
| C | model text and thinking | 35.0 | 640 | 1,719 | 0 | 2.69 |
| C | skill and system text | 2.0 | 118 | 313 | 0 | 2.65 |
| C | other tool | 2.0 | 197 | 1,668 | 0 | 8.47 |

## 5. The lead's largest prompt

Mean per run: the first prompt plus the measured increases up to the largest prompt, split by character share.

| part | C |
|---|---|
| first prompt (measured) | 12,191 |
| benchbook brief | 1,428 |
| benchbook tasks | 4,961 |
| benchbook other | 4,714 |
| other Bash | 296 |
| subagent delegation | 2,283 |
| subagent report | 13,771 |
| model text and thinking | 163 |
| other tool | 1,668 |
| **largest prompt (measured)** | 41,475 |

## 6. Repeated and nearby evaluations

From evals.jsonl (measured). Each evaluation is compared with the ones that finished before it in the same run. `near` counts evaluations with no earlier identical config but an earlier one with the same non-numeric fields and every numeric field within the tolerance.

| run | evaluations | duplicate ratio | exact repeat | replicate | near at 10% | near at 25% | near at 50% |
|---|---|---|---|---|---|---|---|
| C-1 | 110 | 30.9% | 0 | 22 | 0 | 5 | 47 |

## 7. Evaluation and recording paths

Integrated receipts have matching evaluator and ledger records marked `exp_run`. Their share uses all evaluator receipts as the denominator. MCP calls count observed `check_tried` and `record_experiment` calls in saved transcripts, including retries. Unmatched evaluator receipts have no exact match in the arm's archived report, files, or ledger and handback notes. Scripted runs and missing evidence are marked unconfirmed where the recording path cannot be determined.

| run | evaluator receipts | integrated receipts (share) | MCP fallback calls | unmatched receipts |
|---|---|---|---|---|
| C-1 | 110 | 0 (0.0%) | 209 | 0 |

## Hypotheses (spec §10)

A verdict is computed from the stated measure: supported at 50% or more, contradicted below 20%, partly supported in between, undetermined when an input it needs is missing.

### Hypothesis 1: Recording and looking up spend agent turns: every attempt costs a separate check_tried and a separate record call.

**Verdict: undetermined** (prompt tokens of the model calls that follow check_tried or record_experiment, as a share of C's session-token gap over A: n/a).

- C made 99.0 check_tried and 110.0 record_experiment tool calls for 110.0 evaluations per run (measured). They were followed by 98.1 model calls, 2.1 tool calls per model call: the agents batch several lookups or records into one turn.
- Model calls triggered by check_tried or record_experiment: 98.1 of 282.0 per run (34.8%), billed 1,246,650 prompt tokens (34.4% of C's session tokens; measured).
- Model calls triggered by any benchbook tool: 157.9 per run (56.0%), billed 2,043,322 prompt tokens (56.3% of C's session tokens; measured).
- No A run among the inputs: the gap this hypothesis explains cannot be computed.

### Hypothesis 2: The exact hash misses nearby configurations; agents that read result files avoid similar configurations by eye.

**Verdict: contradicted** (near configs (within 25%) as a share of C's repeated or nearly repeated evaluations, set to zero when B has at least as many near configs as C: 18.5%).

- C per run: 0.0 exact repeats (same config, code and seed), 22.0 replicates (same config and code, a new seed) and 5.0 evaluations within 25% of an earlier config on every numeric field, out of 110.0 (measured from evals.jsonl).
- Of C's evaluations that repeat or nearly repeat an earlier one, 18.5% are near configs, which an exact hash cannot see; the rest have an identical config, which it does see.
- The benchmark's duplicate ratio (30.9% in C) counts an evaluation when its (config, code) occurs twice, whatever the seed: replicates raise it and near configs never do.
- Near configs per run by tolerance: 10%: C 0.0; 25%: C 5.0; 50%: C 47.0.

### Hypothesis 3: The brief grows the lead's context.

**Verdict: undetermined** (tokens of brief calls and results in the lead's largest prompt, as a share of the gap between C's and A's largest lead prompt: n/a).

- C's largest lead prompt: 41,475 tokens per run (measured), of which 12,191 were there at the first call (system prompt, tool definitions, the lead skill and the task).
- Of the growth after that, brief calls and results account for 1,428 tokens, all benchbook tool calls and results for 11,103, subagent reports for 13,771 (measured increases, split inside an increase by character share).
- No A run among the inputs: the gap this hypothesis explains cannot be computed.

## What these numbers do not cover

- System prompt, tool definitions, skill text and system reminders are not in the stream. They are inside each agent's first prompt (measured as a whole) and inside the increases, where they are split over the visible blocks or, with none, counted as `not in the stream`.
- Thinking is forwarded without its text, so its tokens are split over the visible blocks of the same increase.
- Output tokens are reported per session and per lead only. Blocks written after an agent's last model call (a subagent's closing report, the lead's structured output) were never part of a prompt and are left out of the tables; they come to C 3,181 estimated tokens per run.

### Injected context seen in the saved transcripts

Lines of type `attachment` by attachment type, summed over the lead and its subagents. `estimated` is chars/4 of the text the transcript records as rendered into the prompt (0 when it records none).

| run | attachment type | lines | estimated tokens |
|---|---|---|---|
| C-1 | agent_listing_delta | 1 | 592 |
| C-1 | budget_usd | 256 | 7,180 |
| C-1 | command_permissions | 1 | 0 |
| C-1 | credential_org | 25 | 0 |
| C-1 | date | 25 | 525 |
| C-1 | deferred_tools_delta | 1 | 293 |
| C-1 | deferred_tools_record | 99 | 0 |
| C-1 | environment | 25 | 5,550 |
| C-1 | hook_blocking_error | 2 | 190 |
| C-1 | mcp_instructions_delta | 25 | 5,450 |
| C-1 | model | 25 | 1,150 |
| C-1 | prompt_snapshot | 50 | 0 |
| C-1 | remote_session_change | 25 | 3,800 |
| C-1 | session_context | 25 | 167 |
| C-1 | silent_turn_reminder | 2 | 78 |
| C-1 | structured_output | 1 | 0 |
