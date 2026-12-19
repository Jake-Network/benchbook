# The code pack

benchbook's `code` pack is for coding work that a lead splits into pieces and hands to implementer agents. The thing
it measures first is the gap between *reported done* and *done*: when an implementer says a piece is complete at a
commit, the lead re-runs the declared checks on that commit in a clean worktree and records the report and the
re-run as a pair. Over many pieces that gives the **false completion rate**: the share of reported completions whose
independent re-run failed.

Nothing changes for the implementers. Their instructions stay as they are; the lead adds one line to its
integration step.

The code pack's pages: this one (setting up, the lead's line, what verifies a completion, the numbers),
[re-runs and what they record](code-verify.md), [pieces and path occupancy](code-pieces.md),
[the brief and record coverage](code-brief.md), [out-of-scope findings](code-findings.md) and
[CI evidence](code-ci.md).

## Set up

```bash
benchbook init                    # in a git repository, no --metric: the code pack, with the checks it finds proposed
benchbook init --pack code        # same as --pack code --metric checks_passed --direction max
```

The pack's defaults also set `partition_key = "piece"`, so best results and outcomes are computed per piece, and
`worker_intents = true`, so implementers can start their own pieces ([Path occupancy](code-pieces.md#path-occupancy)).

`benchbook init` proposes the checks it finds (a `Makefile`, `pyproject.toml`, `package.json`, `go.mod`,
`Cargo.toml`) and writes them to `.benchbook/config.toml` when you confirm (`--yes` writes them without asking),
with guard paths for the language (Python `**/tests/**`, `**/conftest.py`, `**/test_*.py`, the pytest config's
`python_files` patterns anywhere, as pytest matches them (`qa/*spec.py` as `**/qa/*spec.py` and, since pytest's `*`
crosses folders there, `**/qa/*/**/*spec.py`), any other file pytest collects now by its path, and its `testpaths`,
a folder whole and wildcards included; Node `**/*.test.*`, `**/*.spec.*`, `**/__tests__/**`, the `tests`, `test` and `e2e` folders and the
Vitest, Jest and Playwright config files that exist; Go `**/*_test.go`; Rust `tests/**`; always `.benchbook/config.toml`) and `base` from `origin/HEAD`,
else a local `main` or `master`:

- A Makefile's `test` and `lint` targets come first, as `make test` and `make lint`, and the Makefile is guarded with
  them. `make test` writes no JUnit report: for the failing tests' names and the test count, write the unit check as a
  pytest command yourself (init says so when the Makefile runs pytest).
- A package.json `typecheck` script is joined to the `lint` script, or is its own check when lint comes from elsewhere.
- ruff runs through `uv run` when the project's dependencies or uv's default groups have it, else through `uvx` at the
  version pyproject.toml names.
- When none of the `testpaths` of the pytest config in pyproject.toml (or `tox.ini`, `setup.cfg`) exists, nor any other test file, no unit check is proposed and init says
  so. A `pytest.toml`, `.pytest.toml`, `pytest.ini` or `.pytest.ini`, which pytest reads instead, or options that collect
  files of other names in that same config (`python_files`, `--doctest-modules` in `addopts`) keep the proposal.
- No pytest check is proposed, and init says why, when pytest stops on the config it reads, or the `--ignore` and
  `--ignore-glob` options of its `addopts` leave out every test file (pytest collects nothing): such a check would
  fail on every commit. pytest stops on a file that does not parse as iniconfig (pytest's ini reader) or TOML reads
  it, a section or an option given twice included, and on one of its own options it cannot read: an unclosed quote
  in one it splits (`addopts`, `testpaths`, `python_files`), a TOML string where it needs a list.
- A pytest check without a runner (no `uv.lock` or `poetry.lock`) names `python`, or `python3` when only that is on
  PATH where init runs (Debian, Ubuntu and macOS outside a virtual environment): a check that cannot start fails
  with exit 127, which the re-run can only report as an environment failure (docs/code-verify.md).
- A Python repository without a pyproject.toml gets `python -m pytest -q --junitxml={junit}` when it has tests: a
  `setup.py`, `setup.cfg`, `requirements.txt`, `tox.ini` or pytest config with files pytest collects (init names
  that file as the source), or test files alone (init names their folder).
  The files pytest collects are found as pytest finds them, from the config it reads (the first of `pytest.toml`,
  `.pytest.toml`, `pytest.ini`, `.pytest.ini`, `pyproject.toml`'s `[tool.pytest]` or `[tool.pytest.ini_options]`,
  `tox.ini`'s `[pytest]`, `setup.cfg`'s `[tool:pytest]`), with values split as pytest splits them (quotes included):
  under the `testpaths` entries, globbed, or the whole repository when none matches, a file whose name or path
  matches `python_files` (`test_*.py` and `*_test.py` when it is not set; set empty, none), outside folders that match
  `norecursedirs` (by default `.*`, `build`, `dist`, `node_modules`, `venv`, `*.egg`, `_darcs`, `CVS`, `{arch}`),
  virtual environments and what the `--ignore` and `--ignore-glob` options of its `addopts` leave out; a file named in
  `testpaths` counts whatever its name. init reads files only: what a `conftest.py` adds or leaves out
  (`collect_ignore`, hooks) is not seen. It comes after the other
  files: a Makefile `test` target, a package.json test script, `go.mod` or `Cargo.toml` keep the unit check.
- In a Node repository the tracked lockfile names the package manager of the checks and of `[verify] prepare`, its install
  command ([the worktree](code-verify.md#the-verification-worktree)). An untracked lockfile counts only when there is no
  other, and gives no `prepare`.
- When a proposed check of a Next.js repository type-checks and git does not track `next-env.d.ts`, init prints a
  `prepare` that writes the file, for you to add: `npm ci && CI=1 npx next typegen && git checkout -q -- tsconfig.json`
  (`next build` before Next.js 15.5). Keep `CI=1` and the `git checkout`: Next.js otherwise installs missing type packages
  and leaves its own changes in `tsconfig.json`, and a commit broken there passes. The command loads `next.config`, so set
  the variables that file requires or list their env file in `copy`.

It adds `.benchbook/` to `.git/info/exclude` and pins
the checks in the ledger ([Checks pinned in the ledger](code-verify.md#checks-pinned-in-the-ledger)), so nothing needs committing.
For the team mode (CI as the verifier) commit the config to the branch the pieces start from with
`git add -f .benchbook/config.toml`. The declarations look like this:

```toml
[checks.pytest-media]
cmd = "uv run pytest tests/media --junitxml={junit}"   # {junit} becomes a temporary path outside the worktree
junit = true                                           # failing test ids come from that JUnit XML
timeout = 900                                          # seconds; the check's process group is killed after that

[checks.lint]
cmd = "uv run ruff check src"

[guard]
paths = ["tests/**", "**/conftest.py", ".benchbook/config.toml"]
base = "origin/main"
```

A check is a shell command run from the repository root; exit code 0 is a pass. `timeout` is in seconds (default
900, at most 86400). Keys other than `cmd`, `junit` and `timeout` are errors, so a misspelt key cannot quietly fall
back to a default.

`junit = true` also makes "nothing ran" visible. An exit code alone cannot tell a passing test run from one that
stopped before any test ran (code that exits with status 0 while the tests are collected, a filter that selects
nothing). With `junit = true`, exit code 0 is a pass only when the JUnit file exists and holds at least one testcase
that ran (not skipped) and none that failed or erred; otherwise the check fails with the part `exit 0, no JUnit
report` or `exit 0, no tests ran`, or, when a testcase failed, the failing test's. `check verify` and `check run`
both apply it (`check run` still exits with the command's code and records the failure). A check without `junit` is judged by its exit code only. The JUnit file is written by the code under test's
own process, so this catches a run that ended early, not a commit written to forge the report.

Guard globs are matched against the whole repository-relative path: `*`, `?` and `[...]` stay inside one
path segment, a `**` segment spans any number of them (`tests/**` is every file under `tests/`, `**/conftest.py`
is a conftest.py at any depth, the root included). Without `[guard] paths` the guard is `tests/**`,
`**/conftest.py` and `.benchbook/config.toml`.

## The lead's line

With the Claude Code hook plugin, a coding agent (foreground, or in the background as Claude Code runs every Agent
call by default) can report its commit with a final `DONE <sha>`
line, a `commit: <sha>` or `커밋: <sha>` line (one parenthesised tail may follow the sha, as in `커밋: 1a2b3c4 (feat/x,
/path/to/worktree)`), or a single unambiguous full SHA. Benchbook takes the piece
from the commit's `Benchbook-Piece:` trailer, the report's `piece:` line, or a unique local branch pointing to
that commit, in that order. A `piece:` line counts when it is not indented deeper than the list items before it
and not inside a fenced code block, so one written into a finding's description is not the reported piece. An
`approach: <name>` line, read by the same rule, names the approach the re-run's attempt records (a failure then lists
it under discarded approaches). The processor runs the same declared checks in a clean worktree and sends the
result back to the parent session: to the lead, after its next tool result, never to a subagent whose tool call
happens to come first. A completion that needs human review includes that information in the note.

### In a swarm

- Before launching each worker, the lead runs `benchbook piece start <branch> --paths ...` for it. That occupies the
  paths and turns the completion gate on for the branch; a branch with no live piece is not gated
  ([Path occupancy](code-pieces.md#path-occupancy)). Tell each worker its branch, and to end its report with `DONE <full sha>`.
- Each `DONE` queues one re-run. Re-runs run one at a time per database and writer, in their own lane of the hook
  spool, so a worker's `check run` or Bash-hook attempt is recorded within about a second even while re-runs are
  queued. Verdicts arrive one per re-run (`[verify] parallel_baseline` shortens those that need a merge-base
  run, see [The verification worktree](code-verify.md#the-verification-worktree)): merge the first pieces without waiting for every
  verdict.
- Merge a piece after its verdict line (`re-run passed`, `tests not weakened`, `checked: re-run`), not after its
  report. With the Claude Code plugin a lead's `git merge` or `git cherry-pick` of a reported commit waits for the
  verdict and holds one the verdict does not clear (docs/claude-code.md, "the merge gate").

In the integration step, for each piece an implementer reported done:

```bash
benchbook --agent lead check verify <piece> <commit> --reported-by <implementer>
```

Options: `--base REF` (default: the piece's recorded base, else `[guard] base`, else `origin/main`; see
[Stacked pieces](code-verify.md#stacked-pieces)), `--checks a,b` (a subset of the declared
checks: the attempt is recorded as partial and never verifies the completion, see below), `--claim ID` (the
completion claim the re-run is evidence for, as `pr pieces --claims` prints it: it must be about the piece and
commit, and its reporter is the implementer, so `--reported-by` may be left out), `--report-file F` (the
implementer's report), `--trace-ref JSON` (a JSON object, or `@file`, stored as the attempt's `trace_ref`: the CI
action puts its run's URL there), `--no-decide` (record only, even with lead authority). It prints one row per
check and exits 0 only when every check passed, 1 otherwise; `--json` gives the same as one JSON object.

What it does:

1. Resolves `<commit>` to a full sha and finds the merge-base of the base and the commit. The files changed between
   them (`git diff --name-only --no-renames`, so a deleted or moved-away test shows under its old path) that match
   the guard globs are `guard_files`. `checks_changed` says whether the `[checks]` table of the commit's
   config.toml differs from the merge-base's (parsed, so comments and layout do not count).
2. Runs the checks **declared at the merge-base** in a detached `git worktree` of the commit, each through the core
   runner with its timeout, so a commit that rewrites a check's command still gets the merge-base's. The worktree is
   removed afterwards, also after a timeout or an interrupt. The checks run without the ledger's credentials
   (`BENCHBOOK_TOKEN`, `BENCHBOOK_DATABASE_URL`, `BENCHBOOK_READER_PASSWORD`, their `ASSAY_` forms, `PGPASSWORD`,
   `PGPASSFILE`): the code under test is the implementer's and must not write as the verifier. The rest of the
   verifier's environment is kept; a check that needs a database password takes it from a variable of another name.
   `check run` runs in the implementer's own environment.
3. Records the completion claim of the report (status `proposed`; in the implementer's name, or under a token in
   the verifier's name with `payload.reported_by`; see [the completion claim](code-verify.md#what-is-recorded)), the attempt in
   the verifier's name, and a `supports` (every check passed) or `refutes` link from the attempt to the claim. An
   interrupted run is recorded with `run_status = "error"` and no link.
4. Decides, only with lead authority ([Verified completion](#verified-completion)), and prints the table and the
   decision.

The verifier is `--agent` or `BENCHBOOK_AGENT` when set (with `BENCHBOOK_TOKEN`, the token's agent), else
`verifier@<host>` (registered with the harness role), so a re-run without a name is recorded and not decided. It
must be a different agent from `--reported-by`; the command refuses to verify an agent's own report. The hook's
automatic re-run of a reported `DONE <sha>` runs as `rerun@<host>` (registered with the orchestrator role), or as
the token's agent under `BENCHBOOK_TOKEN`.

Verifying the same commit again is recorded too (the pack's `dedup_mode = "notify"`): the new attempt names the
first one in `duplicate_of`, and its link goes to the same completion claim.

### Fast checks for individual pieces

For a Python repository with media unit tests in `tests/media/` and cross-module tests in `tests/integration/`,
declare the media tests for a media piece. Run `python -m pytest -q tests/integration` in the regular PR CI job on
the combined changes. Keep shared tests and configuration guarded as usual.

In a local project where the merge-base has no committed Benchbook config, the lead can pin the module's full check
set before the implementer starts. Run these from the repository root with pytest installed in the verifier's Python
environment. This example uses a `main` branch and a piece branch called `media`.

```bash
benchbook init --pack code --yes
benchbook --agent lead piece start media --base main --paths 'media/**' \
  --check 'unit-media=python -m pytest -q tests/media --junitxml={junit}'
git switch -c media main
# Implement and commit the change, then report DONE <full SHA>.
```

If the lead already started the piece, run
`benchbook --agent lead check pin media --check 'unit-media=python -m pytest -q tests/media --junitxml={junit}'`
before work begins. When the implementer reports `DONE <full SHA>`, the automatic re-run uses the declarations, or
the lead can run the same verification directly:

```bash
benchbook --agent lead check verify media "$reported_sha" --reported-by impl-media
```

Set `reported_sha` to the full SHA in the report. A passing run of the entire pin can verify the piece under the
usual policy. A passing subset selected with `check verify --checks` is recorded as partial. Check changes, test
weakening and independence are still evaluated. [Checks pinned in the ledger](code-verify.md#checks-pinned-in-the-ledger).

In team mode, commit the module's check set as `[checks]` on a lead-maintained base before the piece branches.
The `media-base` branch in this example carries this declaration.

```toml
[checks.unit-media]
cmd = "python -m pytest -q tests/media --junitxml={junit}"
junit = true
```

Start the piece with `benchbook --agent lead piece start media --base media-base --paths 'media/**'` and branch
it from `media-base`. If CI runs the piece verification, use the same trusted base for that run. The GitHub Action
passes the PR's base explicitly. The committed declarations at the merge-base take precedence over a piece pin.
[Stacked pieces](code-verify.md#stacked-pieces).

## Verified completion

`verified` for a completion means exactly this: **the declared checks passed in an independent re-run** of the
reported commit, by an agent other than the one that implemented it, with no test weakened and no check changed,
and no finished attempt of that piece at that commit failed.

It does not mean the code is correct, that the checks test what the piece promised, or that a reviewer read it.
An exit code only says a command finished; whether the checks test the claim is decided by the person who declares
them. A commit that weakened a test ([Added tests and weakened tests](code-verify.md#added-tests-and-weakened-tests)) or changed
`[checks]` needs a person's judgement, however green its re-run; a commit that only adds tests does not. So does a
commit that is no new work of the report: an empty commit, or, when the reporting agent's start is known, one
committed before its run started.
A subagent that finds nothing to change and ends with `DONE <its HEAD>` gets a green re-run of code it did not write.

### The policy

The code pack's `pack.toml` declares it:

```toml
[verify]
rule = "all_pass"
min_runs = 1      # passing independent re-runs needed
min_authors = 2   # distinct agents needed, counting the implementer: the implementer and one other
```

`benchbook decide <claim> verified --oracle rerun --evidence <attempts>` on a completion is accepted only when all of
these hold; otherwise it is refused, and the message says why and that a person decides with `--oracle human`:

- every evidence id is a valid (not invalidated) attempt with `run_status = "ok"` of the claim's piece
  (`config.piece`) at its commit (`code_ref`);
- at least `min_runs` of them are by agents other than the implementer (see below), from at least
  `min_authors - 1` such agents, each with every name in `checks_declared` among its `checks` (not partial),
  `checks_passed == checks_total`, `checks_total > 0`, and one `ok` result per counted check. Both
  `guard_weakened` and `checks_changed` must be stored as `false` (an attempt without `guard_weakened` is read by
  `guard_touched`);
- no valid finished attempt of that piece at that commit, cited or not and by anyone, failed a check, weakened a
  test or changed `[checks]`. A clean re-run does not wash out another run's guard flag, and runs that
  disagree are a person's call. Nor does a decision stored with the claim's reports find the commit no new work of
  them (`metrics.commit_not_new`, [A DONE at a commit the report did not make](code-verify.md#a-done-at-a-commit-the-report-did-not-make)). A lead who finds a run was broken (no network, wrong machine) invalidates it
  (`benchbook decide <attempt> invalidated --oracle environment ...`) and it stops counting;
- the deciding agent is not the implementer, whatever the oracle (`human` included).

The `human` oracle stays open for everything else: a person can verify a commit that changed a test on purpose,
and the decision is recorded with oracle `human`. Other packs (core, ml-research) keep the replication rule
(`rule = "replication"`, the default): seeds, authors and the baseline, as in [concepts.md](concepts.md).

Claim status is the latest decision (`v_claim_status`); refuting links are counted there (`n_refute`) but do not
change the status by themselves. What keeps a completion with a failing re-run from being verified is the third
rule above, not the view. The state graph still applies: a claim goes `proposed -> supported -> verified`, and
`refuted` is final.

### Reuse a CI re-run

When CI records an independent `check verify --no-decide` attempt in the shared ledger, the lead can cite it in a
decision after checking its provenance and scope. The GitHub Action records the attempt this way by default.
[CI evidence and the PR summary](code-ci.md#ci-evidence-and-the-pr-summary).

- Confirm that the attempt and completion refer to the same piece and full commit SHA. Match the recorded
  `guard_base_sha` to the intended base SHA and confirm the effective check definitions, guard and worktree setup.
  For a committed config, inspect the declarations at the merge-base of that recorded base and the commit.
  For a pin, inspect the claim identified by `checks_pin_id` and compare the attempt's `checks_sha256` to the
  intended pin's hash.
- Check that the attempt is valid and came from a clean, independent `check verify` run, that all declared checks
  passed, and that `guard_weakened` and `checks_changed` are both false. Confirm the recorded author and
  `trace_ref` against the trusted CI run. A PR URL or green badge alone cannot establish those facts.
- Check the other attempts of the piece at the same commit under the policy above. If the record or trusted CI
  provenance cannot establish any required fact, run `check verify` again with the intended base and declarations.

Use `benchbook --json get "$attempt"` to inspect the ledger record and `benchbook --json get "$claim"` to check the
completion's status. Substitute the saved experiment and claim IDs. For a claim still in `proposed`, record
`supported` first. Run the last command for a supported claim.

```bash
benchbook --agent lead decide "$claim" supported --oracle rerun --evidence "$attempt" \
  --rationale "Independent CI ran and passed this piece's complete declared checks"
benchbook --agent lead decide "$claim" verified --oracle rerun --evidence "$attempt" \
  --rationale "CI provenance, commit, base and check definitions confirmed"
```

### Who the implementer is

The *reporter* of a completion claim is the agent in `payload.reported_by` when the claim's author has the
orchestrator, human or harness role (it records a report for someone else, as `check verify` does under a token,
below), and otherwise the author itself, whatever name a worker put in its payload.

The implementers of a completion claim are:

- the claim's author and the agent named in `payload.reported_by`, if any; when the author has the orchestrator,
  human or harness role and names a different `reported_by`, only that reporter. A worker that names someone else
  stays an implementer: naming another reporter can only add to the set;
- and the reporter of every other completion claim of the same piece and commit (same payload `piece` and
  `commit`, or both tags), whoever wrote it. A second claim can add a name and never take one out, so an agent
  cannot drop itself from the set by having a lead or CI record the piece again. An agent that claims someone else's
  piece only makes itself an implementer of it too. A worker's `reported_by` reaches only its own claim, so a worker
  cannot put the lead or CI into the set of someone else's completion.

Attempts by an implementer, the reporter's own passing runs included, never count as independent, and an
implementer cannot decide the completion. The rule (`decide`, `check_rerun`), `check verify`'s decision and
`pr summary` read the same set.
A run recorded from the implementer's checkout (`metrics.via` set by `check run` or the Bash hook) never counts
as independent either, whoever its author is: the hook records it as `hook`. Its failure still blocks the commit.
A run with `worktree_dirty` true did not test the commit it names and is no attempt of that commit at all.

### What `check verify` decides

With lead authority (the verifier has the orchestrator or human role: `--agent lead`, or a lead's token),
`check verify <piece> <commit> --reported-by <implementer>` decides after recording. There are three outcomes:

1. **verified**: the rule above accepts the re-run. verify asks it first (`Ledger.check_rerun`, which writes
   nothing), then writes `supported` and `verified` (oracle `rerun`). The evidence is the re-run and the earlier
   passing attempts of that commit; `oracle_detail.rerun_check` names the implementer and the independent authors.
2. **inconclusive**: an earlier valid finished attempt of the piece at the commit disagrees with the re-run, in
   either direction (the implementer's passing run against a failing re-run, or a re-run that now passes after one
   failed). The decision's evidence holds the re-run's id and the disagreeing attempts' ids.
3. **No decision, a person decides**: the commit weakened a test or changed `[checks]`. The output names
   the changed files and the `benchbook decide ... --oracle human` line to run.

Otherwise nothing is decided and the output says why: a check failed and no earlier pass disagrees (the refutes
link records it; `refuted` is final, so a person decides it, or the implementer reports a fixed commit), the
claim is already `verified` (a second verify of the same commit is recorded as a repeat with `duplicate_of`), or
the rule refused (its message is printed). Without lead authority (the default `verifier@<host>` has the harness
role) verify records the claim, the attempt and the link, decides nothing, and says so; a lead can decide later
from those records.

With lead authority verify also supersedes the piece's earlier completions that nobody has decided: when the
implementer reports the piece done again (after fixes, after a review), each completion of the same piece name at
another commit, recorded before this one and still `proposed` or `inconclusive`, gets the decision `superseded`
(oracle `none`, `oracle_detail.superseded_by` naming the new claim, decided by the verifier) and a `supersedes` link
from the new claim, in one transaction. It is a replacement, not a judgement of the old report: a `supported`,
`verified`, `refuted` or `retracted` completion is never superseded, nor is another report of the same commit or
one at a commit that descends from the new one (the new report is then of older work). A new completion that is
`refuted` or `retracted` when the transaction runs replaces nothing, whatever its re-run says; one still `proposed`
or `inconclusive` does, since the implementer reported the piece again either way. `--no-decide` or a verifier
without lead authority supersedes nothing. The decision line names the claims it superseded, and `--json`
lists them under `superseded`. A re-run of a completion already superseded (queued before the new report, say) is
recorded and linked as usual and decides nothing: superseded is final, and the line says which claim replaced it.
A supersede of a claim waits while a re-run of it is deciding (from the status read its decision is based on through
the decision it writes), so the two never interleave: a supersede that came first ends the re-run as above, one that
comes during it applies after the decision.

The automatic re-run of a subagent's report (`benchbook hook agent-result`) decides as `rerun@<host>` (orchestrator
role), or as the token's agent with the token's role. When it passed and still decided nothing, its line says why
after `checked: none`, for example `checked: none (recorded by a worker agent; a lead decides)`.

Each report gets its own line: the reporting agent (its type and id), its text, and when its run started decide it,
and the merge gate reads the line of the commit's latest report. A line made without the report's start gives way
to the one made with it when the report's other hook event brings the start ([A DONE at a commit the report did
not make](code-verify.md#a-done-at-a-commit-the-report-did-not-make)). A finished run's line serves another report only
when the two share the claim and what the start says about the commit (the same report from its other hook, or an
agent of the same type that also started before, or also after, the commit); an environment failure serves only
the report it was for.

It also retries a failure once. When every declared check ran, one failed, nothing guarded was weakened and
`[checks]` did not change, the failed run is recorded first (`metrics.retry`: `failed; retried`), with no discarded
approach and under an id derived from the request's receipt, so a request interrupted during the retry only
retries the next time. Then every declared check runs again in a fresh worktree (with the JUnit count comparison
when guarded files changed), recorded under the receipt with `metrics.retry_of` (the failed run) and
`metrics.first_signature`:

| the retry | `metrics.retry` | line | decision, dead end |
|---|---|---|---|
| passes | `passed on a retry after a failed run` | `re-run failed (<signature>), then passed on a retry ... attempts disagree (c:…; failed run e:…)` | **inconclusive** (the runs disagree); none |
| fails the same way | `failed again on a retry` | `re-run failed, and again on a retry ... (c:…; runs e:…, e:…)` | none decided; the retry leaves the discarded approach |
| fails differently | `failed again on a retry, differently` | `... and again on a retry with a different failure ...` | none decided; no dead end, since neither failure repeated |
| cannot run (its prepare step failed) | `retry could not run` | `re-run failed` | the original failure is the only check evidence and leaves the dead end. Processing the same receipt again returns that result |

A passing retry that ran fewer tests requires a person's review. What the lead can run after each verdict is in
docs/claude-code.md, "the merge gate". `check verify` run by hand does not retry.

A lead who finds a failure is not the piece's (a flaky test, the machine) invalidates the failed run and runs
`check verify` itself, with `--reported-by`, which then decides from the passing runs. The oracle records the cause:
`environment` when the run's environment spoiled it (the machine, the network), `human` otherwise:

```bash
benchbook --agent lead decide e:<failed run> invalidated --oracle human --rationale "flaky socket test, not the piece"
benchbook --agent lead check verify <piece> <sha> --reported-by <worker>
```

`--json` adds `decision` (`verified`, `inconclusive` or null), `decision_reason`, `needs_person`, `evidence`,
`decisions` and `superseded`. The exit code still says only whether every check passed.

### Local mode and tokens

In local mode (the owner's database URL), agent names are whatever a process says it is, and roles are given when a
name is first used. The rules above stop an agent from verifying its own report under its own name, and stop the
lead from counting the implementer's own runs. They cannot stop an implementer from reporting as `impl` and
re-running as `impl-2`, or from registering a name with the orchestrator role and deciding. Independence in local
mode catches honest mistakes, not forgery.

With per-agent tokens ([multi-machine.md](multi-machine.md)) every row carries the agent whose token wrote it. A
worker token records only in its own name and decides nothing, so its runs never count for its own completion and
the independent re-run is the lead's or a CI agent's. Since a token is one agent, `check verify` under a token
proposes the claim in the verifier's name with `--reported-by` in `payload.reported_by`, which makes the reporter
the implementer ([Who the implementer is](#who-the-implementer-is)). Tokens do not cover an operator who issues one
person two names, nor the lead's role itself, which is trusted to record for others.

## The numbers

The false completion rate and the number of completions that touched guarded paths, in one `benchbook sql`
statement over the reader's views:

```sql
WITH done AS (
  SELECT id, tags, n_support, n_refute FROM v_claim_status WHERE kind = 'completion'
), touched AS (
  SELECT d.id,
         bool_or((e.metrics ->> 'guard_touched')::boolean) AS guard_touched,
         bool_or((e.metrics ->> 'checks_changed')::boolean) AS checks_changed
  FROM done d
  JOIN v_leaderboard e ON d.tags @> ARRAY['piece:' || (e.config ->> 'piece'), 'commit:' || e.code_ref]
  GROUP BY d.id
)
SELECT count(*) AS completions,
       count(*) FILTER (WHERE n_support + n_refute > 0) AS rerun,
       count(*) FILTER (WHERE n_refute > 0) AS false_completions,
       round(count(*) FILTER (WHERE n_refute > 0)::numeric
             / nullif(count(*) FILTER (WHERE n_support + n_refute > 0), 0), 3) AS false_completion_rate,
       count(*) FILTER (WHERE t.guard_touched) AS touched_guard,
       count(*) FILTER (WHERE t.checks_changed) AS changed_checks
FROM done d LEFT JOIN touched t USING (id)
```

-  `completions`: reported completions (one claim per piece, commit and reporter). `rerun`: those with at least one
  finished re-run linked to them: a pass of every declared check, or a failure (a pass of only some checks is not
  linked). `false_completions`: those with at least one re-run in which a check failed. The rate is over `rerun`;
  invalidated attempts do not count (`v_claim_status` leaves them out).
- `touched_guard` and `changed_checks`: completions whose commit changed a guarded path, or the `[checks]` table.
- The guard columns read the attempts' metrics through `v_leaderboard`, which holds finished runs with a primary
  value, at most 50 per partition. With the pack's defaults (metric `checks_passed`, partition by piece) that is
  every finished verification of a piece up to its 50th. A project created without them gets no rows there.

```bash
benchbook sql "$(cat false-completion.sql)"
```

## Sections on other pages

A link to one of this page's former sections lands here; follow it to where the section is now.

- <a id="path-occupancy"></a>[Path occupancy](code-pieces.md#path-occupancy)
- <a id="what-is-recorded"></a>[What is recorded](code-verify.md#what-is-recorded)
- <a id="checks-pinned-in-the-ledger"></a>[Checks pinned in the ledger](code-verify.md#checks-pinned-in-the-ledger)
- <a id="the-verification-worktree"></a>[The verification worktree](code-verify.md#the-verification-worktree)
- <a id="environment-failures"></a>[Environment failures](code-verify.md#environment-failures)
- <a id="added-tests-and-weakened-tests"></a>[Added tests and weakened tests](code-verify.md#added-tests-and-weakened-tests)
- <a id="failure-signatures"></a>[Failure signatures](code-verify.md#failure-signatures)
- <a id="seen-before"></a>[Seen before](code-verify.md#seen-before)
- <a id="discarded-approaches"></a>[Discarded approaches](code-verify.md#discarded-approaches)
- <a id="the-brief"></a>[The brief](code-brief.md#the-brief)
- <a id="reads-that-changed-a-plan"></a>[Reads that changed a plan](code-brief.md#reads-that-changed-a-plan)
- <a id="ci-evidence-and-the-pr-summary"></a>[CI evidence and the PR summary](code-ci.md#ci-evidence-and-the-pr-summary)
- <a id="out-of-scope-findings"></a>[Out-of-scope findings](code-findings.md#out-of-scope-findings)
- <a id="which-reports-are-read"></a>[Which reports are read](code-findings.md#which-reports-are-read)
- <a id="what-counts-as-a-finding"></a>[What counts as a finding](code-findings.md#what-counts-as-a-finding)
- <a id="what-is-recorded-1"></a>[What is recorded](code-findings.md#what-is-recorded)
- <a id="deciding"></a>[Deciding](code-findings.md#deciding)
- <a id="reading-open-findings"></a>[Reading open findings](code-findings.md#reading-open-findings)
- <a id="the-implementers-runs-benchbook-check-run"></a>[The implementer's runs: `benchbook check run`](code-verify.md#the-implementers-runs-benchbook-check-run)
- <a id="record-coverage"></a>[Record coverage](code-brief.md#record-coverage)
