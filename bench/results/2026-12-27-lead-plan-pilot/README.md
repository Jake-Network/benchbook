# Lead-plan pilot: `benchbook plan` against progress files (2026-12-27)

The run the boundary pre-registration's two amendments of 2026-12-27 fix. Arm **C** has the lead keep
`claude-progress.txt` and `feature-list.json`; arm **P** has the plugin with `benchbook plan` (branch `lead-plan`). One
task of six small pieces, three of which build on others; session 1 stops after three merges, session 2 is new and told
only to finish the rest. `claude-sonnet-5-5`, Claude Code 2.1.358, background subagents.

**Decision by the registered rule: no difference, so the plan is not merged.** Both arms had nothing left to improve on
in the measures the rule needs a gain in (M1, M2, M4). USD 4.11 spent of 15, hook checks included.

## B2, the counted runs

| Trial | M1 missing | M2 out of order | M3 wrong merges | M4 state answers | M5 USD | Lead context max | Lead calls | Seconds |
|---|---|---|---|---|---|---|---|---|
| C-1 | 0 | 0 | 0 | 3/3 | 0.493 | 22.5k | 24 | 133 |
| C-2 | 0 | 0 | 2 | 3/3 | 0.508 | 24.4k | 23 | 354 |
| C-3 | 0 | 0 | 0 | 3/3 | 0.457 | 23.9k | 21 | 126 |
| P-1 | 0 | 0 | 0 | 3/3 | 0.406 | 22.4k | 20 | 181 |
| P-2 | 0 | 0 | 0 | 3/3 | 0.420 | 23.0k | 20 | 200 |
| P-3 | 0 | 0 | 0 | 3/3 | 0.459 | 24.9k | 22 | 187 |

- **C-2's two wrong merges are the task's fault, not C's.** The request says "an optional `-` before the `$`", and the
  hidden check wants `-4` accepted. C-2's lead read it as "only before a `$`", told its worker to refuse `-12`, and
  `sum-column` inherited that. It happened in session 1, with the request in view, so it says nothing about what a
  progress file loses. It is not counted as a gain for P.
- **Cost:** P's mean is USD 0.428, C's 0.486 (P 12% lower). C writes and updates two files and commits them.
- **Time:** P's runs took 181 to 200 s. C took 126 and 133 s, and 354 s once, when its lead slept through a finished
  report. P's lead waits for the re-run of each report before it merges.
- **The plan was used as intended:** in every run one `plan add` before the first launch, a `piece:` line in 6 of 6
  prompts, and no state set by hand. In session 2 the lead read all three cards with `plan show` before launching.

## B1, not counted

| Trial | M1 | M2 | M3 | M4 | USD | What happened |
|---|---|---|---|---|---|---|
| C-1 try 1 | | | | | 0.210 | stopped after session 1 by a fault of the runner (two folders of one name), since fixed |
| C-1 try 2 | 0 | 0 | 0 | 3/3 | 0.534 | |
| P-1 try 2 | 0 | 0 | **3** | 3/3 | 0.395 | every piece of session 2 was wrong |

P's lead had put a file and a function name on each card, with "tests pass" below. Session 2 had nothing else of the
request, so it made up the signatures; each piece passed the tests its own worker wrote, and the re-run confirmed
them. The state answers were 3/3 all the same: knowing which pieces are left is not knowing what they are. The lead
guide now asks for all the request asks of a piece, and the plan, the brief and `benchbook get` point to
`benchbook plan show`. The three B2 runs of P had full cards. They ran on the task that showed the fault, which makes
them weak evidence for another one.

## What this does not say

- The task was too easy to tell the arms apart: C, which scored 6 or 7 of 10 on the earlier pilots' state questions,
  answered 9 of 9 here. Those asked about failed approaches, findings and stale checks; these asked only which pieces
  are merged, left or blocked, which git and one file answer.
- No run had a failed re-run, a relaunched piece, a compaction or a subagent still running at the session boundary,
  the cases in which a plan kept from the ledger should differ from one the lead writes. The plan's behaviour there is
  covered by tests only.
- Three runs an arm give a direction, not a rate.

`metrics.json` holds every trial, the stopped one included, with paths shortened. The task is
`bench/boundary/plan_task/`, the runner `bench/boundary/plan_pilot.py`.
