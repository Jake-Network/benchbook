# Coding work: re-runs and what they record

Part of [the code pack](code.md).

## What is recorded

One attempt:

```
config     {"piece": "media-upload-dedupe", "checks": ["pytest-media", "lint"]}
code_ref   "a1b2c3d4..."                       # the full commit sha
metrics    {"checks_passed": 1, "checks_total": 2,
            "checks": {"pytest-media": "fail", "lint": "ok"}, "checks_declared": ["pytest-media", "lint"],
            "check_definitions": {"pytest-media": "5f0c...", "lint": "91ab..."},
            "failure_signature": "pytest-media:tests.media.test_upload::test_reupload_same_file:AssertionError",
            "guard_touched": false, "guard_files": [], "checks_changed": false}
run_status "ok"                                # the checks ran to the end; a failing check is a result
notes      "check verify: base origin/main 0123..., merge-base 4567...; checks from .benchbook/config.toml ..."
```

A check's status is `ok`, `fail`, `timeout` or `not_run` (after an interruption). The failure signature is described
in [Failure signatures](#failure-signatures). `guard_files` keeps the first 100 paths; `guard_touched` counts all.
`checks_declared` names every check declared at the merge-base: a run of fewer (`--checks`) is *partial*. Its
failures count (a failing partial run refutes the claim), but a partial pass is never evidence of `verified`: it is
not a re-run in [the numbers](code.md#the-numbers), and `check verify` decides nothing on it. `check_definitions`
hashes each run check's cmd, junit and timeout.

The completion claim: statement `<piece> is complete at <sha12>`, tags `piece:<piece>` and `commit:<sha>`,
payload `{"piece", "commit", "reported_checks"}` and, with `--report-file`, `"report": {"sha256", "bytes"}`.
`reported_checks` lists the declared check names the report mentions.

A claim's identity is (piece, commit, reporter), not its statement. `check verify` reuses a claim only when it
carries both tags, its payload names the same piece and commit, and its reporter is `--reported-by` (see [Who the
implementer is](code.md#who-the-implementer-is)) or the verifier wrote it as this call would. Otherwise it proposes a
new one, named `<piece> is complete at <sha12>, reported by <reporter>` when another agent's claim holds the usual
statement. So nobody can take a completion first, and a claim with a wrong commit in its payload does not block the
piece.

**Never stored:** the diff, the check output, the report's text. The output is shown to whoever runs the command and
deleted with the worktree.

A failing verification also prints an earlier attempt of the piece that failed the same way ([Seen
before](#seen-before)) and leaves a [discarded approach](#discarded-approaches).

## Checks pinned in the ledger

`check verify` reads the `[checks]` committed at the merge-base when there are any: that is the team mode. So that a
person trying benchbook on a team repository need not commit a tool's config, the declarations can instead be
**pinned in the ledger** before the work starts:

```
benchbook init --pack code              # .benchbook/ goes to .git/info/exclude; the [checks] of config.toml are pinned
benchbook check pin                     # pin the working tree's [checks], [guard] and [verify] for the project again
benchbook check pin media --check 'unit=uv run pytest tests/media --junitxml={junit}'   # one piece's own checks
benchbook piece start media --paths 'media/**' --check 'unit=uv run pytest tests/media'  # the same, at the start
```

A pin is a `note` claim tagged `checks-pin` and `piece:<piece>` (`piece:*` for the project), holding the checks,
the guard paths, the `[verify]` table and their sha256. A new pin is a new claim; pinning what the newest pin of that
scope already holds records nothing.

When the merge-base has neither `.benchbook/config.toml` nor the pre-rename `.assay/config.toml`, `check verify` uses
the newest pin of the piece, else of the project, leaving out pins written by any implementer of the piece at that
commit. A config.toml at the merge-base must declare valid `[checks]`: with an empty or broken table `check verify`
refuses and reads no pin. The attempt's metrics name the pin (`checks_source = "pin"`, `checks_pin`,
`checks_sha256`), and `checks_changed` is true when:

- the pin was taken from config.toml (`init`, `check pin` without `--check`) and the working tree's config.toml no
  longer hashes to it (an implementer in a linked worktree reads the main checkout's config.toml), or
- the piece's first attempt ran before the pin in effect now, under no pin or another one. A lead may re-pin after a
  failure, and a person then decides that piece once.

In the first case the failure may be the pin's: the metrics add `checks_pin_stale = true`, the failure leaves no
discarded approach, and the output says:

```
checks from pin c:1a2b3c4d; .benchbook/config.toml changed after it; run benchbook --agent lead check pin
```

When a piece's pin ran, the command names the piece (`check pin media`).
`benchbook doctor` shows the project pin's mismatch as its `checks pin` line. A pin needs an agent name; the lead's
is `benchbook --agent lead check pin`.

A commit that adds its own config.toml still counts as a `[checks]` change (`checks_config_changed = true`).

## The verification worktree

`check verify` runs the checks in a fresh detached worktree of the commit, so files git ignores (`.env`,
`.venv`, `node_modules`) are not there. `[verify]` says what the worktree needs first:

```toml
[verify]
copy = [".env"]                 # copied from the working tree's root to the same place in the worktree
prepare = "uv sync --frozen"    # run in the worktree before the first check
prepare_timeout = 600           # seconds (default 600)
parallel_baseline = false       # true: the merge-base's JUnit run for test counts goes beside the commit's (below)
```

`copy` takes untracked regular files inside the working tree (from a linked worktree, its own file when it has one,
else the main worktree's); anything else fails the preparation. When the preparation fails, no check runs: the attempt
is an [environment failure](#environment-failures) that links nothing to the completion. `[verify]` comes from where
the checks come from: the merge-base's config.toml, or the pin.

`parallel_baseline = true` runs the merge-base run that counts JUnit testcases ([Added tests and weakened
tests](#added-tests-and-weakened-tests)) beside the commit's checks instead of after them. The verdicts are the same
(`tests/test_mutations.py` runs every row both ways). Leave it off when two copies of the checks would share
something: a fixed port, a database, a lock file, a directory outside the worktree.

Every run of the checks has its own `BENCHBOOK_RUN_ID` in its environment (12 hex characters), shared by `prepare`
and every check of that run. Name what a check makes outside the worktree after it, with a fallback
for runs benchbook does not start: a test database `app_test_${BENCHBOOK_RUN_ID:-$$}`, a port, a bucket.

### Environment failures

A check can fail in the clean worktree for reasons that are not the commit's: a missing `.env`, a service that is
down. It can also fail at the merge-base by design, because making it pass is the piece's job. The two look the same,
so a failing check is an environment failure only when

1. one of these holds:
   - only type declarations are missing: `tsc` failed only on "cannot find module" (TS2307) for images or CSS
     modules the merge-base has (an ignored `next-env.d.ts`), and the piece changed none of the files involved, or
   - its program is not on this machine: the check is one simple command, it exited 127, and the shell's message
     names its first word, which is not on PATH (`sh: 1: python: not found`); or it is `python -m pytest` and the
     output says `No module named pytest`. A program named by a path, a compound command or a PATH into the
     repository does not count. The message says to install the program or change the check's `cmd`, or
   - the implementer's own run of this commit passed it: a clean-checkout attempt from `benchbook check run` or the
     Bash hook, by one of the piece's reporters, with the same check definition. Run `benchbook --agent NAME check
     run ...` (or set `BENCHBOOK_AGENT`) with the name the report goes under, and
2. run again at the merge-base, now, in a clean worktree with the same `[verify]` preparation, it fails the same
   way (the same signature element, or every failing JUnit test fails there too).

When every failing check is an environment failure, the attempt is `run_status = "error"` with
`metrics.environment = true`, and no refutes link or discarded approach is written; the command says "environment:
unit fails the same way at the merge-base a1b2c3d4e5f6; not counted against the piece". Otherwise the failure refutes
the claim. Declaring `[verify] copy` (above) avoids the question for known files.

A service the checks need (a database, object storage, a queue) avoids it the same way: probe it at the end of
`prepare`, so that an outage fails the preparation, which runs no check and refutes nothing:

```toml
[verify]
prepare = "uv sync --frozen && curl -sf http://127.0.0.1:8333/ >/dev/null && pg_isready -q -h 127.0.0.1"
```

The attempt and the lead's line name the step and how it exited, never its output:
`environment failure ([verify] prepare (uv sync --frozen && curl ...) exit 7)`. Give a probe an exit code of its own
(`curl -sf ... || exit 75`).

`benchbook init` reads a compose file at the repository root and writes commented `prepare` lines into `[verify]` that
check its services with published ports are running. Keep the services the tests use and put the line in place of the
proposed `prepare`: a service the tests never use would make every re-run an environment failure. `benchbook doctor`
warns (`WARN service probe`) when 3 or more pieces' re-runs failed one environment suspected failure in the last 7
days and `prepare` probes no service.

### A failure its base has too

A failed re-run that is not an environment failure runs each failing JUnit check once more at the base (the merge-base
of the commit and the piece's base) and keeps the result in `metrics.base_attribution`: per check `fails_at_base`,
`passes_at_base` or `fails_otherwise_at_base`, and the base's `source` (`piece` for a lead's `piece base`, `cli`,
`config`, `default`). It decides nothing: a piece's goal tests fail at its base by design. When every failing check
fails there the same way and a lead recorded that base (`piece base`), the brief adds `· fails at its base <sha> too`
to the piece's lines and `benchbook status` counts the piece as `fail at their base too`: a piece stacked on a broken
one, whose base is to be fixed first.

### After the environment is back

When a service was down while pieces were re-run, `benchbook status` shows them as `environment suspected`. Once the
service is back, one command re-runs them:

```bash
benchbook --agent lead check reverify                                   # the environment suspected pieces
benchbook --agent lead check reverify --state rerun_environment,rerun_mismatch,rerun_base
benchbook --agent lead check reverify --piece media-upload --piece auth-refresh
```

Each piece's latest reported commit (of a [planned piece](code-plan.md), its last try's) is re-run as `check verify` runs it; one line per piece, then `reverify: 18
pieces: 17 pass now, 1 still fails (1 with a test that passes at its base)`. A `[verify] prepare` that fails stops
the command: the service is still down.

A piece that passes now stays a mismatch until someone decides. For each failed run with evidence of the
environment (its signature is environment suspected, or 3 or more other pieces that failed the same way pass now),
reverify prints `benchbook decide <run> invalidated --oracle environment`; with `--invalidate-environment` it
invalidates those runs and decides from the passing run. A failed run without such evidence is left to a person.

### Added tests and weakened tests

A piece usually adds tests. `check verify` splits the guarded files a commit changed (`[guard] paths`, by default
`tests/**`, `**/conftest.py` and `.benchbook/config.toml`) by what the change did:

| change | metrics | a person decides? |
| --- | --- | --- |
| a new file, or lines added to a file with none deleted or changed; a new binary file only when it is data, not a format Python loads code from (`.so`, `.pyc`, `.pth`, `.whl`...) | `guard_added_files` | no |
| a new `conftest.py` that cannot bring a hook (below) | `guard_added_files` | no |
| names added to an import in a Python file that still imports every name it did | `guard_added_files` | no |
| any other line deleted or changed, a file deleted, a binary change | `guard_weakened_files` | yes |
| an added line with a skip marker (`pytest.mark.skip`, `pytest.mark.xfail`, `pytest.skip(`, `it.skip(`, `xit(`, `t.Skip(`, `#[ignore]`, `@Disabled`, ...) | `guard_weakened_files` | yes |
| any other change to a `conftest.py` (an autouse fixture or hook can weaken every test) | `guard_weakened_files` | yes |
| a change to pytest's config, in any folder, whatever `[guard] paths` says: a `pytest.toml` or `pytest.ini`, the pytest tables of `pyproject.toml`, `tox.ini` or `setup.cfg` (compared parsed), or a config or `@` arguments file a check passes to pytest | `guard_weakened_files` | yes |
| a JUnit check ran fewer testcases than it did at the merge-base | `fewer_tests_checks`, `tests_before`, `tests_after` | yes |

`guard_weakened` is true for the last five. The all_pass rule, `check verify`'s decision and the PR summary block
on `guard_weakened` and `checks_changed`, not on `guard_touched` (any guarded file changed). The testcase counts
come from a fresh merge-base run of the JUnit checks, made when a guarded file changed.

`guard_weakened_reasons` gives a rough reading per weakened file (`N tests removed`, `skip marker added`,
`N assert lines rewritten`, ...), shown beside the file to the person who decides. It decides nothing itself.

**A new conftest.py in a new folder** (no file at the merge-base sits in its folder or below) is a test added, like a
new test module: its fixtures reach only the new tests below it. It is weakened when it could bring a hook, which
reaches every test: it binds or names a `pytest_` name in the code pytest runs on import (`pytest_plugins`
included), has a `*` import, does not parse, or carries a skip marker (DECISIONS.md, "A new conftest.py in a new folder
is a new test module"). `Conftest.py` in any case counts as `conftest.py`.

**A new conftest.py that only imports**, in an existing folder, is a test added when every statement is an import of
plain fixtures (a `def` with no decorator or a plain `pytest.fixture`, not autouse) from repository modules that
are inert (only imports and defs), and every name a fixture registers under appears in no file of the repository at
the merge-base, so it replaces no fixture an existing test requests. Otherwise it is weakened.

### Stacked pieces

The guard compares a commit with its merge-base with the piece's base. A piece that branches from another piece must
be compared with that piece's tip: against `origin/main` every test the pieces below it changed counts as its own.
So the lead records each piece's base in the ledger before the piece starts:

```bash
benchbook --agent lead piece base piece-2 piece-1            # piece-2 branches from piece-1's branch
benchbook --agent lead piece start piece-3 --paths 'src/x/**' --base piece-2   # the same, when starting it
```

A record is a `note` claim tagged `guard-base` and `piece:<piece>`, payload `{"ref", "sha"}`: the commit the ref
named then, so moving the branch later does not move the base. Only an agent with the orchestrator or human role
records one (on an owner connection, `--agent lead`). Every run of the piece picks its base in this order:

1. `check verify --base REF` (`guard_base_source = "cli"`), as the GitHub Action passes the pull request's base;
2. the newest record for the piece by a lead that is not its implementer (`"piece"`), unless its commit is missing
   or the commit under test is that commit or behind it;
3. `[guard] base` in config.toml (`"config"`);
4. `origin/main` (`"default"`).

`check verify`, the hook's automatic re-run, `check run` and the Bash hook's attempts all use it and record
`guard_base_source` and `guard_base_sha`. One attempt of the piece at the commit that weakened a test sends the
completion to a person, whichever run it was. Records by the piece's implementers are left out, as for
[pins](#checks-pinned-in-the-ledger): an implementer that records its own last commit as the base would leave its
guard empty.

Record the base before the piece starts: attempts are append-only, so a run recorded before keeps the guard it was
recorded with. When the piece below moves (review commits, a rebase) and the piece is moved onto it, record the base
again.

### A DONE at a commit the report did not make

When the reported commit holds none of the reported work (a subagent finds the bug already fixed, changes nothing and
ends with `DONE <HEAD>`), a green re-run would verify code someone else wrote. `check verify` records the attempt as
usual and adds `metrics.commit_not_new`, the reason, when:

- the commit is empty (one parent and the same tree), or
- it was committed more than 2 minutes before the reporting agent's run started, with `metrics.commit_not_new_for`
  naming that reporter. The hook's automatic re-run takes the start from the subagent's transcript;
  `check verify --started-at <ISO 8601>` gives it by hand and needs `--reported-by` or `--claim`.

Without a start, a commit the base already has is verified as usual.

The decision is the report's, stored on the attempt its re-run records. The lead's line says `..., tests not weakened;
the commit is no new work of this report (...); needs review`, so a merge waits as for a weakened test. A failing
re-run still refutes. Agents of one type share a reporter name, so: an empty commit holds every claim of it; a commit
that no report of the reporter started before, and some report started after, holds the claim (`check verify` names
`decide --as human`, and `decide --oracle rerun` is refused); one report that started before the commit clears it.

The automatic re-run learns the start from the report's second hook event (PostToolUse or SubagentStop), which
queues the re-run again and replaces the line of the run without it. Verified, retracted and refuted are final: the
new line then says so (`the claim was already verified`) and a person decides.

## The implementer's runs: `benchbook check run`

Verification above is the lead's. The implementer's own runs of the declared checks are recorded too, without asking
it to do anything more than run a check. The lead writes the piece's completion condition as

```bash
benchbook check run <name> [--piece P] [--approach A]
```

- It runs `[checks.<name>]` as the current checkout declares it, from the repository root. The output is the
  command's, byte for byte (`cmd 2>&1`), and so is the exit code: 124 after the check's timeout, 128+N after signal N.
  When the check cannot start (no such check, no project, no piece, not in a git repository) it exits 2, says why on
  stderr and records nothing.
- The piece is `--piece`, else `BENCHBOOK_PIECE`, else the current branch name.
- It adds one line on stderr after the output: `benchbook: unit ok (exit 0, 1.2s), piece media at
  1a2b3c4d5e6f; queued for the ledger (...)`.
- It never waits for the database. The result goes to the local hook spool and its background processor records it;
  when the database is down, the entry waits and `benchbook hook replay` records it. It adds at most 300 ms to a check.

The attempt has check verify's shape ([What is recorded](#what-is-recorded)), with `code_ref` the HEAD the check
ran at and two more metrics:

- `via` is `check-run`, or `bash-hook` for a run the Claude Code hook saw (docs/claude-code.md). Either way it is
  the implementer's own run, never an independent re-run.
- `worktree_dirty` is true when the checkout had uncommitted or untracked paths: the run tested something other than
  HEAD, and the completion gate does not count it. Commit first.

The guard columns are computed against the piece's base as check verify does ([Stacked pieces](#stacked-pieces)); when
they cannot be, they are left out and the notes say why (a missing `guard_touched` is not `false`). The author is
`--agent` or `BENCHBOOK_AGENT`, else `hook`, or under `BENCHBOOK_TOKEN` the token's agent. After a failure, a second
stderr line names an earlier attempt of the piece that failed the same way ([Seen before](#seen-before)), and a
failed run of a clean checkout leaves a [discarded approach](#discarded-approaches). `--approach` (or
`BENCHBOOK_APPROACH`) names what the run tries.

## Failure signatures

A failed check is signed so that the same failure gives the same short string in every run, and a different failure a
different one (`src/benchbook/checks/signature.py`). Per failing check, from the most specific source the run has:

| source | part | example |
| --- | --- | --- |
| JUnit XML (`junit = true`) | the first failing test id in sorted order and its exception type; with several, how many more and a hash of the whole set | `tests.media.test_upload::test_reupload:AssertionError`, `tests.a::test_x:KeyError +2 more #3fa2b1c0`, `tests.db::test_a:OperationalError +40 more, all OperationalError #9e01c2d4` |
| TypeScript compiler output (`error TS2322` lines, plain or `--pretty`) | the first (code, file) pair in sorted order, the same way | `tsc TS2322 src/media/upload.ts` |
| anything else | the exit code and the sha256 (16 hex) of the normalised last error line | `exit 1:9c1d5e0a7b3f2d14` |
| a timeout | | `timeout` |

The attempt's `failure_signature` joins the failing checks' parts in run order: `unit:exit 1:9c1d...; types:tsc
TS2322 src/a.ts`. Two attempts *fail the same way on a check* when they share one such `check:part` element.

Without JUnit, the hash is of the last error line in the output, with wrapper lines (`make: ***`, `npm ERR!`) and
result counts skipped, and with paths, times, ids and free-standing numbers normalised away. So two failures whose
last error line differs only in numbers (`expected 200, got 503` and `got 404`), or is the same generic message,
sign the same. Declare `junit = true` with a JUnit reporter (pytest `--junitxml`, jest-junit, go-junit-report, cargo
nextest) where that matters.

**Never stored:** the output, and the line the hash was taken from. Only the signature: test ids and exception types,
TypeScript error codes and file paths, an exit code and a hash.

### Seen before

When a check fails with a signature that an earlier attempt of the same piece already has, the run says so. A match
is a notice; nothing is refused and the exit code is the check's.

```
benchbook: fails fail (exit 3, 0.0s), piece media at 1a2b3c4d5e6f; queued for the ledger (...)
benchbook: seen before: piece media failed the same way in e:91c0a2f1 (impl-a, 2h ago, approach hash-before-put);
3 earlier attempt(s) with this failure, approaches: hash-before-put, retry-loop. A notice: nothing was refused.
```

A match is a valid, finished attempt of the same piece whose `failure_signature` shares a `check:part` element with
this run's, from any agent or machine recording into the same ledger. `check run` looks only after a failure, for at
most 2 seconds, and prints nothing on a timeout or error. `check verify` prints the same line under its table;
`--json` has `seen_before` (attempt ids) and `seen_before_approaches`.

## Discarded approaches

A finished attempt of a commit that failed leaves an observation claim meaning "this approach was tried on this piece
and failed this way". The convention (the PR summary counts these):

```
kind       observation
statement  "Approach hash-before-put on piece media-upload failed: unit:tests.media...:AssertionError"
           ("An attempt without a named approach on piece ... failed: ..." when none was named)
tags       discarded
           piece:<piece>
           approach:<name>    when the attempt names its approach
           mod:<name>         each mod: tag of the piece's most recent task (benchbook piece start --tags mod:x)
payload    {"piece", "signature", "approach", "first_attempt", "commit"}
evidence   the attempt, linked supports
author     the attempt's recorder: the verifier, or the agent of check run / the Bash hook (hook by default, the
           token's agent under BENCHBOOK_TOKEN)
```

**A dead end known without a failed run.** `benchbook discard <piece> --approach NAME --why "..." [--commit SHA]`
records the same claim for an approach the lead (or any agent) knows failed: signature `noted: <why>`, payload
`noted_by` instead of `first_attempt`, and the note as its evidence. The brief lists it with the others.

**One claim per (piece, signature, approach).** A later failure with the same key, from anyone, links its attempt
`supports` to the existing claim instead of creating another; `n_support` in `v_claim_status` counts the attempts.

**Which attempts.** Finished attempts with a failing or timed-out check, from `check run`, the Bash hook or `check
verify`. A run with uncommitted changes (`worktree_dirty`) leaves no claim, though it still shows as "seen before".

**Where the approach comes from.** `benchbook check run <check> --approach NAME`, or `BENCHBOOK_APPROACH` in the
implementer's environment (1-100 characters without spaces). A delegated implementer names it with an `approach:
<name>` footer line in its DONE report, which the hook's automatic re-run records. Naming an approach never makes a
run new.

**When the piece is verified later** the claim stays as it is: it records that this approach failed this way, and a
verified commit does not undo that. A lead who finds the failure was the environment's invalidates the attempt, or
refutes the claim.

```bash
benchbook search --all-tags discarded,piece:media-upload      # one piece's discarded approaches
```
