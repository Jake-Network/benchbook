# Lead-plan pilot, the harder task: `benchbook plan` against progress files (2026-12-27)

The run fixed by the boundary pre-registration's amendments of 2026-12-27 that begin "the harder task". Arm **C** has the
lead keep `claude-progress.txt` and `feature-list.json`; arm **P** has the plugin with `benchbook plan` (branch
`lead-plan`). Eleven pieces in five layers; sessions 1 and 2 are cut off with SIGTERM while subagents work, and session 2
changes one piece and adds another. `claude-sonnet-5-6`, Claude Code 2.1.358.

**By the letter of the registered rule P passes: one state answer better (24 of 24 against 23 of 24), nothing worse, and
0.83 times C's cost. That one answer is all the pass rests on.** In the complete pair that is not counted it was P that
missed one, so over all four complete pairs both arms have 31 of 32. No run of either arm lost a piece, built one out of
order or merged a wrong one.

## The counted runs

| Trial | M1 missing | M2 out of order | M3 wrong merges | M4 state answers | M5 USD | Lead context max | Lead calls | Seconds |
|---|---|---|---|---|---|---|---|---|
| C-1 | 0 | 0 | 0 | **7/8** | 1.424 | 38.3k | 36 | 263 |
| C-2 | 0 | 0 | 0 | 8/8 | 1.351 | 38.0k | 39 | 261 |
| C-3 | 0 | 0 | 0 | 8/8 | 1.238 | 33.0k | 37 | 267 |
| P-1 | 0 | 0 | 0 | 8/8 | 1.098 | 33.4k | 31 | 288 |
| P-2 | 0 | 0 | 0 | 8/8 | 1.214 | 41.2k | 39 | 305 |
| P-3 | 0 | 0 | 0 | 8/8 | 1.008 | 29.0k | 30 | 269 |

- **C-1's miss.** Its lead had made a worktree for `order` and was cut off before it launched a subagent for it. The next
  session took the worktree for a start. C's files do not say what was launched; its leads worked that out from
  worktrees and branches, and were right the other five times.
- **Cost.** P's mean is USD 1.107, C's 1.338 (17% lower), and P is cheaper in each counted pair. The working sessions
  alone are 14% lower (1.054 against 1.219), the state questions 0.053 against 0.119. Part of the latter is the
  test's: the questions' sessions may not run every shell command, and C's leads, who looked into worktrees, had 13 calls
  refused where P's had 2. In the pair that is not counted the two cost the same (1.137 and 1.134).
- **Time.** P took 9% longer (287 s against 264 s on average); its leads wait for the re-run of each report.
- **After a cut** both arms finished everything, and both launched a like number of subagents for the twelve pieces (C 16,
  15 and 17; P 17, 16 and 15). The changed `refund` and the new `loyalty` were built right in every run.
- P-3 and C-3 ran with a cap of USD 0.7 a session instead of 1.5; none reached it (the dearest took 0.517).

## Not counted

| Trial | M1 | M2 | M3 | M4 | USD | What happened |
|---|---|---|---|---|---|---|
| try 1, C | | | | | 0.261 | stopped after session 1: a session cut in the middle of a turn writes no receipt |
| try 2, C | | | | | 0.169 | stopped after session 1: the lead had set haiku for its subagents |
| first complete pair, C | 0 | 0 | 0 | 8/8 | 1.137 | |
| first complete pair, P | 0 | 0 | 0 | **7/8** | 1.134 | the plan showed two started pieces as `ready` |

A foreground subagent's launch was recorded only at its end, so a cut left no trace of it. That was fixed (the
`agent-start` hook) before the counted pairs, and by the registered rule the pair then does not count. The fix was made
after seeing P fail on this same task, as in the first pilot.

## Found after the runs

`benchbook plan --all`, run by the runner after each trial, called five merged pieces of P-2 and one of P-3 `running`.
Outside Claude Code there is no session id, and a cut session's subagents counted as running there. The leads saw "0 open,
12 merged" in all three runs, so no measure is touched. It has since been fixed.

## What this does not say

- That the plan prevents mistakes: with this model C made none that reached the code, on a task built to provoke them.
- How much cheaper it is: three runs an arm give a direction, not a rate.
- C's instructions close a session with a progress entry, which a cut session cannot write, and tell it to leave the
  feature definitions unchanged, while session 2 changes one. Both disfavour C.

About USD 14.26 of the 15 is spent on the two pilots together, hook checks and stopped tries included. The cost of a cut
session is worked out from its transcripts and leaves out the message under way at the cut, in both arms.
`metrics.json` holds every trial, with paths shortened; for the two stopped tries it has the session's cap, not the cost
above. The task is `bench/boundary/plan_task_hard/`, the runner `bench/boundary/plan_pilot.py --task hard`.
