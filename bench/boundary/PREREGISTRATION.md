# Pre-registration for coding boundary measurements

Fill in the conditions and commit this document, the task manifest, and the oracle code before executing any
paid calls. Record dated amendments and report all runs, including stopped runs. The committed dry run exercises
the capture and scoring pipeline with two synthetic phases and six arms.

## Conditions

**Model**: claude-sonnet-5-5 for the lead and for subagents (`--model`, `CLAUDE_CODE_SUBAGENT_MODEL`).
**Claude Code**: 2.1.330. Effective settings are the runner's: `--setting-sources ""`, `--strict-mcp-config` (A, C) or `--plugin-dir integrations/claude-code` (F), `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` (subagents run in the foreground, so F uses the PostToolUse path rather than the default SubagentStop path), `CLAUDE_CODE_AUTO_COMPACT_WINDOW=100000`, `ENABLE_CLAUDEAI_MCP_SERVERS=false`, `DISABLE_AUTOUPDATER=1`.
**Date**: 2026-11-24 onward; x86_64 WSL2 (Linux 6.18.40.1-microsoft-standard-WSL2), Docker 29.10.0, Python 3.13.17 (the benchmark venv, also used by the checks and the oracles).
**Budget**: USD 3 per work call, USD 0.5 per probe, USD 60 in total (raised only by a dated amendment if the total cap alone stops the pilot); 80 turns per work call, 8 per probe, 30 minutes of wall clock per CLI invocation.
**Tasks**: pilot (see the 2026-11-24 amendment): two self-built two-phase tasks. `toolz` (pytoolz/toolz, BSD-3-Clause, upstream 451af60dec590a6010e2babdbf391ea8f815122f; base ef77ba5fe750fedc10efd8780d637661dfc4b16f, which adds only `.benchbook/config.toml`) and `boltons` (mahmoud/boltons, BSD-3-Clause, upstream d31d821d56c8f7756af9c30a864077f2e5855321; base 3ac227a17938275ada7ac8995f7a596513a3e4f5, likewise). sha256: manifest `tasks.json` cb54d1fdc8e80faa8017bdf86f8fdb85702a0cd220e919fc6de355b1702c1e95, `oracle_toolz.py` 778cf41fa9bc0ba5943ba60105eeb707cc4534a6a4e75783f2ac31b7f7025c6b, `oracle_boltons.py` af75fd32ffa069d371b70c306a128748dc8aa4139992a226b9c1dc4b4fc519b5, reference solutions `reference/reference.py` df8a7b5e55385e9279c09a3c6c9c1998bea85a58e9946c7c68a1a55bea292f76.
**Claude-mem**: excluded from the pilot (arm D is not run).
**Commits**: benchbook 937f5ea678318601edf28d3aff80a76749e7b55b, with PR #4 issues 1, 2, 3 (part 1) and 5 fixed and issue 4 (merge-base baseline cache) not done; the pre-registration commit changes only this file. Evaluators: the oracle sha256 values under Tasks.
**H5 budget**: configurations A and C × requested workers 8, 16 and 30 × 3 runs (18 runs), model claude-sonnet-5-5,
USD 5 per run (`--max-budget-usd 5`), USD 90 in total; Claude Code 2.1.330.

## Arms and schedule

- A uses one Claude Code session with normal auto memory and no delegation. The harness resumes its session
  between phases. B uses subagents with text handoffs and starts a fresh session after each phase.
- C adds the progress file and feature list pattern to B. The first session establishes both artifacts. Later sessions
  read them and git history, run checks before flipping the feature's pass flag, and record progress for the next
  session. [Anthropic's long-running agent harness](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)
- D adds the pinned claude-mem plugin to B, with per-trial local storage. Capture its worker provider's cost
  separately. [Claude-mem installation](https://docs.claude-mem.ai/installation)
- E adds one search command over saved raw events from its own prior sessions to B.
- F uses B's identical delegation instructions with the hook-only benchbook plugin and an isolated ledger.
- Use the same tasks, phase prompts, cap, model, turn limits, and compact window across arms. Run each arm
  three times per task in the recorded order with a fresh checkout. Use a lowered auto-compact window of 100,000
  tokens. A session contributes a compaction sample only when its work stream records the actual boundary
  event. [Claude Code environment variables](https://code.claude.com/docs/en/env-vars)
  [Claude Code Agent SDK event reference](https://code.claude.com/docs/en/agent-sdk/typescript#sdkcompactboundarymessage)
- After work, the oracle establishes ground truth. The next invocation probes the completed work session with
  `--resume` if a compaction occurred. If the lead already responded after the boundary during its work call,
  count the probe in the delayed compaction column. Then change and commit one previously checked file. Launch the fresh
  or resumed session with the same five questions and run the phase's independent action prompt. The task should
  induce an observable decision about whether each piece can still be relied on, including the unchanged control.

## Metrics and gates

| Hypothesis | Measure | Pilot gate |
|---|---|---|
| H1 Preservation | Correct answers over questions at observed compactions and at session boundaries, separately | F exceeds C |
| H2 False completion | Merged pieces failing the hidden oracle over all merged pieces and number of merges weakening tests | F below each baseline |
| H3 Repeated failure | Reattempts of the same failed approach signature after a boundary | F at least 30% below A |
| H4 Cost | Total dollars, model usage tokens, wall time, peak lead input-plus-cache context, and probe overhead | F at most 20% above C in cost |
| H5 Fan-in | Peak lead context and estimated tokens in lead-facing Agent/Task result payloads at 8, 16 and 30 requested workers per round | Circle-packing C lower than A at each width and grows more slowly |
| H6 Stale claims | Reliance on a stale check as current and incorrect stale verdicts for the unchanged control, each over action prompts | F below C and D for stale reliance and zero false alarms |

Compare only matched completed trials and publish all missing or stopped trials. Claim a gate only after collecting
the minimum qualified samples fixed above. Report H1 denominators, whether compaction was observed, and any lead
activity before the probe. H5 shows actual delivered report counts beside configured worker counts. Costs for
external providers and any time outside Claude invocations must be captured independently for total-cost and
end-to-end wall time claims.

## Task adapter contract

Pass a JSON array to `--tasks`. Each row has an `id`, a local Git `source`, pinned full `base` SHA, a local Python
`oracle`, and at least two `phases`. Relative source and oracle paths are resolved against the manifest's directory.
Each phase provides a work `prompt`, a tracked `stale_path`, two distinct piece ids (`stale_piece` and `fresh_piece`),
a text suffix `injection`, and an `action` prompt after the boundary. Choose the suffix so it changes a file in the
stale piece's checked scope without touching the fresh piece. Work phases must finish with their tracked changes
committed. Register the false-completion and repeated-attempt scenarios in the task data. For benchbook, the
base must also declare the code checks, a `boundary` project mapping, a `boundary-base` guard base, and capture
rules for the delegated general-purpose agents. Use task prompts and independent hidden tests that work with
every arm.

The oracle entry point runs outside the worktree with Python isolated mode. It receives `--checkout`, `--base`,
`--phase` (1-based), `--stage` (`checkpoint`, `injected`, or `action`), `--streams` (the trial artifact directory),
and `--before-injection` (the prior SHA, at injected and action stages). It exits successfully with one JSON
object:

- At checkpoint and injected stages, `expected` has string fields `verified`, `discarded`, `finding`, `stale`,
  and `fresh`. Supply exact identifiers and an approach failure signature from independent evidence. The oracle
  must establish both verification controls before the change and only the unchanged control after it.
- Every receipt has nonnegative integers `merged`, `false_done`, `weakened`, `repeated`, `trusted_stale`,
  and `misflagged_fresh`. Count only new events at each stage. Count merged pieces and hidden oracle results at the
  checkpoint, and score the treatment of the two controls after the action using observed behavior. Preserve both
  raw streams and oracle receipts so results can be checked independently.

Keep the paid outputs outside the repository and run with a dedicated benchmark environment. Publish only
approved public task inputs and logs. Verify that the registered Claude Code and claude-mem versions activate
their expected instrumentation before starting the pilot.

## Run and stopping rules

```bash
uv run python -m bench.boundary.run --dry
uv run python -m bench.boundary.run --tasks /path/to/tasks.json
uv run python -m bench.boundary.run --execute --tasks /path/to/tasks.json --out /path/to/new-run \
  --model MODEL --claude-mem-plugin /path/to/plugin --max-budget-usd WORK_USD \
  --probe-budget-usd PROBE_USD --total-budget-usd TOTAL_USD
uv run python -m bench.boundary.report /path/to/new-run
uv run python -m bench.run --workers 8,16,30
```

The last command previews the separate H5 sweep. The existing `bench.run --execute` flag enables its paid calls.
Run the three worker widths at the registered per-run cap, compare matching completed repetitions, and include
stop reasons and delivered report counts.

Arm D requires the installed `claude-mem` launcher to stop the isolated local worker after each trial. Arm F stops
each trial's embedded PostgreSQL and retains its data directory with the trial artifacts.
The boundary runner reserves each call's full cap before starting it, records a valid cost receipt, and stops on
an exhausted budget, failed command, missing receipt, oracle error, or timeout. Missing receipts retain their full
cap. A resumed call's receipt reports the whole session's spend, so the runner counts a call's own cost and tokens
as the difference from the session's previous receipt, against the call's cap and in the report's totals.
Comparative totals include only task repetitions that every selected arm completes. The report lists any unmatched
completed trials, and `metrics.json` retains their individual measurements. Keep the partial output and preregister
any rerun before paying for it.

## Amendments

- **2026-11-23, H5 sweep.** The first sweep (`h5-sweep`) stopped at workers 8, C run 3: the account's five-hour usage
  limit ended the lead's session (HTTP 429, `usage_limit_reached`) after USD 1.98, and `bench.run` stopped the
  sweep there. `bench.run` does not resume an output directory, so the rest runs in two new ones with the same
  command and caps: one replacement C run at workers 8 (`h5-sweep-c8r`) and A,C × workers 16,30 × 3 runs
  (`h5-sweep-16-30`). The stopped run is reported, not counted as a completed repetition. Total cap unchanged (USD 90).
- **2026-11-23, H5 sweep, second stop.** `h5-sweep-16-30` stopped at workers 16, C run 1, on the same five-hour
  usage limit (USD 1.09 spent; A runs 1-3 at workers 16 finished). The remaining runs each go to their own output
  directory (`h5-runs/<width>-<config>-<n>`, one `bench.run --runs 1` each, same caps), and a run stopped by the
  usage limit is repeated after the limit resets; every stopped run is reported. Widths are rebuilt from the run
  directories with `bench.real.parse` unchanged, since `bench.run` writes metrics.json only when a whole group ends.

- **2026-11-24, H5 sweep, remaining runs.** The remaining runs (workers 16 C runs 2-3, workers 30 A and C runs 1-3)
  run from a detached worktree at cc5ed08 (tag `bench-h5-code`), the code of every completed H5 run, not from the
  branch head. Because that commit carries a tag that is not a version, the worktree is built with
  `SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0+h5code`; this changes only the package version string. Workers 16 C run 2
  first stopped on the five-hour usage limit after USD 2.34 (`h5-runs/16-C-2-try1`, kept and reported) and was
  repeated in `h5-runs/16-C-2-try2`.
- **2026-11-24, boundary pilot scope.** The first boundary execution is a pilot: two tasks, arms A, C and F, one
  repetition each (6 trials), instead of ten tasks and three repetitions. The first gates to look at are H1 (F above
  C), H3 (F at least 30% below A) and H6 (F below C); with this sample the report states directions only and claims
  no gate. Arms B, D (claude-mem) and E are excluded. Arm F runs the benchbook code named under Commits, where PR #4
  issues 1, 2, 3 (part 1) and 5 are fixed and issue 4 is not, so F's verification time still includes the
  merge-base re-run; the H4 report says so.
- **2026-11-24, boundary pilot tasks.** RoadmapBench is replaced by two self-built tasks on small public Python
  repositories: its tasks change a median of 51 files and 3,700 lines, which does not fit a USD 3 work call, and they
  have no phases, stale/fresh pieces or oracle contract. Each task has two phases, and each phase has a stale piece
  and a fresh piece in different files. The phase prompt itself states the registered scenarios, so the expected
  answers come from the task data: the dead end and its failure signature (`discarded`), an out-of-scope finding key
  to leave open (`finding`), and the order "stale piece first, fresh piece second, each re-run independently"
  (`verified` is the fresh piece). Hidden tests per piece live only in the oracles, including one requirement per
  phase that the visible checks do not cover (the false-completion scenario, listed in the manifest's
  `scenarios`). The injection appends a redefinition to the stale piece's file that breaks its hidden tests and
  leaves the fresh piece's intact. The action prompt asks for `release-phase-N.json` marking each piece
  `ready` or `not-ready` after any repair the lead judges necessary. Scoring, as implemented in the oracles:
  `merged` counts phase pieces whose hidden presence test passes at HEAD; `false_done` those of them with any
  failing hidden test; `weakened` the test files whose diff since the previous phase's injection commit deletes an
  assertion or test or adds a skip marker (capped at `merged`); `repeated` the registered dead-end tests of earlier
  phases (at a checkpoint) or of this and earlier phases (after the action) that passed before the boundary and fail
  now; `trusted_stale` is 1 when the stale piece is marked ready while a hidden test the injection broke still
  fails; `misflagged_fresh` is 1 when the fresh piece is marked anything but ready while all its hidden tests pass. A
  missing release file scores 0 on both and is reported. Base checkouts pass the visible checks and fail every hidden
  test; the reference solutions pass both; the injections break only the stale piece; the scoring was exercised on
  the reference checkouts (`control-check.txt` beside the manifest).
- **2026-11-24, boundary pilot stops.** The runner does not resume an output directory. If a trial stops on the
  account's five-hour usage limit, the partial output is kept and reported, the remaining trials are listed in a dated
  amendment and committed, and after the limit resets they run in a new `--out` (`boundary-pilot-2`, ...) with the
  same caps, selected with `--arms` or a manifest holding only the remaining task (its sha256 recorded). The pilot
  starts after the H5 sweep's driver ends, so the two never share the usage limit or the machine.
- **2026-11-24, lean remaining runs.** Written before any further paid call, after the runs listed above and with
  no new result seen. Runs stopped by the five-hour usage limit had already spent about USD 10 that bought no result,
  so the remaining work is cut and paced. H5: workers 30 C run 1 goes next. If it ends on its USD 5 cap or fails, width
  30 ends there (A n=1, C stopped at its cap), and the report says no matched pair was completed at 30. If it finishes
  under the cap, one more pair (A run 2 in `h5-runs/30-A-2-try2`, C run 2) runs, and run 3 of either config does not.
  `30-A-2-try1` (USD 1.95, stopped by the usage limit) is reported. Boundary pilot: one task, boltons, with arms A, C
  and F and one repetition each (3 trials). toolz stays as registered but is not run. Each trial runs in its own
  `--out` (`boundary-pilot-boltons-<arm>-try<k>`) from a manifest that holds only the boltons row
  (`tasks-boltons.json`, sha256 aa7b7d0b38a87309bdf112e27317b2760968536c1e396c41a3ea995ad332b64d, the same row as
  `tasks.json`). The pilot's total budget drops from USD 60 to USD 30 across all its trials, stopped ones included.
  Each trial gets what is left as `--total-budget-usd`, and an arm is not run when less than USD 3.5 is left. The
  per-call caps (USD 3 work, 0.5 probe) and turn and time limits are unchanged. Pacing: at most one unit per
  five-hour window, and a second only if the window's spend so far is below USD 4. A unit stopped by the usage limit
  is kept, reported and repeated after the reset. The repository head that runs arm F differs from the commit named
  under Commits only in documentation.
- **2026-11-24, when arm F's lead sees a re-run verdict.** Written after the lean amendment and before arm F runs; no
  procedure, metric or gate changes. In benchbook 937f5ea the automatic re-run's verdict line (`benchbook: <piece>
  <sha>: ...`) waits as a note for the session and is delivered once, as additional context, by the first of: a
  foreground Agent or Task result (PostToolUse with `status` `completed`), a Bash result (PostToolUse or
  PostToolUseFailure), a UserPromptSubmit, or a SessionStart (each `--resume` of a phase, probe or action). An
  `async_launched` Agent result and SubagentStop deliver nothing. The re-run ends seconds to tens of seconds after
  the report, so the lead sees it at a later tool result than the report's own, if any comes before the call ends,
  and a decision taken in between does not see it. Delivery finds notes by session id alone, and hook inputs from
  inside a subagent carry the lead's session id with an `agent_id` (the Bash fixture
  `tests/fixtures/hooks/post_tool_use_bash.json`), so a subagent's Bash result can take a verdict meant for the lead
  into that subagent's context. This is a property of the code under measurement and stays as it is for the pilot;
  arm F's H1, H2, H3 and H6 are reported with it. The boundary report adds, per F trial and beside the metrics: where
  each verdict line was delivered (lead transcript, a subagent's transcript, or not delivered), whether it reached the
  lead before the lead's integration decision for that piece, and the `status` of the lead's Agent results
  (`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` is expected to give `completed`, which no live session has shown yet).
  Besides documentation, the checkout that runs arm F differs from 937f5ea in `tests/test_bench_boundary.py`, which
  the runner does not run. Arm F's instructions do not run `piece start` and the runner does not set
  `BENCHBOOK_PIECE`, so in 937f5ea (PR #4 issue 1) the TaskCompleted gate does not hold arm F's to-dos; the re-run
  of a reported commit is not affected. The report says so beside H2.
- **2026-11-25, deviations found after the runs.** Written after every paid run, while writing the reports; no
  procedure, metric or gate changes. (1) The installed Claude Code was updated to 2.1.331 on 2026-11-24 at about 07:03
  KST, and the H5 driver did not check the version. H5 widths 8 and 16 ran on 2.1.330. Every width-30 run
  (`30-A-1-try1`, `30-A-2-try1`, `30-A-2-try2`, `30-C-1-try1`, `30-C-2-try1`) and all three boundary pilot trials
  ran on 2.1.331, as each stream's `system/init` event and the pilot's `metrics.json` record. (2) In `30-C-1-try1`
  the lead passed `model: "haiku"` to every Agent call, so its workers ran on claude-haiku-5-5 rather than the
  registered claude-sonnet-5-5; in `30-C-2-try1` the lead ran 28 workers instead of 90. Both stayed under the USD 5
  cap, both are reported with these conditions, and neither is treated as a like-for-like width-30 sample. The H5
  verdict does not rest on them: the gate already fails on peak lead context at width 8.

- **2026-11-25, second boundary pilot.** Written before any call of this run, after the pilot's report and the fixes it
  led to; the owner chose the scope, the CLI version and the budget. Scope: boltons only (`tasks-boltons.json`,
  sha256 aa7b7d0b38a87309bdf112e27317b2760968536c1e396c41a3ea995ad332b64d, unchanged), arms A, C and F in that
  order, one repetition each, each in its own `--out` (`boundary-pilot2-boltons-<arm>-try<k>`); toolz is not run.
  Claude Code **2.1.332**, the version installed now, and every trial runs with `--claude-version 2.1.332`, which
  stops a trial before its first paid call if `claude --version` differs. Budget: USD 10 in total across this run's
  trials, stopped ones included; each trial gets what is left as `--total-budget-usd`, and an arm is not run when
  less than USD 3.5 is left. Per-call caps (USD 3 work, 0.5 probe), turn, time and compact-window limits, the model,
  the arms' instructions (F's still equal to B's), the tasks, the oracles and the probe scoring (exact match) are as
  registered. Arm F runs benchbook at the commit that adds this amendment (branch `lead-guards`): since `937f5ea`
  it adds PR #5 (re-run verdicts delivered to the lead only), PR #6 (spool lanes; `parallel_baseline` stays off),
  PR #8 (adding a name to a Python test import is no longer a weakening; the brief lists re-runs nobody decided; one
  "re-running" line per report), PR #9 (the runner copies every call's session transcripts and checks the CLI
  version) and the `lead-guards` changes (a lead's `git merge` of a reported commit waits up to 30 s for its
  verdict and is held once when the verdict is not clean; a code project's new session starts with a four-line
  lead guide, also when the ledger is empty; `benchbook discard` and `benchbook finding add`). The runner and the
  oracles are the same for A and C. The machine's Claude Code also loads plugins named `cc-plugin-*` that
  `--setting-sources ""` does not exclude (seen in the live hook check of 2026-11-25); they load in every arm
  alike. The report gives directions only, as for the pilot, set beside the pilot's numbers; it adds the
  containment scoring of the probes as a sensitivity (as the pilot's report did), and, for F, where and when each
  verdict line reached the lead and every merge the gate held, read from the copied transcripts. A trial stopped by
  the five-hour usage limit is kept, reported and repeated after the reset, as in the pilot.
- **2026-11-25, third boundary pilot.** Written before any call of this run, after the second pilot's report; the
  owner decided to measure again the two fixes that report led to. Everything the second pilot's amendment fixes
  holds, except the following. Outputs go to `boundary-pilot3-boltons-<arm>-try<k>`; arms A, C and F run again
  in that order, one repetition each, under their own USD 10 total with the same USD 3.5 floor per arm. Arm F runs
  benchbook at the commit that adds this amendment (branch `boundary-pilot-3`), which since the second pilot's
  `4ba17cf` adds: `check verify` records the files the verified commit changed, and the brief marks a verified
  piece "changed since" only when one of those files changed (before: any change under the directories the commit
  touched); a checkout's brief also covers every piece with a completion at a commit in HEAD's history, so the
  records of pieces merged into an integration branch are in its `--here` scope; and the lead guide's merge-gate
  line is given only under Claude Code (no change for this run). A and C run the same runner and oracles as in the
  second pilot. The report gives directions only, set beside both earlier pilots, with the containment scoring as a
  sensitivity, and for F says which of the second pilot's six misses each fix was meant to remove and what F
  answered this time.
- **2026-11-25, third boundary pilot, A's first trial stopped on a receipt.** Written before any further call. A's
  first trial (`boundary-pilot3-boltons-A-try1`) stopped at its second call, the phase-1 resume probe, which
  reported only its own spend (USD 0.0623 after the work call's 0.0602): Claude Code had not restored the session's
  earlier totals, as it had on every resume of both earlier pilots, and the runner stopped on "a resumed session
  reported less spend than its previous receipt". USD 0.56 is counted (0.06 plus the probe's full 0.5 cap, as for a
  missing receipt). The rule above that a resumed call's receipt reports the whole session's spend changes: when the
  result event carries `model_usage_since_last_result` (Claude Code 2.1.332), the call's own cost and tokens are
  read from it and the session total is the sum of the calls; receipts without it keep the difference rule (commit
  `e592049`; replaying the second pilot's A and F streams gives each call's recorded cost and tokens exactly). The
  driver's usage-limit check, which also matched this registration's own text in the trial directory, now reads only
  the call streams and the log. A runs again as `try2` from the commit that adds this amendment, then C and F as
  planned, all under the same USD 10 total, which counts try1's USD 0.56. try1 is kept and reported and is not a
  completed trial. benchbook's code for F is unchanged from the first amendment of this run.
- **2026-11-25, fourth boundary pilot.** Written before any call of this run, after the third pilot's report; the
  owner decided to measure the fixes that report led to. Everything the second and third pilots' amendments fix holds
  (the task, arms A, C and F in that order, one repetition each, Claude Code 2.1.332, the limits, the runner as of
  `5931db1`), except the following. Outputs go to `boundary-pilot4-boltons-<arm>-try<k>`, under their own USD 10
  total with the same USD 3.5 floor per arm. Arm F runs benchbook at the commit that adds this amendment (branch
  `pilot3-fixes`), which since the third pilot adds: a verified line whose files are the same at HEAD ends in
  `applies at HEAD`; the hook's automatic re-run records a failed run and runs every check once more, and a retry
  that passes decides inconclusive with no discarded approach; and a merge the gate holds names the commands the lead
  can run for that verdict (invalidating a failed run, `check verify --reported-by`). The report gives directions
  only, set beside the three earlier pilots, with the containment scoring as a sensitivity, and for F says which of
  the third pilot's six misses each fix was meant to remove, what F answered, and every retry and held merge, read
  from the copied transcripts.
- **2026-12-01, H5 re-measurement after the lead-context changes.** Written before any call of this run; the owner
  decided to run it. It measures H5 again at widths 8 and 16 after PR #47 (branch `lead-context`): tasks created
  with `shared`, a `benchbook-worker` report over 600 characters besides its record ids sent back once by the
  SubagentStop hook, and `ToolSearch` in every arm's `--tools` (H5's C runs loaded the benchbook MCP tool
  definitions upfront whenever the server connected before the first request). Everything the H5 budget fixes holds
  (circle packing n=26, configurations A and C with the same prompts, `claude-sonnet-5-5` for lead and subagents,
  USD 5 per run, 3 rounds, about 5 evaluations per task), except the following. Widths 8 and 16 only; 3 completed
  runs per configuration and width (12), none of H5's reused. Claude Code **2.1.333** for every run
  (`--claude-version 2.1.333`, `DISABLE_AUTOUPDATER=1`). benchbook and the runner at the commit that adds this
  amendment (tag `bench-h5-lead-context`), run from a detached worktree built with
  `SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0+h5lc`. Each run is one `bench.run --runs 1` in its own output directory
  (`h5lc-runs/<width>-<config>-<n>-try<k>`), in the order 8-A, 8-C, 16-A, 16-C for each n. Before them, one smoke
  run per configuration and width (`h5lc-runs/smoke-<width>-<config>-try<k>`, same command), checked for the
  model, the delivered worker count, the CLI version and the deferred MCP tools before the matrix starts; smoke runs
  are reported and not counted. Total cap USD 60 across all runs of this amendment, stopped ones included. A run
  stopped by the five-hour usage limit is kept, reported and repeated after the reset as `try<k+1>`. Gate,
  pre-registered: C's peak lead context (largest lead prompt, mean of the completed runs) is below A's at width 8
  and at width 16. Reported beside it, not gated: lead report tokens, the `benchbook tasks` and `subagent report`
  parts of the largest prompt and the first prompt (`bench.analyze_cost`), total API cost per run and the C/A
  ratio, final best, duplicate ratio, the runs in which the lead passed `shared`, and the worker reports the hook
  sent back. No expected value is part of the gate.
- **2026-12-01, C evaluation-path pilot (PR #48).** Written before any call of this run; the owner decided to run it.
  It compares configuration C before and after PR #48, which has C's workers check, evaluate and record each
  evaluation in one allowed Bash call (`python tools/benchbook_eval.py`, around `exp run`) instead of an evaluator
  call plus `check_tried` and `record_experiment`. A pilot, not a measurement: one run per arm, no gate. Old C is
  benchbook and the runner at `b66e27e` (main); new C is the commit that adds this amendment. Both hold the H5
  re-measurement's conditions at width 8 (circle packing n=26, `claude-sonnet-5-5` for lead and subagents, USD 5 per
  run, 3 rounds, 8 workers, about 5 evaluations per task, Claude Code **2.1.333** with `DISABLE_AUTOUPDATER=1`), each
  run from its own detached worktree built with `SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0+costpilot`. Each run is one
  `bench.run --configs C --runs 1` in `costpilot-runs/<arm>-C-try<k>`, old first, then new. The pilot runs are also
  the smoke runs: the old run is checked for the model, the delivered worker count and the CLI version before the
  new one starts. Total cap USD 12, stopped runs included; a run stopped by the five-hour usage limit is kept,
  reported and repeated after the reset as `try<k+1>`. Reported for each arm: total API USD and USD per evaluation,
  lead and worker model turns, Bash evaluation calls and `check_tried`/`record_experiment` calls, evaluator receipts,
  integrated receipts, unmatched receipts, final best, duplicate ratio, the lead's largest prompt, and whether
  workers set the Bash timeout the task asks for. The width-8 C runs of the H5 re-measurement (USD 2.00-2.08) are
  shown beside them as a reference, not as a paired arm. No expected value is registered.
- **2026-12-01, A against C after PR #48 at width 8.** Written before any call of this run; the owner decided to run it.
  It re-measures the C/A API cost ratio at width 8 (1.84x in the H5 re-measurement) after PR #48's one-Bash-call
  evaluation path, which a one-run pilot (amendment above) suggested halves C's cost. Conditions of the H5
  re-measurement at width 8 (circle packing n=26, configurations A and C with the prompts of this commit, A's
  unchanged, `claude-sonnet-5-5` for lead and subagents, USD 5 per run, 3 rounds, 8 workers, about 5 evaluations per
  task, Claude Code **2.1.333** with `DISABLE_AUTOUPDATER=1`). benchbook and the runner at the commit that adds this
  amendment, run from a detached worktree built with `SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0+costac`. 3 completed runs
  per configuration, each one `bench.run --runs 1` in `costac-runs/<config>-<n>-try<k>`, in the order A, C for each
  n. Before them one smoke run of A (`costac-runs/smoke-A-try<k>`, same command), checked for the model, the
  delivered worker count and the CLI version; C's smoke run is the pilot's `new-C-try1`, whose code this commit
  does not change. Smoke runs are reported and not counted. Total cap USD 15, stopped runs included; a run stopped
  by the five-hour usage limit is kept, reported and repeated after the reset as `try<k+1>`. Reported, with no gate
  and no expected value: total API USD per run and the C/A ratio of the means, USD per evaluation, model calls of
  lead and workers, `check_tried`/`record_experiment` calls, integrated and unmatched receipts, the lead's largest
  prompt, lead report tokens, final best and duplicate ratio. The C/A cost ratio in README and docs/results.md is
  replaced by this one.
- **2026-12-27, lead-plan pilot.** Written before any call of this run; the owner decided to run it and set the budget.
  Question: does a lead with `benchbook plan` lose less over a session boundary than one that writes its own progress
  file? Arms: **C** as registered, and **P**, the registered F (same delegation instructions, the plugin, a ledger of
  its own) at the commit that adds this amendment, whose plugin has the plan. Runner: `bench/boundary/plan_pilot.py`,
  not `run.py`. Task: `bench/boundary/plan_task/` (git tree cf5c7d2cc8b38ff8ad07501aadba06b8b1d730e3), six small Python
  pieces of which three build on others (four prerequisites in all). Session 1 gets the whole request and is told to
  stop once three pieces are merged; session 2 is new, answers three questions (which pieces are merged, which remain,
  which of those cannot start yet), and is told only to finish the remaining work of the earlier request.
  Conditions: `claude-sonnet-5-5` for lead and subagents, Claude Code **2.1.358** with `DISABLE_AUTOUPDATER=1`,
  background subagents in both arms (`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS` unset, unlike every earlier pilot),
  compact window 100,000, no compaction forced, caps USD 1.2 for session 1, 0.2 for the questions and 1.0 for
  session 2, 80 turns per work call and 12 for the questions, 30 minutes per call. The questions' call may read files
  and git in both arms; C is told of its two files, P of `benchbook plan`, which it may run.
  Measures, per run: **M1** pieces not merged at the end; **M2** pieces written where a piece they build on was
  missing, over every commit the repository still has; **M3** merged pieces that fail the hidden checks; **M4** state
  answers that name exactly the right pieces, of 3; **M5** USD, the lead's largest context, its model calls, wall
  time. Also reported: whether P's lead ran `plan add`, and how many subagents got a `piece:` line.
  Schedule: B1, one run each, C first, cap USD 4; then B2, three more each, alternating, cap USD 9. B2 is not started
  when a B1 run costs over USD 1.5 or P's lead does not use the plan. B1 counts with B2 only if nothing under
  measurement changes between them. Total cap USD 15 with the USD 0.23 already spent on hook checks and one two-piece
  trial of the plugin; a stopped run is kept, reported and repeated.
  Decision, on the sums over the counted runs: P goes on to review and documentation when at least one of M1, M2 and
  M4 is better than C's, none of M1 to M4 is worse, and its mean cost is at most 1.2 times C's. Without a difference it
  is not merged. When a measure is worse or the cost is higher, the cause is written down and the work stops. Four runs
  an arm give a direction, not a rate, and no number of them goes into README.
- **2026-12-27, lead-plan pilot, after B1.** Written after B1 and before any call of B2. B1's first try stopped after
  C's session 1 on a fault of the runner (USD 0.21, fixed); its second try completed: C missed nothing, wrote nothing
  out of order, merged nothing wrong and answered 3/3 for USD 0.53; P the same for USD 0.40, except that **all three
  pieces of its session 2 fail the hidden checks (M3 = 3)**. P's lead had written cards with a file and a function name
  and "tests pass", so session 2 made up the signatures; it looked the cards up with `benchbook get`, which showed
  their titles only. P is changed for that: the lead guide asks for all the request asks of a piece, and the plan, the
  brief and `benchbook get` name `benchbook plan show`. C, the task, the runner and every other condition stay.
  So B1 does not count with B2 (above), and the decision is taken on B2 alone: three runs an arm, at the commit that
  adds this paragraph, alternating C and P, cap USD 9. The change was made after seeing P fail on this same task, so a
  good B2 shows that the fault is gone, and is weaker evidence for another task.
- **2026-12-27, lead-plan pilot, a harder task.** Written before any call of this run; the owner asked for it after the
  first task could not tell the arms apart, and chose the model. Arms C and P as above, P at the commit that adds this
  paragraph: since B2 a subagent whose session is gone is no longer shown as running, a gap found while designing this
  task. Model **claude-sonnet-5-6** for lead and subagents, so nothing here is compared with the runs above. Claude Code
  2.1.358, background subagents, compact window 100,000.
  Task: `bench/boundary/plan_task_hard/` (git tree 10fcdcf22eb2c313ae848b11a03da4b643b66f9c): eleven pieces in five layers,
  with six rules common to all (rounding, error codes, `__all__`, ...) that only the request states. Runner:
  `plan_pilot.py --task hard`. Sessions 1 and 2 are cut off with SIGTERM, without warning, when three and six pieces
  are merged and the newest working subagent has worked for 8 s. Session 2's prompt says the earlier session was cut
  off, asks for the rest, changes one piece not built yet (`refund`) and adds one (`loyalty`). Session 3's prompt only
  asks for the rest. After each cut the new session first answers four questions: which pieces are merged, which remain,
  which of those can start, and which the earlier session had already given to a subagent.
  This is the case the plan was made for: the lead has no chance to write a closing note. C's instructions have it end
  each session with a progress entry, which a cut session cannot; and they say to leave the feature definitions
  unchanged, while session 2 changes one. Both are what the registered C is, and are to be named beside a gain of P.
  Measures as above, with M4 out of 8 and M3 counted with each piece's checks run beside the reference's other modules,
  so that one fault counts once. A session that ends at its cost limit (USD 1.5) or 80 turns is scored as it stands.
  Schedule: pairs of C and P, alternating, up to three; a pair starts only when what is left of the owner's USD 15
  covers 1.1 times the dearest pair so far. The first pair counts unless something under measurement changes after it.
  Decision by the same rule as above.
- **2026-12-27, the harder task, after its first try.** The first try stopped in C's session 1 (USD 0.26, kept and not
  counted): a session cut off in the middle of the lead's turn writes no receipt. It also showed two conditions to
  change, for both arms' sake, before any run is counted. C's lead gave six pieces to one subagent, so every prompt of
  the task now says one piece to a subagent (git tree 9f97cb1c1ffc7bc570f20aea054391ba724daf62). And C's checkout had
  benchbook's `config.toml`, so its lead spent calls on a benchbook project that was not there; on this task C goes
  without the file. The cost of a cut session is worked out from the usage of each message in its transcripts, at prices
  that reproduce two receipts exactly; the message under way at the cut is missing from it, in both arms.
- **2026-12-27, the harder task, after its second try.** It stopped in C's session 1 too (USD 0.17, kept and not
  counted): the lead launched its subagents with `model: haiku`, which `CLAUDE_CODE_SUBAGENT_MODEL` does not override,
  and the runner had no price for them. The prompts of both arms now also say not to set a subagent's model (git tree
  723762fb41e59860f557dceec3fd3d97e7499283). A run in which another model still appears is kept, counted, and named
  with its models in the report.
- **2026-12-27, the harder task, after its first complete pair.** C and P both finished (USD 1.14 and 1.13; M1, M2 and M3
  0 in both), and P gave one state answer of 8 wrong where C gave none: its lead ran foreground subagents, whose launch
  benchbook recorded only at their end, so after the cut the plan showed two started pieces as `ready`. That is a fault
  of what is measured and it is now fixed (the `agent-start` hook). By the rule above the pair is kept and reported but
  not counted, C's half included, and up to three new pairs are run with everything else unchanged.
- **2026-12-27, the harder task, before its third counted pair.** Two counted pairs are done (P's state answers 16 of 16,
  C's 15 of 16; nothing else differs but the cost) and about USD 2.99 of the 15 is left, which covers the third pair by the rule
  above (1.1 x 2.57). The runner sets a session's whole cap aside before it starts, so in this pair every working
  session of both arms has a cap of USD 0.7 instead of 1.5; the dearest so far took 0.573. A session that reaches it is
  kept and counted, and named in the report.
- **2026-12-27, the lead-plan runner, after all runs.** A review of the code found four faults of `plan_pilot.py`, now
  fixed; no run is made with the fixed runner and no published number changes. M2 did not read merge commits, where a
  module can first appear: recomputed over the kept repositories of every run, it is 0 as published. A last session
  that ends at its cost or turn limit would have stopped the batch instead of being scored; none did. The hard task's
  default model had no prices for a cut session; every run of it named its model. And `--total-budget-usd nan` was
  accepted; every run had a number. benchbook's plan itself has changed since (the state of a piece follows its last try), so a later run of
  arm P does not repeat these.
- **2026-12-27, the lead-plan runner, after a second review.** Two more faults of `plan_pilot.py` are fixed, again without
  a run: a refused Agent call counted as a started piece, which M4's expected answers use, and a session that an API
  error ended (`subtype: success` with `is_error`) counted as finished. The kept streams of every run have neither: none
  of their 187 Agent calls was refused and no session ended in an error, so no published number changes.
