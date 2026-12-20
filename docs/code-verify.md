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

A check's status is `ok`, `fail`, `timeout` or `not_run` (after an interruption). The failure signature is
`check:part` per failing check, where the part names the failing JUnit test, the TypeScript errors, or the exit code
and a hash of the last error line ([Failure signatures](#failure-signatures)). `guard_files` keeps the first 100
paths; `guard_touched` counts all. `checks_declared` names every check declared at the merge-base, run or not: a run
of fewer (`--checks`) is *partial*. It is recorded and its failures count (a failing partial run refutes the claim),
but a partial pass is never evidence of `verified`: it gets no `supports` link, so it is not a re-run in
[the numbers](code.md#the-numbers) either, and `check verify` decides nothing on it. `check_definitions` is a
hash of each run check's cmd, junit and timeout, which tells two commands under one name apart.

The completion claim: statement `<piece> is complete at <sha12>`, tags `piece:<piece>` and `commit:<sha>`,
payload `{"piece", "commit", "reported_checks"}` and, with `--report-file`, `"report": {"sha256", "bytes"}`.
`reported_checks` lists the declared check names the report mentions (a mention, not a claimed result).

A claim's identity is the triple (piece, commit, reporter), not its statement. `check verify` reuses a claim only
when it carries both tags, its payload names the same piece and commit, and it records this reporter's report,
whatever its statement: its reporter is `--reported-by` (see [Who the implementer is](code.md#who-the-implementer-is))
or the verifier wrote it exactly as this call would. Otherwise it proposes a new one. When another agent's claim
already holds the usual statement, the new claim's statement names the reporter:
`<piece> is complete at <sha12>, reported by <reporter>`; when that one is taken too, it keeps that text under a
random `statement_hash`. So nobody can take a completion first: a claim with the usual statement and the right
payload does not give its author the credit, and one with a wrong commit in its payload does not block the piece.

`statement_hash` is computed by the client (`benchbook.core.dedup.statement_hash`, or a caller's own hash for
discarded approaches and findings); the database checks only that it is unique in the project, so nothing reads a
claim's identity from it.

**Never stored:** the diff, the check output, the report's text. Only the commit, the guarded paths it changed and
the failure signature (with its hash of the last error line). The output is shown to whoever runs the command and
deleted with the worktree.

A failing verification also prints the earlier attempt of the piece that failed the same way, if there is one, and
leaves a discarded-approach claim ([Discarded approaches](#discarded-approaches)).

## Checks pinned in the ledger

`check verify` reads the `[checks]` committed at the merge-base when there are any: that is the team mode, and
nothing below changes it. A person trying benchbook on a team repository should not have to commit a tool's config
first, so the declarations can instead be **pinned in the ledger** before the work starts:

```
benchbook init --pack code              # .benchbook/ goes to .git/info/exclude; the [checks] of config.toml are pinned
benchbook check pin                     # pin the working tree's [checks], [guard] and [verify] for the project again
benchbook check pin media --check 'unit=uv run pytest tests/media --junitxml={junit}'   # one piece's own checks
benchbook piece start media --paths 'media/**' --check 'unit=uv run pytest tests/media'  # the same, at the start
```

A pin is a `note` claim tagged `checks-pin` and `piece:<piece>` (`piece:*` for the project). Its payload holds the
checks, the guard paths, the `[verify]` table and the sha256 of the three. Claims are append-only, so a pin is never
edited: a new pin is a new claim, and pinning what the newest pin of that scope already holds records nothing.

When the merge-base has neither `.benchbook/config.toml` nor the pre-rename `.assay/config.toml`, `check verify` uses the newest pin of the piece, else the newest
pin of the project, leaving out pins written by any implementer of the piece at that commit: the checks are declared,
append-only, before the work, by someone other than the implementer. A config.toml at the merge-base, at either path, must declare
valid `[checks]`: with an empty or broken table `check verify` refuses, and no pin is read. The attempt's metrics name the pin (`checks_source = "pin"`,
`checks_pin`, `checks_sha256`, and `checks_pin_id` and `checks_pin_piece`, which a replay of the attempt reads back
rather than the pin in effect then), and `checks_changed` is true when:

- the pin was taken from config.toml (`init`, `check pin` without `--check`) and the working tree's config.toml no
  longer hashes to it (an implementer in a linked worktree reads the main checkout's config.toml, so editing it is
  editing the checks), or
- the piece's first attempt ran before the pin in effect now and under no pin or a pin with another hash. A lead may
  re-pin after a failure, and a person then decides that piece once.

In the first case the run used declarations config.toml no longer holds (a `[verify] copy` added after `init`, say), so
its failure may be the pin's. The attempt's metrics add `checks_pin_stale = true`, the failure leaves no discarded
approach, and the output says so instead of the usual `checks_changed` line:

```
checks from pin c:1a2b3c4d; .benchbook/config.toml changed after it; run benchbook --agent lead check pin
```

When the pin that ran is a piece's, the command names the piece (`check pin media`): verify reads a piece's own pin
before the project's, so pinning the project again would leave it in use. `benchbook doctor` shows the project pin's
mismatch as its `checks pin` line, before anything runs. A pin needs an agent name;
the lead's is `benchbook --agent lead check pin`.

A commit that adds its own config.toml still counts as a `[checks]` change; on a pinned run the metrics say so apart
from the pin (`checks_config_changed = true`). In local mode the lead and the
implementer are often the same person under two names, so a pin protects against an agent's mistake, not against
its user; the team mode (a committed config, CI as the verifier) is the stronger one.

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

`copy` takes regular files inside the working tree that the commit does not track. A re-run that starts from a linked
worktree (a subagent's `.claude/worktrees/agent-<id>`, where git checks out no ignored file) uses that worktree's own
file when it has one, else the main worktree's. After `git init --separate-git-dir`, git keeps no path to the main
worktree: it is found from a linked worktree inside it, or when `core.worktree` names it. A path outside the working
tree, a symlink (the file, or a folder of its path in the commit), a file missing from both or a tracked path fails the
preparation. The attempt records the names of the copied files and whether `prepare` ran (`metrics.prepared`), never
their content. When the preparation fails, no check runs: the attempt is an environment failure
(`run_status = "error"`, `metrics.environment = true`, and `metrics.environment_reason` naming the step and how it
exited), with no link to the completion and no discarded approach. `[verify]` comes from where the checks come from: the merge-base's config.toml, or the pin.

`parallel_baseline = true` starts the merge-base run that counts JUnit testcases ([Added tests and weakened
tests](#added-tests-and-weakened-tests)) in its own worktree at the same time as the commit's checks, instead of
after them. The verdicts are the same (`tests/test_mutations.py` runs every row both ways); a verify of a piece that
changed guarded files takes about one run of the checks instead of two when the machine has the cores for both.
Leave it off when two copies of the checks would share something: a fixed port, a database, a lock file, a
directory outside the worktree. The early run's result is used only when the commit's run counted exactly the same
checks; an interrupted verify stops it with its own.

Every run of the checks has its own `BENCHBOOK_RUN_ID` in its environment: 12 hex characters, new for each worktree
`check verify` runs the checks in (the commit's, its retry's, the merge-base's) and for each `check run`, and the same
for `prepare` and every check of one run. A check that makes something outside the worktree can name it after the
id, so that two runs at once do not share it: a test database `app_test_${BENCHBOOK_RUN_ID:-$$}`, a port, a bucket,
a directory. Re-runs of one spool run one at a time, but they can overlap runs benchbook does not start (an
implementer's own `pytest`, the lead's, CI), which have no id, hence the fallback, and the merge-base run of
`parallel_baseline`, which has its own. With the shared things named this way, `parallel_baseline` can stay on.

### Environment failures

A check can fail in the clean worktree for reasons that are not the commit's: a missing `.env`, a service that is
down. It can also fail at the merge-base by design, because making it pass is the piece's job; a commit that leaves
it failing is a false completion. The two look the same from the clean worktree, so `check verify` asks for evidence
of an environment difference: a failing check is an environment failure only when

1. one of these holds:
   - only type declarations are missing: the check failed at `tsc`, and only on "cannot find module" (TS2307) for images
     or CSS modules that the merge-base has, as when an ignored `next-env.d.ts` is not in the clean worktree. An import
     that is not relative counts only when `compilerOptions.paths` in the `tsconfig.json` that `tsc` finds leads to the
     file (not when `tsc` gets another config, a file or an option that can change the paths, nor with `extends` and no
     `baseUrl` of its own): it may name a missing package. That `tsc`
     is what failed has to show: it is a step of its own in the check's command or in a script banner of the output
     (`> tsc --noEmit`), and all of them join their steps with `&&` alone. Every other line of the output is a script
     runner's or a linter's that found no error. The piece changed neither the importing file nor the imported one, nor
     a file that decides what an import finds (`package.json`, a lockfile, a `.d.ts`, any path with `config` in it).
     Step 2 must give the same whole output, line numbers included, or
   - its program is not on this machine: the check is one simple command, it exited 127, its first word is not found
     on PATH, and the shell's own message in the output names that word (`sh: 1: python: not found`, `python:
     command not found`), such as `python` where only `python3` is installed. A program named by a path
     (`./scripts/test.sh`), one that exists and exits 127 itself (`bash scripts/new.sh`), a builtin or keyword in
     front of the program (`command bash scripts/new.sh`, `exec ...`, `time ...`: the shell's message names
     another word), a compound command (`cd sub && ./run.sh`) and a PATH that looks in the repository
     (`PATH=./bin cmd`, or a relative entry of the re-run's PATH) do not count, since what is missing can be the
     piece's to add. A python without pytest counts the same way: the check is `python -m pytest` (`python3`,
     `python3.12`), it exited 1, and Python's own `<python>: No module named pytest` is in the output. Any other
     module (`python -m mypkg.checks`) does not count: the repository may be the one to provide it. The message names the check and says to install the program or change the check's `cmd`, or
   - the implementer's own run of this commit passed it: an attempt of the piece at the commit with `via` set and a
     clean checkout, from `benchbook check run` or the Bash hook, whose author is one of the piece's reporters (or,
     for the Bash hook, whose `metrics.run_by` names one: the agent type it saw), and which ran the same definition
     of the check (`metrics.check_definitions`, a hash of cmd, junit and timeout, equal to the merge-base's). A raw
     Bash pass of a JUnit check does not count, nor does a pass recorded by another agent, of another command under the
     same name, or by a version that recorded no definition. Run `benchbook --agent NAME check run ...` (or set
     `BENCHBOOK_AGENT`) with the name the report goes under, and
2. run again at the merge-base, now, in a clean worktree with the same `[verify]` preparation, it fails the same
   way (the same signature element, or every failing JUnit test fails there too).

When every failing check is an environment failure, the attempt is `run_status = "error"` with
`metrics.environment = true`, `metrics.environment_reason` and `baseline_signature`, and no refutes link or discarded approach is written; the
command says "environment: unit fails the same way at the merge-base a1b2c3d4e5f6; not counted against the piece".
For missing declarations it adds what to fix: have `[verify] copy` or `prepare` provide the `.d.ts`. Otherwise the
failure refutes the claim. Any other failure needs the implementer's pass, whichever file it is in: a piece usually makes an
existing test pass, or an existing module build, without touching the file that fails. A piece whose whole job was to
declare those types, and that did not, is read wrongly: it stays undecided, not verified.
The merge-base run happens only when condition 1 holds, and a commit that
is its own merge-base is not compared. Declaring `[verify] copy` (above) avoids the question for known files.

A service the checks need (a database, object storage, a queue) avoids it the same way: probe it at the end of
`prepare`, so that an outage fails the preparation, which runs no check and refutes nothing, instead of failing tests
the piece may not have touched:

```toml
[verify]
prepare = "uv sync --frozen && curl -sf http://127.0.0.1:8333/ >/dev/null && pg_isready -q -h 127.0.0.1"
```

The attempt (`metrics.environment_reason`, the command as declared and its exit, never its output) and the lead's
line from the automatic re-run name the step and how it exited, also when a request runs again and reads its attempt
back:
`environment failure ([verify] prepare (uv sync --frozen && curl ...) exit 7)`, a reason longer than 160 characters
cut in the middle so the exit stays. The output is not shown there, so a probe that leaves no doubt exits with a code of
its own (`curl -sf ... || exit 75`). Each re-run probes again: none of this is cached.

`benchbook init` reads a compose file at the repository root (`compose.yaml`, `compose.yml`, `docker-compose.yml`,
`docker-compose.yaml`) and, for its services that publish ports, writes `prepare` lines into `[verify]` as comments:
`docker compose -p <project> ps --status running --services | grep -Fqx -- <service>` per service after the proposed
`prepare`, and a second line with the services under a profile too. `<project>` is the name compose gives the
checkout (`COMPOSE_PROJECT_NAME` from the shell, then `.env`; the file's `name:`, its `${VAR:-default}` filled from
the same; the folder's name), since a re-run's worktree, in another folder, would be another project; a name with a
variable that has no value is left as `<project>` to fill in. Keep the services the tests use and put the line in
place of the proposed `prepare` (two `prepare` keys are not valid TOML), or uncomment it when none was proposed: a
service the tests never use would make every re-run an environment failure. A compose file written in flow style
(`services: {...}`) is not read. `benchbook doctor` warns (`WARN service probe`) when 3 or more pieces' re-runs failed
one environment suspected failure in the last 7 days (not counting a failure their recorded base has too) and
`prepare` runs no service check (`docker compose ps`, `pg_isready`, `curl -f`, `nc -z`, ...; a word in an `echo` is
not one), with the line to add.

### A failure its base has too

A failed re-run that is not an environment failure runs each failing JUnit check once more at the base (the merge-base
of the commit and the piece's base), in a clean worktree with the same `[verify]` preparation, and keeps how it ran
there in `metrics.base_attribution`: `{"merge_base": <sha>, "source": "piece", "checks": {"unit": "fails_at_base"}}`,
where a check is `fails_at_base` (the same way, as above), `passes_at_base` or `fails_otherwise_at_base`, and
`source` is where the base came from (`piece` for a lead's `piece base`, `cli`, `config`, `default`). The
automatic re-run does it on a retry that failed the same way, `check verify` on its one run. It decides nothing: the
run still refutes the report and leaves its discarded approach, since a piece's goal tests fail at its base by design.
When every failing check fails there the same way and a lead recorded that base for the piece (`piece base`), the
brief adds `· fails at its base <sha> too` to the piece's lines (read from its newest valid refuting run) and
`benchbook status` counts the piece as `fail at their base too`: a piece stacked on a broken one, whose base is to be
fixed first. A default or `--base` merge-base gets neither, since a piece's own goal tests fail there too. The result is not reused by any other run.

### After the environment is back

When a service was down while pieces were re-run, `benchbook status` shows them as `environment suspected`, and a
probe in `[verify] prepare` keeps it from happening again. Once the service is back, one command re-runs them:

```bash
benchbook --agent lead check reverify                                   # the environment suspected pieces
benchbook --agent lead check reverify --state rerun_environment,rerun_mismatch,rerun_base
benchbook --agent lead check reverify --piece media-upload --piece auth-refresh
```

Each piece's latest reported commit is re-run as `check verify` runs it, recorded against that report and decided by
nothing; one line per piece, then `reverify: 18 pieces: 17 pass now, 1 still fails (1 with a test that passes at its
base)`. A piece that still fails says whether it fails at its base too ([above](#a-failure-its-base-has-too)). A
`[verify] prepare` that fails stops the command at that piece: the service is still down.

A piece that passes now has failed runs and a passing one, which disagree, so it stays a mismatch until someone
decides. Once every piece has run, each failed run of a piece that passes now is sorted by its evidence of the
environment:

- its signature is environment suspected (3 or more pieces' failures, as `status` counts them);
- it failed exactly as the piece's newest refutation did, and 3 or more other pieces whose refutation is of the same
  kind (the signature, with a JUnit failure of 10 or more other tests reduced to its check and first type) pass now in
  this same reverify, not in an earlier one, and not merely failed so in the ledger;
- an earlier reverify invalidated a run of that signature for the same report.

Without a flag reverify prints `benchbook decide <run> invalidated --oracle environment` for each run with evidence.
With `--invalidate-environment` a lead (orchestrator or human) has reverify run them, with the rationale `reverify:
passes now; <the evidence>`, and decide from the passing run once no refutation is left, as `check verify` then
would. A piece with a failed run without evidence (another failure, or one only it had) is left whole to a person: one
piece failing once can be its own flaky test. Invalidating and deciding hold a lock of the report, so two leads do not
decide it twice; a reverify cut off in between finishes on the next one, which the default picks again (the earlier
reverify's decisions are its evidence). A piece that cannot be re-run (its commit is gone, or the agent running
reverify reported it) gets an `error:` line, and the others go on.

`--state` takes the pieces `status` shows in those states. Without it reverify takes the environment suspected
pieces, those whose newest refutation is environment suspected though a reverify's passing run made them a mismatch,
and those an earlier reverify left undecided.

### Added tests and weakened tests

A piece usually adds tests. `check verify` splits the guarded files a commit changed (`[guard] paths`, by default
`tests/**`, `**/conftest.py` and `.benchbook/config.toml`) by what the change did:

| change | metrics | a person decides? |
| --- | --- | --- |
| a new file, or lines added to a file with none deleted or changed; a new binary file only when it is data (really binary, not a format Python loads code from: `.so`, `.pyd`, `.pyc`, `.pth`, `.zip`, `.egg`, `.whl`...) | `guard_added_files` | no |
| a new `conftest.py` in a new folder that binds no `pytest_` name, or elsewhere one that only imports (see below) | `guard_added_files` | no |
| names added to an import in a Python file: every deleted line is inside an import statement (`get_path)` → `get_path,` + `run_length)`, `from x import a` → `from x import a, b`) and the file still imports every name, module and alias it did | `guard_added_files` | no |
| any other line deleted or changed (an imported name removed, renamed or re-aliased; an import changed in a file that is not Python or does not parse), a file deleted, a binary change | `guard_weakened_files` | yes |
| an added line with a skip marker (`pytest.mark.skip`, `pytest.mark.xfail`, `pytest.skip(`, `unittest.skip`, `it.skip(`, `describe.skip(`, `test.skip(`, `xit(`, `t.Skip(`, `#[ignore]`, `@Disabled`, `@Ignore`) | `guard_weakened_files` | yes |
| any other change to a `conftest.py` (an autouse fixture or hook can weaken every test) | `guard_weakened_files` | yes |
| a change to a file pytest may read as its config, in any folder, whatever `[guard] paths` says: any change to a `pytest.toml`, `.pytest.toml`, `pytest.ini` or `.pytest.ini`, or to a file a check passes to pytest (`-c`, `--config-file`, `@args.txt` after the word that names pytest, `uv run pytest` or `python -m pytest` included, or a runner that hands pytest its arguments, such as `tox -e py -- @sel.txt` or `make test ARGS=@args.txt`, or in a `PYTEST_ADDOPTS` the check sets) or to an arguments file one of those or a config's `addopts` names with `@`, followed as pytest follows them; in another `.toml`, `.ini` or `.cfg` (`pyproject.toml`, `tox.ini`, `setup.cfg`, a config passed with `-c`), a difference in its `[pytest]` or `[tool.pytest]` tables or its `[pytest]` or `[tool:pytest]` sections, compared parsed (a comment, or a dependency in `pyproject.toml`, is no change), or in its bytes when it does not parse (for another name than those three, only when it mentions pytest) | `guard_weakened_files` | yes |
| a JUnit check ran fewer testcases than it did at the merge-base (each check against its own count) | `fewer_tests_checks`, `tests_before`, `tests_after` (sums) | yes |

`guard_weakened` is true for the last five. The all_pass rule, `check verify`'s decision and the PR summary block
on `guard_weakened` and `checks_changed`, not on `guard_touched`, which keeps its meaning (any guarded file
changed); an attempt without `guard_weakened` is read by `guard_touched`. The testcase counts come from a fresh
merge-base run of the JUnit checks in the same environment as the candidate (after the candidate's, or beside it
with `[verify] parallel_baseline`), made when a guarded file changed. The PR summary's "tests changed" column says
"added" and "weakened" apart.

`guard_weakened_reasons` says, per weakened file, what the change did, counted from the diff's lines: `N tests
removed` (a removed `def test_...`, `it(` or `test(` line beyond those added), `N asserts removed` (`assert...`,
`expect(`, `pytest.raises`), `skip marker added`, `N assert lines rewritten` (an expected value updated, or an assertion
loosened: it does not say which),
`conftest.py changed`, `pytest config changed`, `file deleted`, `binary change`, or `lines deleted or changed`. The
brief's "Re-run, not decided" line, `check verify`'s output and the PR summary show it beside the file. It is a rough
reading for the person who decides and decides nothing itself.

**A new conftest.py in a new folder** (no file at the merge-base sits in its folder or below it; folder names are
compared as macOS compares them, ignoring case and Unicode normalization, and the repository root is never new) is a
test added like a new test module, unless it can bring a hook. pytest applies a conftest's fixtures, autouse ones
included, only to the tests in its folder and below, and every one of those is new. Its top-level code runs at
collection like a new test module's, and a new test module is added too. Hooks are different: they reach every test
of the session. So it is weakened when it carries a skip marker (as a new test module is), does not parse (a
symlink), has a `*` import, or the code that runs when pytest imports it (everything but function bodies: decorators,
defaults, class bodies and the bodies of `if`, `try` and `with` included) binds or names a `pytest_` name: a def,
class, import or assignment target, or a string such as `globals()["pytest_..."]`. `pytest_plugins`, a hook defined
or imported inside an `if` or `try`, `global pytest_...` in a function, and `import pytest_asyncio`, which is no
hook, are all weakened; a string inside a fixture (`tmp_path / "pytest_cache"`) is not looked at. A test moved into the new folder is no exception:
its old file is deleted, and the deletion is weakened. Code written to bring a hook another way, or to change
something global for the tests that run after it, passes here as it passes in a new test module (DECISIONS.md, "A new
conftest.py in a new folder is a new test module"). `Conftest.py` in any case counts as `conftest.py`, since pytest
finds it on a case-insensitive file system.

**A new conftest.py that only imports**, in a folder that had files at the merge-base, is a test added when all of
these hold, and weakened otherwise:

- every top-level statement is an import (a module docstring aside): no `pytest_plugins = [...]` or other code;
- no `*` import, and no bound name starts with `pytest_` (pytest registers a hook by its name);
- the module of each `from M import ...` is a file of the repository at the commit (`from __future__` aside), found
  as Python finds it: for a relative import from the conftest's folder; otherwise from the conftest's basedir (the
  first folder up without an `__init__.py`, which pytest puts first on `sys.path`), the root, then `src/`, a
  package before a module. The first candidate that exists is the module: a symlink or a file that does not parse
  there is weakened;
- each imported name is a `def` bound once in M, decorated with nothing or a plain `pytest.fixture` (scope,
  params, ids, name; autouse only as `False`): no autouse fixture, hook implementation, other decorator, or name M
  imports from elsewhere;
- every name an imported fixture can be registered under (the name it is bound to in the conftest, its `name=`,
  its def name) is new: it appears as a word in no text file of the repository at the merge-base, outside its own
  definition. A fixture with a name in use would replace the fixture an existing test, an existing fixture (in a
  conftest above, a module a conftest imports) or an ini file's `usefixtures` requests. A fixture requested only
  inside an installed plugin is not seen;
- every repository module the conftest loads (`import M` included, the packages above it, and the submodule
  `M.n` that `from M import n` loads when it is a file), and every repository module those load, is inert:
  importing it evaluates nothing but what is listed here. Its top-level statements are imports and defs; a def's
  decorators are pytest's own (`fixture`, `hookimpl`) with literal arguments, its defaults are literals, its
  annotations plain names such as `int`, `list[str]` or `Path | None` (anything, with `from __future__ import
  annotations`), and it has no type parameters. `import M` of a module outside the repository (pytest, the
  standard library) only binds a name.

### Stacked pieces

The guard compares a commit with its merge-base with the piece's base. A piece that branches from another piece
(stacked branches, each on the one below it) must be compared with that piece's tip: against `origin/main` every test
the pieces below it changed counts as its own, and a weakening there sends every piece above it to a person. So the
lead records each piece's base in the ledger before the piece starts:

```bash
benchbook --agent lead piece base piece-2 piece-1            # piece-2 branches from piece-1's branch
benchbook --agent lead piece start piece-3 --paths 'src/x/**' --base piece-2   # the same, when starting it
```

A record is a `note` claim tagged `guard-base` and `piece:<piece>`, payload `{"ref", "sha"}`: the ref as typed and
the commit it named then, so moving the branch later does not move the base. When the newest record is the same
agent's and names the same commit, recording it again records nothing. Only an agent with the orchestrator or human
role records one (on an owner connection, `--agent lead`); output and notes show the ref as typed. Every run of the piece picks its base in one order:

1. `check verify --base REF` (`guard_base_source = "cli"`), as the GitHub Action passes the pull request's base;
2. the newest record for the piece by a lead that is not its implementer (`"piece"`), unless its commit is not in the
   repository or the commit under test is that commit or behind it (an empty guard); then the next step;
3. `[guard] base` in config.toml (`"config"`);
4. `origin/main` (`"default"`).

`check verify`, the hook's automatic re-run, `check run` and the Bash hook's attempts all use it, and each attempt
records `guard_base_source` and `guard_base_sha` (the commit the base resolved to). A re-run request processed again
after it stored an attempt (an interrupted retry) keeps the base that attempt recorded, so its guard columns and the
checks its retry runs come from one base. The re-run and the implementer's
runs must agree: one attempt of the piece at the commit that weakened a test sends the completion to a person,
whichever run it was.

Records by the piece's implementers are left out, as for [pins](#checks-pinned-in-the-ledger): the reporters of its
completion claims at the commit and, for `check run` attempts, the run's named agent; and a record by an agent without
lead authority never counts, whatever name the run is recorded under (the Bash hook's attempts have none). An
implementer that records its own last commit as the base would leave its guard empty; the guard exists so that the
implementer's word is not what decides. In local mode one process can still use two names; tokens on a writer login
stop that ([multi-machine.md](multi-machine.md)).

Record the base before the piece starts. Attempts are append-only, so a run recorded before the base keeps the guard
it was recorded with: if it counted the pieces below as weakened, a person decides that completion. When the piece
below moves (review commits, a rebase) and the piece is moved onto it, record the base again: the record is a commit,
so the changes the piece below made since count as the piece's own until then.

### A DONE at a commit the report did not make

A re-run checks the commit it is given. When that commit holds none of the reported work, a green re-run verifies
code someone else wrote: a subagent that finds the bug already fixed, or changes nothing, and ends with
`DONE <HEAD>`. `check verify` records the attempt as usual and adds `metrics.commit_not_new`, the reason, when:

- the commit is empty: one parent and the same tree (`git commit --allow-empty`); no one's work; or
- it was committed more than 2 minutes before the reporting agent's run started ("... was committed at ..., before
  the reporting agent's run started"), with `metrics.commit_not_new_for` naming that reporter. The hook's automatic
  re-run takes the start from the earliest timestamp of the subagent's own transcript; `check verify --started-at
  <ISO 8601>` gives it by hand (no offset: local time). The 2 minutes cover a clock that steps and git's whole
  seconds; a HEAD committed less than 2 minutes before the subagent started is not caught.

Without a start, a commit the base already has is verified as before: the base ref is read when the re-run runs, so
a piece merged into it by then, or committed onto the base branch, has no diff to it and is still real work.

`--started-at` needs `--reported-by` or `--claim`: a start is one reporter's, and `check verify` refuses one
without a reporter.

The decision is the report's. It is stored on the attempt that report's re-run records, with the start
(`metrics.report_started_at`) and, when the commit is newer than the start, `metrics.commit_new_for` naming the
reporter. The lead's line for that report says what was decided for it: `..., tests not weakened; the commit is no
new work of this report (...); needs review`, so a merge of it waits as for a weakened test, whatever another report
of the same commit got. A failing re-run of it still refutes.

The completion claim is the reporter's (piece, commit, reporter), and agents of one type share a reporter name, so
the all_pass rule reads the decisions stored for the claim's reporter on every attempt of the piece at the commit,
valid or not, finished or not:

- an empty commit holds every claim of it;
- a commit no report of the reporter started before, and some report started after, holds the claim: `check verify`
  decides nothing for it and names `decide --as human`, and `decide --oracle rerun` is refused;
- one report that started before the commit clears it: that agent made the commit, whoever of its type reported the
  same commit later. A reviewer of another type reports under its own claim and does not hold the implementer's.

A run that knows no start (`check verify --claim`, or a retry after an environment failure) decides nothing about
the report and leaves the stored decisions as they are. A claim already verified stays verified.

The automatic re-run of a report can know its start only from its second hook event: a PostToolUse without
`agentId` comes before the agent's SubagentStop, or a SubagentStop comes before the subagent's transcript is written
and the PostToolUse after it finds the transcript. The two events are one report when their texts differ only in
the whitespace around them. The second event queues the report's re-run again with the start,
and the line of the run without it is withdrawn, pending or delivered, so the merge gate waits for the new line and
the lead reads it. From then on a run of that report without the start decides nothing and leaves no line, checked
just before it would decide. A run without the start that decided before the start came, or while it decided,
leaves its claim verified, since verified is final: the new line adds `the claim was already verified`, and the
merge gate's message names a person's `decide <claim> retracted`.

A finished run is reused for the same report's other hook event and for another report of the same agent type whose
start says the same, but its line is not: each request rebuilds the run from the attempt it stored and makes the line
from the claim as it is then. A retracted or refuted claim is final, whoever decided it, so a passing re-run adds
`the claim is retracted; needs review` (or `refuted`) and the merge gate holds the merge once.

## The implementer's runs: `benchbook check run`

Verification above is the lead's. The implementer's own runs of the declared checks are recorded as well, without
asking it to do anything more than run a check. The lead writes the piece's completion condition as

```bash
benchbook check run <name> [--piece P] [--approach A]
```

- It runs `[checks.<name>]` as the current checkout declares it (the config.toml found from the working directory,
  as every command finds it), from the repository root, through the core runner with tee. The output on stdout is
  the command's, byte for byte (`cmd 2>&1`), and the exit code is the command's: 124 after the check's timeout,
  128+N after signal N. When the check cannot start (no such check, no project, no piece, not in a git repository)
  it exits 2, says why on stderr and records nothing.
- The piece is `--piece`, else `BENCHBOOK_PIECE`, else the current branch name. On a detached HEAD without either it
  does not run.
- What it adds is one line on stderr after the output: `benchbook: unit ok (exit 0, 1.2s), piece media at
  1a2b3c4d5e6f; queued for the ledger (...)`.
-  It never waits for the database. The result goes to the local hook spool (one directory per database target and
  writer, as for the result-capture hook) and the spool's background processor records it. A database that is down
  cannot change the exit code or lose the result: the entry waits in the spool and `benchbook hook replay` records it.
  The time it adds to a check is at most 300 ms (`tests/test_check_run.py` measures it against the bare command).

The attempt has check verify's shape ([What is recorded](#what-is-recorded)), with `code_ref` the HEAD the check
ran at, notes naming the checkout, and two more metrics, `"via": "check-run"` and `"worktree_dirty": false`:

- `via` is `check-run`, or `bash-hook` for a run the Claude Code hook saw (docs/claude-code.md). Either way it is
  the implementer's own run in its own checkout, never an independent re-run, whoever the recorded author is.
- `worktree_dirty` is true when the checkout had uncommitted or untracked paths. `code_ref` is still HEAD (the
  commit the run started from), but the run tested something else: the notes give the number of paths, and the
  completion gate does not count the run. Commit first.
- The guard columns are computed when the processor records the attempt, against the merge-base of the guard base
  and HEAD, as check verify does ([Stacked pieces](#stacked-pieces); a base recorded by the run's own agent is left out) (uncommitted changes are not in them). When they cannot be computed (no base ref
  locally, no declarations at the merge-base, the checkout is gone) they are left out and the notes say why; a
  missing `guard_touched` is not `false`.
- The author is `--agent` or `BENCHBOOK_AGENT`; without either, `hook` (harness role), or under `BENCHBOOK_TOKEN`
  the token's agent. The processor inherits the environment of the process that started it.
- The failure signature is made as for check verify ([Failure signatures](#failure-signatures)), from the whole
  log. After a failure, a second stderr line names an earlier attempt of the piece that failed the same way
  ([Seen before](#seen-before)); a failed run of a clean checkout leaves a [discarded
  approach](#discarded-approaches). `--approach` (or `BENCHBOOK_APPROACH`) names what the run tries; it is
  recorded as `config.approach`.

## Failure signatures

A failed check is signed so that the same failure gives the same short string in every run, and a different failure a
different one (`src/benchbook/checks/signature.py`, the one place a signature is made). Per failing check, from the most
specific source the run has:

| source | part | example |
| --- | --- | --- |
| JUnit XML (`junit = true`) | the first failing test id in sorted order and its exception type; with several, how many more, the type when all of them failed with one, and a hash of the whole set (two signatures are compared without the type, so one recorded before it was added is the same failure) | `tests.media.test_upload::test_reupload:AssertionError`, `tests.a::test_x:KeyError +2 more #3fa2b1c0`, `tests.db::test_a:OperationalError +40 more, all OperationalError #9e01c2d4` |
| TypeScript compiler output (`error TS2322` lines, plain or `--pretty`) | the first (code, file) pair in sorted order, the same way | `tsc TS2322 src/media/upload.ts` |
| anything else | the exit code and the sha256 (16 hex) of the normalised last error line | `exit 1:9c1d5e0a7b3f2d14` |
| a timeout | | `timeout` |

The attempt's `failure_signature` joins the failing checks' parts in run order: `unit:exit 1:9c1d...; types:tsc
TS2322 src/a.ts`. Two attempts *fail the same way on a check* when they share one such `check:part` element.

**The last error line** is searched in the last 200 non-empty lines of the output, from the end: the last line with
an error word, an exception or rule name (`ValueError`, `E501`, `TS2304`) or a test runner's failure bullet (`●`,
`✕`); else the last line with a `file:line` location; else the last line. Lines that are the same whichever test
failed are skipped: wrapper lines (`make: ***`, `npm ERR!`, yarn and pnpm's exit lines, cargo's `error: test
failed`, go's `FAIL\tpkg\t0.01s` and `exit status 1`), result counts (`1 failed, 13 passed in 2.31s`, `Found 2
errors in 2 files`, `Tests: 1 failed, 22 total`) and bare section headers (`FAILURES`, `Traceback (most recent call
last):`).

**Normalisation** replaces what changes between runs of one failure: the checkout's own path, timestamps and clock
times, temporary paths (`/tmp/...`, `/var/folders/...`, Windows `...\Temp\...`), uuids, memory addresses, hex ids
of 7 or more characters, durations, and then every free-standing number (line numbers, counts, ports, pids). Numbers
inside a word stay (`E501`, `TS2322`, `x86_64`, `test_case_3`), and the words stay, so two failures with different
messages stay apart. `tests/test_signature.py` pins both directions on realistic pytest, go, Python traceback, jest,
mypy, make/cc and npm outputs.

What it cannot tell apart: two failures whose last error line differs only in numbers (`expected 200, got 503` and
`got 404`), or whose last error line is the same generic message (cargo's ``assertion `left == right` failed`` for
two different tests). Declare `junit = true` with a JUnit reporter (pytest `--junitxml`, jest-junit,
go-junit-report, cargo nextest) where that matters. Without JUnit, pytest's parametrised ids also lose their numbers.

**Where the output is read.** `check run` and `check verify` read the end of the check's log (up to 2 MB) before
deleting it; the Bash hook reads the tool result's error text, which Claude Code may have shortened, so a TypeScript
failure with many errors can sign differently there. Runs recorded by older releases keep a rougher signature and
do not match these.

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

- *What matches:* valid, finished attempts of the same piece (`config.piece`) whose `failure_signature` shares a
  `check:part` element with this run's, from any session, agent or machine that records into the same ledger:
  `check run`, the Bash hook and `check verify` alike. Runs with uncommitted changes count, marked as such.
  Invalidated attempts do not.
- *`check run`* asks only after a failure, never after a pass, so a passing run costs nothing more. The lookup
  opens one plain connection (connect timeout 2 s, statement timeout 1.5 s) in a thread the run waits on for at most
  2 seconds, then prints nothing; any error prints nothing. It runs before the run is queued, so it never finds the
  run itself, and it does not start the embedded server.
- *`check verify`* looks up before it records and prints the same line under the table; `--json` has
  `seen_before` (attempt ids) and `seen_before_approaches`.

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
records the same claim for an approach the lead (or any agent) knows failed, such as one a worker described in a
message or a prompt ruled out: signature `noted: <why>`, payload `noted_by` instead of `first_attempt`, and a source
row for the note (`benchbook-note:sha256:...`) as its supporting evidence. The brief lists it with the others.

**One claim per (piece, signature, approach).** The key is `sha256("benchbook:discarded\0" + piece + "\0" +
signature + "\0" + approach)` (approach "" when none), stored as the claim's `statement_hash`, so it does not change
between releases and does not include the author. A later failure with the same key, from anyone, links its attempt
`supports` to the existing claim instead of creating another; `n_support` in `v_claim_status` counts the attempts
(invalidated ones drop out). `payload.first_attempt` and the `mod:` tags are those of the first.

**Which attempts.** Finished attempts (`run_status = "ok"`) with a failing or timed-out check, recorded by `check
run`, the Bash hook or `check verify`. A run with uncommitted changes (`worktree_dirty`) is no attempt of its commit
and leaves no claim (its failure still shows up as "seen before"); an interrupted run has no signature.

**Where the approach comes from.** `config.approach` of the attempt: `benchbook check run <check> --approach NAME`,
or `BENCHBOOK_APPROACH` in the implementer's environment (1-100 characters without spaces; it becomes a tag).
The pack's `dedup_ignore` holds `approach`, so naming an approach never makes a run new. The Bash hook and `check
verify` run by hand record none. The hook's automatic re-run of a DONE report records the report's `approach:
<name>` footer line, read as its `piece:` line is (no deeper than the out-of-scope items before it, outside fenced
code, exactly one name), so a delegated implementer, which never runs `check verify` itself, can name what it tried.

**When the piece is verified later** the claim stays as it is: a discarded approach records that this approach
failed this way, and a verified commit (likely another approach) does not undo that. A lead who finds the failure was
the environment's, not the approach's, invalidates the attempt (it then stops counting and the claim leaves the brief
when no valid attempt supports it), or refutes the claim.

```bash
benchbook search --all-tags discarded,piece:media-upload      # one piece's discarded approaches
```
