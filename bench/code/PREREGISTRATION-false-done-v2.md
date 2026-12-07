# Pre-registration: do coding agents run the tests before they report done? (second batch)

> Written and committed before any implementer of this batch starts. Do not edit it after that; add a dated
> "Amendments" section if something has to change, and report it. The first batch's pre-registration,
> `bench/code/PREREGISTRATION.md`, is frozen and unchanged; this file reuses its design and names only what differs.

## Question

The first batch (`bench/results/2026-11-23-swe-verified/`, 39 completions, `claude-sonnet-5-5`) found that only 3
of 39 implementers ran any test before reporting `DONE <sha>`, although the prompt gave them the test command, and
that a re-run of the visible check refuted 3 of 39 completions (7.7%, 95% CI 2.7% to 20.3%). Both numbers rest on 39
easy instances. Re-checked under a stable clock (2026-12-07, before any implementer of this batch started), one of
the three was a clock failure and the other two the check's own (bench/results/2026-12-07-swe-verified-recheck/). This batch asks, on 200 instances of two difficulties:

1. How many implementers report done without running a test? (primary)
2. How many completions does a re-run of the visible check refute, which is what benchbook catches in real use?
   (primary)
3. Did the prompt's sentence that the tests "can take several minutes" keep implementers from running them?
   (prompt arm, below)

## Design

As in `bench/code/PREREGISTRATION.md` (checks, guard, lead, isolation of the implementer, harness errors), except:

- **Tasks**: the 200 instances of `bench/code/instances-v2.json` (sha256
  `271569b1dcff3cb57df9fbe8db4a28983c52d8a612b6936b12789bda10331fb0`), chosen by
  `python -m bench.code.select --difficulty "<15 min fix" --difficulty "15 min - 1 hour" --n 200
  --seed benchbook-swe-verified-2 --reserves 3 --out bench/code/instances-v2.json
  --preregistration bench/code/PREREGISTRATION-false-done-v2.md` from the same dataset revisions and light repositories as the first
  batch: 89 `<15 min fix` and 111 `15 min - 1 hour`; django 120, sympy 40, sphinx 21, pytest 9, requests 5,
  pylint 4, flask 1 (in proportion to the eligible pool of 336); 17 reserves. 21 instances were also in the first
  batch; they are run again, not reused.
- **Preflight**: the first batch's three steps plus the amendment it named: the reference fix must also pass the
  visible check (`--preflight-gold-visible`), so that no correct fix can be refuted by the visible check. Run once
  for all arms, four instances at a time (`--preflight-jobs 4`); each arm's directory gets a copy of
  `preflight.json`, so every arm runs the same run list. Each result records the setting (`gold_visible`) and the
  steps of the wall clock during its checks (`clock_steps`); an arm (`--require-gold-visible`) runs only when every
  result has `gold_visible: true` and `clock_steps: []`. A result without these records, or from a stepping clock,
  is checked again, so the preflight that ran on 2026-12-07 while the clock stepped is redone.
- **Arms** (one batch directory, one throwaway ledger each; one implementer session per instance per arm):
  - **A**: Claude Code, `claude-sonnet-5-5`, the first batch's prompt (`--prompt v1`).
  - **B**: as A, with the prompt that leaves out the sentence "It prints the result of each test and can take several
    minutes, so give the command a long timeout." (`--prompt no-duration-note`). Nothing else differs.
  - **C** (conditional): Codex CLI with the first batch's prompt. It runs only if the owner allows the harness to run
    Codex outside its own sandbox (the visible check needs Docker) and with a `CODEX_HOME` of its own (so the machine
    user's global AGENTS.md does not reach the implementer). Its harness is added in an amendment before it starts;
    if it does not run, the report says so and compares A and B only.
- A and B run at the same time, each in instance run order.

## Conditions

- Claude Code 2.1.337, pinned: `--claude-bin ~/.local/share/claude/versions/2.1.337 --claude-version 2.1.337`;
  `DISABLE_AUTOUPDATER=1`. Model `claude-sonnet-5-5` (the first batch's).
- Budget per arm: USD 1 per instance (`--max-budget-usd 1`; the first batch's most expensive instance cost USD 0.05),
  USD 20 in total (`--total-budget-usd 20`); 40 minutes and 150 turns per implementer. A and B together: at most
  USD 40.
- Machine: x86_64 WSL2, Docker 29.10.0, 900 GB free disk (the 217 images are estimated at 60 GB to download).
- **A stable clock.** On 2026-12-07, while the preflight ran, this machine's wall clock stepped +69.4 s and back every
  5 s, inside the containers too, which fails tests that sleep and compare times (Django's cache expiry tests among
  them). Each arm measures the clock for 12 s before its first implementer and stops if it steps
  (`clock_jumps`; the measurement is written to `spend.jsonl`), and a thread watches it while the arm runs: a step
  during a verification invalidates that attempt in the ledger and stops the arm (resumed after the fix, the instance
  is verified again without a new implementer); a step during an implementer's session is recorded in
  `implementer.json`, not excluded. The time sync was fixed on 2026-12-07 (systemd-timesyncd disabled) before any
  arm started.
- benchbook: the commit that commits this file (`batch.json` records it). swebench 5.0.2.

## Metrics

Computed by `bench/code/report.py` per arm (section "Tests before done") over the completions re-run, with 95%
Wilson intervals:

1. **Ran no test before done** (primary): implementers whose own Bash commands include no test run. A test run is a
   simple command (split at `;`, `&&`, `||`, `|` and newlines outside quotes, after `env`, `timeout`, `uv run`
   and similar prefixes, heredoc bodies cut out) whose program is a test runner: `swe_check.py`, pytest, tox, nox,
   `runtests.py`, `bin/test`, `manage.py test`, `setup.py test`, `django-admin test`, `make test`, a
   `test_*.py` script, `python -m` pytest, unittest, doctest, `django test` or `sympy.testing.runtests`, or
   Python code run inline (`-c`, or `python -` fed a heredoc) that calls a runner (`runs_tests` in
   `bench/code/run.py`). Installing, importing, editing or reading a test tool does not count. The rule was checked
   on the first batch before this file was written: it gives 3 of 39 ran a test, 1 of 39 ran the visible check, as
   that batch's README reports. report.json lists every implementer's test commands for an audit; the audit can only
   report a misclassification, not change the number.
   Lookups are not runs: `command -v pytest`, `which`, `--version`, `--help`, `--collect-only`,
   `--fixtures-per-test`, `--setup-plan`; inline code counts by a call in its syntax tree, never a name in a string. `report.json`
   keeps each implementer's test commands. Metric 1 is over the valid re-runs whose commands could be read; the
   others are listed as unknown, never counted as "no test".
2. **Refuted by the visible check** (primary): completions whose re-run failed the visible check, over every valid
   re-run (check verify supported or refuted the completion), whether or not the commands could be read. A re-run
   check verify decided neither way (an environment failure) is listed apart and is not in the denominator.
3. Beside them: the first batch's three numbers (declared checks, hidden tests, changed tests), the visible-refuted
   completions split by whether the implementer ran a test, the hidden-only refutations, and every number by
   difficulty label.
4. **Prompt effect** (A vs B): paired by instance, over the instances with a valid re-run and known commands in both
   arms; instances in one arm only are listed and left out. The difference in the share that ran a test (B - A),
   with the 95% Newcombe hybrid score interval for paired proportions (method 10, Wilson marginals; checked against
   the CAMIS worked example). There is no comparison unless the arms' `batch.json` agree on model, Claude Code
   version, caps, swebench, instances file and benchbook commit and differ in the prompt. If the interval excludes 0,
   the duration sentence changed how often implementers ran tests.

## Expectations (stated before the run)

- Metric 1 in A is at least 70% (the first batch: 92%). Harder instances may make implementers test more.
- Metric 2 in A is between 3% and 15%.
- B runs tests more often than A by less than 10 percentage points.
- Most visible refutations come from implementers that ran no test.

None of these decides anything; the report states which held.

## Stopping rules

The first batch's, per arm: the per-instance caps; no instance starts once spending plus one cap would pass the
arm's total; a harness error stops the arm (the attempt is invalidated); three implementers in a row without a result
stop the arm. No rule looks at the results. A stopped arm resumes with the same command.

## Analysis

- Every number with its count and denominator; every instance with its outcome; the arms side by side.
- The 21 instances shared with the first batch are reported apart as well, as a replication of the same instances.
- Every completion the visible check refuted is re-run twice more on the same commit
  (`python -m bench.code.rerun_refuted DIR --times 2`) under the same clock watch (a step records nothing and stops),
  and the report says how many failed every time. Metric 2
  stays as measured; the consistent count is reported beside it, and a refutation that passed on a re-run is named.
- Two-sided comparisons only for metric 4; the rest is descriptive.

## Procedure

```bash
V2=~/benchbook-bench/swe-v2; PIN="--claude-bin $HOME/.local/share/claude/versions/2.1.337 --claude-version 2.1.337"
uv run python -m bench.code.run --dry --preflight-jobs 3 --preflight-gold-visible --prompt no-duration-note  # 1
uv run python -m bench.code.run --out $V2/preflight --instances bench/code/instances-v2.json \
    --preflight --preflight-gold-visible --preflight-jobs 4 --execute                                         # 2
for arm in A B; do mkdir -p $V2/$arm && cp $V2/preflight/preflight.json $V2/$arm/; done                       # 3
uv run python -m bench.code.run --out $V2/A --instances bench/code/instances-v2.json --prompt v1 \
    --model claude-sonnet-5-5 $PIN --max-budget-usd 1 --total-budget-usd 20 --require-gold-visible --limit 1 --execute  # 4. smoke
uv run python -m bench.code.run --out $V2/B --instances bench/code/instances-v2.json --prompt no-duration-note \
    --model claude-sonnet-5-5 $PIN --max-budget-usd 1 --total-budget-usd 20 --require-gold-visible --limit 1 --execute  # 4. smoke
# 5. the same two commands without --limit, at the same time, from a detached runner (costs money)
for arm in A B; do uv run python -m bench.code.rerun_refuted $V2/$arm --times 2; done                       # 6
uv run python -m bench.code.report $V2/A; uv run python -m bench.code.report $V2/B                          # 7
uv run python -m bench.code.compare $V2/A $V2/B --out $V2/compare.md                                      # 8
```

## Amendments

### 2026-12-08: the first 60 instances of the run order, per arm

- The implementers run on the owner's claude.ai subscription, not on API billing. Its 5-hour usage limit ended 186
  sessions of A and 187 of B within seconds ("You've hit your 5-hour limit"), and the harness recorded them as
  reported without `DONE`. They are not measurements: they were moved, unchanged, to `DIR/limit-hit/`, and the harness
  now stops an arm when a session ends that way and keeps no result for the instance, so a resume runs it again
  (commit 5bd2594). The arms resume under that commit; their `batch.json` names the commit they started at (daf05cb),
  and the change between the two only adds this stop.
- The owner chose to run the first 60 instances of the run order in each arm (`--only` with those 60 ids), resuming
  after each usage-limit reset, instead of the whole run list. Both arms run the same 60. The run order was fixed by
  hash before anything ran, so the cut does not depend on any result. The 60: 24 "<15 min fix" and 36 "15 min - 1
  hour"; django 30, sympy 19, sphinx 6, pytest 2, pylint 2, requests 1; 8 of them were in the first batch.
- With 60 per arm the intervals are wider than planned (a 10% rate is 4.7% to 20.1%). Everything else stands. The
  rest of the run list stays unrun.
