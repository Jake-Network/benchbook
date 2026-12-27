# Changelog

## Unreleased

### Code pack: the lead's plan

- `benchbook plan add` writes down the pieces a lead will hand to subagents, with what each comes after and its
  requirements; `benchbook plan` then says which can start, are running, need the lead or can be merged, also in a new
  session after one that was cut off. The brief opens with it, and a verification says which pieces it lets start.
- With `piece: <name>` in a subagent's prompt, its report counts for that piece when neither the commit nor the report
  names one. The hook plugin is 0.2.14: update it to have the starts of planned pieces recorded.
- A lead's `check verify` of a planned piece counts for it without `--reported-by`, for the requirements the piece had
  when it started. `check reverify` re-runs the commit the plan judges, and refuses a piece whose last try has none.

## 0.5.0 - 2026-12-20

### Project

- Python 3.14 is supported and tested: CI runs Python 3.11 and 3.14 on Linux and 3.14 on macOS.
- The install lines name no Python version (`uvx benchbook install`, `uv tool install benchbook`); `--python 3.13`
  is left to the one case that needs it, a free-threaded Python found first, and to the MCP Registry entry. The hook
  plugin is 0.2.13 for its missing-CLI note.
- The README is shorter and leads with a re-run catching a DONE that does not hold, and has a section for agents
  that evaluate benchbook for their user: when it fits, the `DONE <sha>` contract, the commands to read results and
  why the hooks are safe to leave installed. README.ko.md follows it.

### Brief and status

- A failure signature recorded before 0.4.0 (no `, all <type>`) that three or more pieces share exactly, hash
  included, reads as environment suspected when its first failing test's type is not an assertion's: the brief's
  grouped line says so and `benchbook status` counts those pieces as `environment suspected` instead of red
  mismatches. Signatures that differ in their hash stay mismatches.
- A failed re-run runs each failing JUnit check once more at the piece's base and keeps the result
  (`metrics.base_attribution`). The brief's re-run and failure lines say `fails at its base <sha> too` when every
  failing check fails there the same way, and `benchbook status` and the viewer count such a piece as `fail at their
  base too` when a lead recorded that base (`piece base`). The run still refutes the report.
- `benchbook check reverify` re-runs the pieces whose re-run failed (by default those environment suspected;
  `--state`, `--piece`) once the environment is back, one line per piece and a summary. With
  `--invalidate-environment` a lead's run invalidates the failed runs of a piece that passes now when its failure is
  environment suspected or 3 or more other pieces that failed so pass in the same reverify, and decides from the
  passing run; without it, it prints the decide commands. A reverify cut off before deciding finishes on the next.
- `benchbook init` proposes a `[verify] prepare` line, commented out, that checks each service with published ports
  in the repository's compose file is running (profile services on a line of their own), and `benchbook doctor` warns
  when 3 or more pieces failed one environment suspected failure in the last 7 days and `prepare` checks no service.
- `benchbook status` says what each failed re-run is: `N rerun failed, N fail at their base too, N environment
  suspected (benchbook check reverify)`, leaving out counts of 0; the statusline, the viewer's cards and piece states
  use the same names, with only `rerun failed` in red. The brief's line of a failure environment suspected ends `→ benchbook check
  reverify`. The `--json` keys are unchanged (`rerun_mismatch`, `rerun_environment`, and the new `rerun_base`).

## 0.4.0 - 2026-12-19

### Hooks and plugins

- A declared check run the Bash hook cannot record (`check > out.txt; tail out.txt`, `check | tail`, a raw pass of a
  JUnit check, a run outside the repository root) now gives the agent that ran it one line, once per session, agent,
  repository and check: why, and `benchbook --agent NAME check run <check>` to record one (NAME is a Claude Code
  subagent's `agent_type`), and on Claude Code also as `set -o pipefail; ... 2>&1 | tail -20`, which is recorded too
  and keeps the check's exit status. A run whose redirections
  differ from its declaration's in more than added stdout or stderr to a file it neither reads, writes nor names
  (other or reordered input, another descriptor, an output that empties an input) is no longer recorded as the check;
  with several checks of the same words, the one whose redirections fit is the match.

### Code pack: verified completion

- A `piece: <slug>` or `DONE <sha>` line no deeper than the list's items ends a report's out-of-scope section, so an
  item written right above them (`- 없음` with no blank line after it) no longer becomes the finding "없음 piece: ...
  DONE <sha>"; indented into an item's description, such a line stays part of that item, and the automatic re-run
  no longer reads it (nor one in a fenced code block) as the reported piece, which with the real footer's made two
  names and no re-run.
- Every declared check benchbook runs gets `BENCHBOOK_RUN_ID`, a short id new for each run (`check run`, and each
  worktree of `check verify` and the automatic re-run: the commit's, its retry's, the merge-base's) and shared by
  that run's `[verify] prepare`, so a repository can name a temporary database, port or bucket after it.
- The lead's line from the automatic re-run says why an environment failure is one (`environment failure ([verify]
  prepare (...) exit 7)`), so a service probe at the end of `[verify] prepare` reads as the outage it found. The
  attempt keeps the reason in `metrics.environment_reason` (the step, its command as declared and its exit), so a
  request that runs again and reads its attempt back says the same.
- `check verify` with lead authority (the hook's automatic re-run included) supersedes a piece's earlier completions
  at other commits that are still `proposed` or `inconclusive` when it decides a newer one that is not `refuted` or
  `retracted` (decision `superseded`, oracle `none`, and a `supersedes` link), so a piece reported done again after
  fixes leaves one open completion in the brief instead of one per report. `--json` lists them under `superseded`.
  A re-run of a superseded completion is recorded and decides nothing, and the PR summary shows it `claimed only`
  (an open completion of the same commit, if there is one, is read instead); a supersede waits for a re-run that is
  deciding the same completion.
- A report's `approach: <name>` footer line, read as its `piece:` line is, names the approach of the automatic
  re-run's attempt (`config.approach`), so a failure of a delegated piece is a discarded approach with a name; like
  `piece:` and `DONE`, the line ends an out-of-scope section written right above it. A later report of the same commit
  that names another approach is re-run, not answered from the earlier run.

- A weakened test file now carries what the change did (`guard_weakened_reasons`: `2 asserts removed`, `1 test
  removed`, `skip marker added`, `1 assert line rewritten`, ...), shown beside the file in the brief's
  "Re-run, not decided" line, `check verify`'s output and the PR summary. It decides nothing: a weakened test still
  goes to a person.

### Brief and status

- With `--here` (and in the boundary hooks) the code brief marks a verified piece whose commit HEAD has only by
  cherry-pick `merged (cherry-pick)`, with `changed since (N commits)` counted from HEAD's copy, instead of `not
  merged into this branch`. A pick counts only when the patch ids match with whitespace kept, and the comparisons of
  one brief share 2 seconds.
- With `--here` a completion in "Re-run, not decided" whose re-run passed and decided nothing, at a commit merged
  into HEAD (by a merge commit, off HEAD's first-parent line, or by cherry-pick), is no longer listed: `(N merged
  without a decision)` counts them. The pass is the completion's own linked evidence (support and no refutation),
  and when git does not give HEAD's first-parent line nothing is counted. Failed and weakened ones stay listed with their mark, and so do commits on
  HEAD's own line and every "Reported done, not re-run" line.
  `benchbook status` run in a checkout counts such pieces apart: `2 re-run not decided (1 merged into HEAD)`
  (`rerun_undecided_merged` in `--json`).
- A scoped code brief's findings title also counts the project's open findings when they differ, as `benchbook
  status` does: `Open out-of-scope findings (2 of 41 in scope, 78 in project)`.
- The code brief's "Discarded approaches, do not repeat" lists a failure signature shared by 3 or more pieces as one
  line, `same failure on N pieces, environment suspected`, with the first piece names; its counts are lines. A JUnit
  failure of 10 or more other tests that all failed with one exception type (not an assertion's) counts as one failure
  by its check and that type, whatever the count (`OperationalError +63 more` and `+39 more`), and the line says how
  many signatures it holds. For this a JUnit signature of several tests names their type when they all share one
  (`+63 more, all OperationalError #hash`); a signature recorded before keeps its exact text, and the two compare as
  one failure (seen before, the discarded-approach claim). A failure is
  `environment suspected` only when every failing check of it timed out or failed with known JUnit types that are not
  an assertion's; any other is grouped without it. Such lines come
  first in the section, before newer single failures, and `benchbook status` and the viewer count a piece refuted
  by such a failure as `rerun failed (environment suspected)` (`rerun_environment`), not as a red `rerun mismatch`,
  unless a run also supports it (a retry that passed): runs that disagree stay a mismatch. Its
  `test changed since` mark is judged claim by claim (`test changed since for 1 of 3 claims` when only some changed).
- While no line it shows names an approach (a grouped line names none), the code brief titles "Discarded approaches,
  do not repeat" "Failed re-runs by signature".
- An open finding's line in the code brief ends with its age and, with `--here`, `file changed since (N commits)`
  when its file changed later, so a finding that may be fixed or stale reads apart from a current one.
- `brief --here` (and the boundary hooks) leave out of the scope an untracked file at the repository root whose
  suffix no tracked file has, such as a dropped `.docx` or `.zip`; untracked files in directories still count.

## 0.3.0 - 2026-12-12

### Upgrading from 0.2.0

- New runs are scored against the best verified improvement of their scope, not the best single run (below). To keep
  the old comparison: `benchbook settings set outcome_baseline best --as lead`. Outcomes already recorded keep their
  value, and 0.2.0 clients sharing the ledger use the old comparison until they upgrade.

### Project

- The README and README.ko.md add a second start path under "Start": `benchbook demo`, with a text example of its
  result and a silent 24-second loop (`docs/assets/research-demo.gif`); the coding pitch stays first. The experiment
  section points to the results summary, and "Measured so far" adds the SciFact field record.

### Examples and results

- `bench/results/2026-12-11-scifact-field-case` records the SciFact swarm's best observed run against its verified
  result, recomputed from the run's ledger. `tests/test_scifact_case.py` checks the figures against the public
  fixture.

### Ledger and SDK

- A `verified` by rerun refused for not beating its baseline raises `InvalidTransition` with `.check`, the rerun_check
  the decision would have stored, so the lead can keep the numbers with the `inconclusive` decision it records instead.
- A new run's outcome (`improved`, `no_change`, `worse`) is computed against the scope's best verified improvement,
  the evidence mean that `benchbook status` shows as best verified, and against the best single run only while
  nothing in the scope is verified. Before, it was the best single run, so one lucky seed made every later run
  `worse`; `outcome_baseline = "verified"` covered result claims only and did nothing in core-pack projects.
  `outcome_baseline` accepts `verified` (the default) or `best`.

### Viewer

- An experiment project's overview opens with the results panel of one partition: best observed, best verified
  improvement (evidence mean, independent mean, the decision), what it was compared with, the next run's baseline,
  why the best run is not the verified one, and a chart in which runs, verified improvements and refused claims have
  different shapes. A partitioned project that is not autoresearch no longer shows the autoresearch page with empty
  counts; autoresearch keeps its cards under the panel. An unknown `?p=` is a 404 instead of another partition, and
  runs without a partition use `(none)`. A literal `(none)` gets an escaped selector. Live refreshes preserve
  the selected scope and update its controls together with the results. Narrow screens get scrollable tables.

### Command line

- `benchbook demo` runs the verification cycle on a scripted CPU simulation, in a temporary ledger it removes at exit:
  a baseline and two candidates, a refused duplicate, reruns by other workers, a lucky single run (0.95) that does not
  reproduce and a configuration that does (0.79), then the results side by side. No model calls, API key, GPU or
  Docker. `--json` prints a single result or error object. The demo uses its own database and waits for startup
  to finish before handling an interrupt. It exits 1 if a verdict differs from the script ([docs/demo.md](docs/demo.md)). `--serve` then shows the same ledger in the
  viewer on 127.0.0.1 (no MCP endpoint) until Ctrl+C.
- `benchbook status` adds, per partition, the best observed run next to the best verified improvement (evidence mean,
  independent mean, the baseline and epsilon it beat, the decision), what the ledger records about an unverified best
  run (the applicable current decision and rationale, or its counts of seeds and authors), and the value the
  next run is compared with; `--partition` shows one (`"(none)"` for runs without the key), and an unknown one is an
  error. `--json` adds the same under `results`. It ranks verified observations of core-pack projects too, which
  `v_partition_best` and `ar status` (result claims only) do not.

## 0.2.0 - 2026-12-12

### Upgrading from 0.1.2

- The ledger schema moves to revision 0011, which the first connection of 0.2.0 (or `benchbook migrate`) applies.
  benchbook 0.1.2 refuses a database at that revision ("newer than this benchbook"), so every machine that shares a
  ledger upgrades together: `uv tool upgrade benchbook`.
- A `verified` decision by oracle `rerun` that names no baseline is compared with a different baseline (below), so
  the same runs can now pass where they were refused, or the other way round. Decisions already recorded keep their
  outcome.
- A known setting with a value benchbook cannot use is refused when it is set (`update_settings`, `settings set`,
  `init`).

### Ledger and SDK

- A `create_tasks` call without `shared` whose tasks have none of the keys the previous call shared answers with a
  `warning` (MCP `benchbook_create_tasks`; `task add` on stderr); nothing is inherited. The `created` event keeps the
  `shared_keys` of its call.
- `decide(..., baseline_ids=[...])` (MCP `baseline_ids`, CLI `decide --baseline e:…,e:…`) names the runs of the
  configuration a claim says it beats: a `verified` decision by oracle `rerun` compares the reruns with their mean
  instead of `payload.baseline` or the best other result. The ids must be valid successful runs of one other
  configuration in the original's partition; an empty list is refused on a verified rerun and ignored elsewhere. `rerun_check` keeps them (`baseline_ids`,
  `baseline_n`, and the same-seed comparison `paired` for the reader), and `benchbook get` and the viewer show what
  a verified claim was compared with. Every verified rerun keeps the runs its baseline came from in
  `rerun_check.baseline_runs`, and invalidating any of them flags the claim `evidence_invalidated` (revision 0011),
  which takes it out of `v_partition_best`; `benchbook get` and the viewer's record page say "evidence invalidated"
  next to the status.
- Without `baseline_ids` or `payload.baseline`, a rerun's baseline is the best mean (over per-seed means; runs without a
  seed left out) of a
  configuration that had `rerun_min_seeds` distinct seeds before the original, rather than the best single run of any other configuration;
  only without such a configuration is it the best single run (`baseline_n: 1`). A better single run left out is
  kept as `set_aside` and shown.
- A refused `verified` by rerun leads with the baseline it lost to (value, source, n, the run when n=1, a run set
  aside) and says that this does not show the claim wrong: keep it supported or name the comparison with
  `baseline_ids`; it told the lead to decide refuted or inconclusive. Evidence that is not one configuration's valid
  successful runs is listed by id and cause (not in the project, ids that name no record included; not successful,
  invalidated, another config or code_ref), with a note
  that holdout and baseline runs belong in `baseline_ids` or the rationale.
- `complete_task` after the lease ran out, with nobody having taken the task, completes it and marks it late
  (`Task.late`, `late` and `expired_at` on the event, `late: true` from MCP and `task done --json`) instead of
  passing silently; a heartbeat that finds its lease run out records the expiry. A lease's `expired` event is written
  once, whichever of takeover, exhaustion, heartbeat or late completion notices it. `LeaseLost` says whether the
  lease ran out with nobody taking the task (complete or re-claim it), another agent took it over (stop, record
  without `task_id`; dated when the takeover happened, not when its claim began waiting), the task is finished or
  the caller never claimed it; task events, an exhausted task's `expired` and `failed` included, are dated when
  they are written; the MCP heartbeat description and the worker agent say the same,
  where they told workers to stop work on any lost lease.

### Hooks and plugins

- A worker report that cites the worker's own records is no longer captured again as a note when the worker ran in
  Claude Code's REPL mode: the receipts of its tool calls are read from the transcript's virtual rows, whose output is
  in `toolUseResult` rather than in the empty `tool_result` content (of a Bash call, its `stdout`; the receipt is its last
  receipt-shaped line, past benchbook's warnings, which REPL mode merges into it, and the directory `cd` prints under
  `CDPATH`), and an `exp run` after one leading
  `cd DIR &&` or before one trailing `2>&1` counts as a write. In the SciFact swarm all 14 auto-captured notes
  were such reports. The author of an `exp run` write is benchbook's `--agent`, not an `--agent` of the evaluation
  command after `--`.

### Command line

- `benchbook settings` prints the project settings and `benchbook settings set KEY VALUE --as lead` changes one
  (orchestrator or human; kept in `settings_events`), so `lease_seconds` and `partition_key` no longer need the
  Python SDK. A key benchbook does not read is saved with a warning, and changing `partition_key` in a project with
  experiments says that recorded outcomes stay as they were. A known key with a value benchbook cannot use (wrong type,
  `lease_seconds` 0 or over a year) is refused by `update_settings`, `settings set` and `init`, and nothing is
  stored. A record is checked against `config_schema` as stored when it commits (under the lock settings changes
  take), so a running MCP server follows a schema set from the CLI; `config_schema: false` refuses every record, and
  `experiments(config)` reads past runs without the current schema. `benchbook init --partition-key KEY` sets it on a new
  project; on an existing one with another value it points to `settings set`.
- `benchbook exp run` renews the lease on its task while the command runs (a heartbeat once the time left is within
  `settings.lease_seconds`, checked a third of the way to expiry, at least every 0.1 s and at most every 5 minutes),
  so an evaluation longer than `settings.lease_seconds` no longer loses its task. A renewal never moves the expiry
  earlier, renews only the claim the run started under (`heartbeat(..., attempt=, extend=True)`) and waits at most 5 s
  for the task locks (`lock_wait`), so a finished run is recorded without waiting on another writer. A lease lost
  anyway, also after the last renewal, does not stop the run (a lease unreadable at the end gives `"lease_unknown":
  true`): the experiment is recorded under the task it started
  under, with a note on stderr and `"lease_lost": true` in `--json`. The task is the one held when the command
  starts: a lease claimed during the run does not take the experiment (`record_experiment(..., auto_task=False)`).

## 0.1.2 - 2026-12-09

### Project

- The README leads with the re-run of a reported `DONE <sha>` ("Don't take a coding agent's DONE on its word"), a demo GIF
  and a two-line start that installs the CLI and the hook plugin alone (`uvx --python 3.13 benchbook install`);
  experiment swarms have their own section, with the MCP plugin. The package summary and the hook plugin's
  description say the same: the re-run runs in the background, its verdict reaches the lead with a later prompt or
  tool result, and a lead's `git merge` or `git cherry-pick` of the commit waits for it. The Start section points to
  CONTRIBUTING.md and the field-report issue form. docs/results.md opens with the numbers the README quotes and their conditions.

### Ledger and SDK

- The embedded Postgres loads without platformdirs' `RuntimeDirWarning` on stderr when `XDG_RUNTIME_DIR` is unset (a
  container, ssh or cron session): every command printed it, hooks included.

### Command line

- `benchbook install` without Claude Code on PATH prints one line with every plugin command to run; it printed the
  first command alone and then all of them again. When `claude plugin marketplace add` fails (offline, not logged
  in), the error names every plugin command to run once it works.
- `benchbook install` says when uv's tool folder is not on PATH and names `uv tool update-shell`; uv's own warning
  stayed in the output install captures, so after `uvx benchbook install` the next shell had no `benchbook`.
- `benchbook init` prints one line before it creates the embedded Postgres (first run only), which took 4-16 s with no
  output.

### Hooks and plugins

- A subagent report's out-of-scope findings are recorded only when the report is about the project's repository (the
  one holding the config.toml the project came from): it has a piece, its transcript shows a successful Edit or Write
  of a file of the repository, or a finding names a file of it. A file is the repository's when, symlinks resolved,
  its working tree has the repository's git common dir, so a nested repository, a symlink out of the checkout or a
  stale worktree path does not count. The hook queues this scope with the project. Other reports leave a
  `not captured` line in hook.log. A session whose `BENCHBOOK_PROJECT` names another project than config.toml is
  not checked, so other work can run from the same folder.
- Out-of-scope finding paths are tagged as the files they name, relative to the working tree holding them: an
  absolute path in a linked worktree is tagged from that worktree instead of being dropped, and a relative path
  written from a session's subfolder is tagged from the repository root. A finding recorded before under its old
  path can be recorded once more.
- A report item that is a label followed by nothing (`CSS와 shell 요청: 없습니다.`, `src/a.py:12: none`) is no longer
  recorded as an out-of-scope finding; `benchbook finding add` drops it too.

### Code pack: verified completion

- `benchbook init` proposes `python -m pytest -q --junitxml={junit}` in a Python repository without a pyproject.toml
  that has files pytest collects, found as pytest finds them from the config it reads (`python_files` under
  `testpaths`, `norecursedirs`, a file named in `testpaths`, quoted values, an empty setting apart from none;
  non-ASCII paths included), beside `setup.py`, `setup.cfg`, `requirements.txt`, `tox.ini`
  or a pytest config, or alone; a `tests` folder pytest would not collect from does not count. The proposal is named
  after the file that triggered it; before, there was none. The guard paths cover what pytest collects:
  `**/*_test.py`, the config's `python_files` patterns (`qa/*spec.py` also in folders below `qa`, as pytest's `*`
  crosses them) and its `testpaths` (wildcards and files too), and any other file pytest collects by its path.
- `benchbook init` proposes no pytest check, and says why, when pytest stops on the config it reads (a file that does
  not parse, an option or section given twice, an unclosed quote in `addopts` or another option pytest splits, a
  TOML string where pytest needs a list) or the `--ignore` and `--ignore-glob` options of its `addopts` leave out
  every test file; it proposed one that failed on every commit. A `pytest.ini` or `setup.cfg` with a UTF-8 BOM is
  read as pytest reads it.
- `check verify` counts a change to any file pytest may read as its config or its arguments, in any folder and for
  any pytest version, as a weakened guarded file whatever the guard paths say: `pytest.toml`, `.pytest.toml`,
  `pytest.ini`, `.pytest.ini`, a file a check passes to pytest with `-c`, `--config-file` or `@`, directly or through a
  runner that hands it arguments (`tox -e py -- @sel.txt`, `make test ARGS=-cci.ini`; another program's `-c`, as in
  `nginx -t -c conf/nginx.conf`, is not pytest's), and an arguments file that such a file or the `addopts` of a config names with `@` (pytest reads them recursively; when there are too
  many to read, every changed file), by any change;
  another `.toml`, `.ini` or `.cfg` when its pytest tables or sections differ (a dependency bump in
  `pyproject.toml` is no change), or its bytes when it does not parse. A commit that moved `testpaths` off a
  failing test was verified, and so were the same change in a `pytest.ini` with a BOM, in `pkg/pytest.ini` under
  `cd pkg && pytest`, in a `-c` file and in the `pytest.ini` pytest 8 reads beside a `pytest.toml`, and a failing
  test swapped for a passing one in a `selector.txt` that `pytest @args.txt` read through `args.txt`, or in a
  `@selection#1.txt` (a `#` inside a word is no comment).
- A pytest check `init` proposes without uv or poetry names `python3` when `python` is not on PATH (Debian, Ubuntu,
  macOS): `python -m pytest` exited 127 there and the re-run refuted the commit.
- A check that is one simple command whose program is not on PATH (exit 127, with the shell's "not found" for that
  program in the output) or whose python lacks pytest (`python -m pytest` exiting 1 with Python's own "No module
  named pytest"; another module, which the repository may be the one to provide, still refutes), failing the same way at the merge-base, is an environment failure ("not counted against the
  piece") instead of a refutation. A program named by a path, one that exists and exits 127 itself (`bash
  scripts/new.sh`), a builtin in front of it (`command bash scripts/new.sh`), a compound command and a PATH that
  looks in the repository (`PATH=./bin cmd`, or a relative PATH entry) still refute.
- A `DONE` at a commit that is no new work of the report is not verified by a re-run: an empty commit, or one
  committed more than 2 minutes before the subagent's run started (the automatic re-run reads the start from the
  subagent's transcript, for a foreground report by `tool_response.agentId`; `check verify --started-at`, which
  needs `--reported-by` or `--claim`). The decision is the report's: stored on its attempt
  (`metrics.commit_not_new`, `commit_not_new_for`, `commit_new_for`, `report_started_at`), and each report of a
  commit gets its own line ("the commit is no new work of this report ...; needs review"). When the start comes only
  with the report's second hook event (a PostToolUse without `agentId`, or a SubagentStop before the transcript was
  written), that event queues the re-run again and its line replaces the first, which the merge gate stops reading,
  also when the two events' texts differ in surrounding whitespace; a run without the start no longer decides once
  the start is known. A report that comes again reuses the run but
  not its line, which is made from the claim as it is then: a retracted or refuted claim, whoever decided it, gets
  `the claim is retracted; needs review` and the merge gate holds the merge. The claim is held, and
  `decide --oracle rerun` refused, while a report of its reporter started after the commit and none before it; a
  person decides. A subagent that found nothing to change and reported its HEAD got a green re-run of code it did
  not write.

### Brief and status

- In a code project the overview of `benchbook serve` shows the piece counts of `benchbook status` (verified, re-run
  not decided, reported only, rerun mismatch) and each piece with its latest report and the verdict and failure
  signature of the latest check run at that commit (never a run in a checkout with uncommitted changes, which
  tested something else). It showed the experiment dashboard (replication counts, GPU
  minutes saved), so a DONE that a failing re-run refuted looked fine, and a check run is now pass, fail or error
  wherever the viewer showed an experiment's outcome ("improved" for a first failing run).
- Each line of the code brief's "Open out-of-scope findings" starts with where the finding came from: the reporting
  piece (`[w5-review-fix]`), `[lead]` for `benchbook finding add`, or `[no piece]`.

### Benchmarks and measurements

- SWE-bench Verified, second batch (Claude Code 2.1.337, the same 60 instances in two arms): 0 of 59 implementers with
  the first batch's prompt and 0 of 60 with one sentence of it removed reported done without running a test, against
  36 of 39 on 2.1.330; a re-run of the visible tests refuted none in either arm, the hidden tests 4 in each.
  `bench.code.run` stops an arm when the account's usage limit ends a session: read from the session's own error (the
  API error fields, as text or object, of the result event and, when the session ended in error, of the API error
  message before it; `errors[]`; the text of an error result; a final message that is a known limit message whole),
  never searched for in the implementer's report, so a report about a task's rate limit is a report. The session's
  cost record is closed however its outcome is read.
- `bench.code.run` binds a batch to its instances file: it reads the file once and its checks pass
  `swe_check --instances-sha256` of those bytes, so an id defined differently in another instances file cannot be
  evaluated from that one, a file edited after the batch opened stops it as a harness error, and a preflight result
  counts only for the file it was made from. A resume refuses another swebench version, and each instance records the
  benchbook commit it ran and was verified under, whether the checkout had uncommitted changes and a hash of them,
  taken when each phase starts: a phase that ends under another commit or change stops the batch and is run again on resume (an
  implementer session is kept in harness_changed.json alone, a verification's attempt is invalidated); the report lists
  the commits when they differ, and compare pairs an instance only when both arms ran each phase under the same
  commit and swebench and makes no comparison when either arm ran from a modified checkout.
- `bench.code.compare` finds an arm's instances file under bench/code by the sha256 its batch.json records, so a fresh
  checkout reads the difficulty labels of a published batch (the recorded path was the author's), and adds the
  pre-registration's numbers by difficulty: refuted by a declared check, by the hidden tests, changed tests, and the
  visible refutations split by whether the implementer ran a test.
- `bench.code.rerun_refuted` records a re-run only when swe_check graded it (exited 0 or 1 and wrote JUnit testcases)
  and keeps how many testcases each run graded; a resolver or environment failure stops it with nothing recorded, and a
  run that hangs past the outer timeout is recorded as hung, never counted, and the next completion is re-run. The
  report counts a re-run record only with that evidence, for the
  completion's own commit and mode with the pre-registered two runs, lists a record without it (exit codes alone, as
  earlier versions wrote) as unverified, says how many runs it counted, and reports the hidden re-runs too. The second
  batch's hidden re-runs, written with exit codes alone, were run again: each of the 4 per arm was graded (18 to 175
  testcases) and failed both times, as published.
- An evaluation of the benchmark harness is ended whole however it ends (its exit, the outer timeout, SIGTERM or
  SIGHUP to the harness): `bench.code.rerun_refuted`'s runs, the preflight's checks and `check verify` in
  `bench.code.run` run in a process group of their own, with a name the harness chooses in their environment; what is
  left of the group and every process carrying the name (the checks `check verify` starts in sessions of their own
  included) get SIGTERM, then SIGKILL, and the swebench containers named with it are removed, before the worktree is.
  The timeout killed uv alone, and swe_check and its container ran on beside the next evaluation.
- `bench.code.rerun_refuted` checks each re-run out in a directory of its own, so a visible and a hidden re-run of a
  batch can run at once. A preflight run again in an arm's directory, as the run gate advises, no longer stops on
  another instances file's results or asks for the arm's model, prompt, caps or Claude Code.
- `bench.code.run`'s test-run rule counts a test command in the session, detected from the command's text (a command
  the shell skips, `false && pytest`, counts), and the report and compare say so. It reads quoted text as one word
  (`printf '%s\n' '&&' pytest` runs no test), a command after a shell keyword (`if true; then pytest; fi`), and
  "the visible check" with swe_check's own argument parser (the last `--mode` wins; arguments swe_check refuses run
  nothing), never from text another command of the line prints. The first and second batches' numbers do not change.

## 0.1.1 - 2026-12-05

### Project

- The install lines and the fixes `benchbook doctor` prints install from PyPI (`uv tool install --python 3.13
  benchbook`) instead of from git; the hook plugin is 0.2.11 for its missing-CLI note.
- A build from a checkout reads its version from `v*` tags only, so a `bench-*` tag no longer stops it.
- The package summary and keywords, the README's opening and the plugin descriptions name Claude Code subagents and
  agent swarms; README.md carries the `mcp-name` line the MCP Registry checks. The README's scope section is "Works
  with" (orchestrator, tests and reviewers, agent memory and tracing) instead of "What it is not". Its docs list says
  what each page covers and when to read it.
- `benchbook --help` opens with the package summary, and the MCP server's instructions name both modes: experiment
  workers record through the tools, and a coding implementer ends its report with `DONE <sha>`.
- `integrations/mcp-registry/server.json` is the MCP Registry entry (`uvx --python 3.13 benchbook mcp`);
  docs/releasing.md has the step that publishes it after each upload to PyPI.

## 0.1.0 - 2026-12-05

The first release. benchbook was developed as `assay`, whose stored names are still read (see "Upgrading from
assay").
Subagents of a swarm write their experiments, check runs and completions to a Postgres ledger instead of the lead's
context, and the lead reads them back as a budgeted brief and by SQL; a reported "done" is re-run before it counts.

### Upgrading from assay

- Everything is named `benchbook`: package, command, `BENCHBOOK_*` variables, `.benchbook/`, schema `benchbook`, role
  `benchbook_reader`, MCP tools `benchbook_*`, plugin `benchbook@benchbook`, agent `benchbook-worker`,
  `program.benchbook.md`. Why: DECISIONS.md, "Name".
- There is no `assay` command: other packages on PyPI install one. Run `benchbook doctor` in each checkout after upgrading:
  it fails as `assay command` for each plugin, hook or MCP server of Claude Code that still calls it and prints the steps,
  for the plugin the install commands in the scope that turns it on, for a server the edit of its entry. An `assay mcp`
  server that can be another product's is only named. Remove the old tool with `uv tool uninstall assay`. `ASSAY_*`
  variables are read when the `BENCHBOOK_*` one is unset.
- `.assay/config.toml`, the old embedded cluster and `~/.local/state/assay` stay in use while no new one exists;
  `benchbook doctor` shows how to move each. `assay://blob/` artifacts, reports queued by an `assay` build and
  the worker type `assay-worker` keep working.
- `benchbook migrate` or the first connection renames an `assay` schema and role in place, in one transaction (`migrate
  --json`: `renamed_from`). A database holding both schemas is refused; without the privilege to rename, the message
  prints the SQL for an administrator.

### Ledger and SDK

- Embedded PostgreSQL 16 whose server outlives its starter, or any server through `BENCHBOOK_DATABASE_URL`. Alembic
  revisions 0001-0010 of plain SQL: append-only and decision-role triggers, NOTIFY (a hashed channel for project ids
  over 53 bytes), read views (`v_partition_best`, `v_lineage`, `v_inflight`, `v_knob_history` among them),
  `benchbook_reader`.
- Decision oracle `environment` (migration 0010) invalidates an experiment whose environment spoiled the measurement;
  it is refused on a claim.
- `benchbook.Ledger`: experiments, claims linked to evidence, decisions, tasks with leases, worker intents, partitions
  with per-partition epsilon and a verified-best baseline, audited settings, content-addressed blobs (`benchbook blob
  put/get`). Invalidated experiments stay out of briefs and claims resting on them are flagged.
- pack.toml `dedup_mode`: `"refuse"` (default) refuses a run whose config, code_ref and seed were recorded; `"notify"`
  stores it with `duplicate_of` and a notice (`exp record` exits 0). In both modes a run whose original was
  invalidated (an evaluator bug, or an environment that spoiled it) is stored as its repeat; refuse mode keeps one valid
  repeat at a time, and `exp run` runs it.
- `create_tasks(tasks, shared=...)` (MCP `benchbook_create_tasks` too) merges what every task shares into each task's
  spec (one level: a task's own key replaces shared's), so a lead writes the run command and recording instructions
  once instead of once per task; the lead skill uses it.
- `Ledger.experiments(config, code_ref=None, include_invalidated=False)` returns every run of a config and code_ref
  (metrics, notes, trace_ref, `duplicate_of`, `invalidated`) with no limit; `check_tried` keeps its 20 latest.
  `exp run` uses it to find an earlier run of its seed among more than 20.
- pack.toml `[verify] rule`: `"replication"` (independent re-runs compared against a baseline) or `"all_pass"` with
  `min_runs` / `min_authors` (code pack). `Ledger.check_rerun` dry-runs it; `Ledger.completion_attempts` lists a
  completion's attempts.
- Per-agent tokens: `benchbook agent add NAME --role worker` prints one (only its hash is stored); `--rotate`, `agent
  revoke`, `agent list`; clients read `BENCHBOOK_TOKEN`. On the `benchbook_writer` login every write carries its agent's
  token, decisions and settings need an orchestrator or human, a worker's intent needs `settings.worker_intents`, and
  leases are capped by `settings.max_lease_seconds`. Writes need a named agent; reads fall back to `human`.
- `heartbeat` and `update_intent` refuse a lease that ran out (`LeaseLost`); `exclusive_paths` are checked for overlap
  under the intent lock (`benchbook.core.globs`).
- `benchbook.core.runner.run_command` (`metric=None`, `tee=True`) waits for the whole process group after a timeout.
- `benchbook sql` and the MCP SQL tool read through the restricted `benchbook_sql` with bounded output.
- Search lines end with their tags; `--all-tags` keeps records with every listed tag.
- Package layout: `core`, `checks`, `code`, `hooks`, `cli` (DECISIONS.md, "Package layout"); `from benchbook import
  Ledger`; `python -m benchbook`.

### Command line

- When `decide` or `finding accept` refuses an agent for its role, the error names the agent and its role apart and says
  that `--as` is an agent name (a name used for the first time is registered as a worker): use `--as human`.
- `benchbook init --pack P` on an existing project of another pack exits 1 without writing config.toml: a project's
  pack cannot change, and init names `--project <new name>`. Without `--pack` an existing project is used as it is.
- The install lines say `uv tool install --python 3.13 ...`: uv may otherwise pick a free-threaded Python, for which
  the embedded server's `pixeltable-pgserver` has no wheel, and the install fails. The README quotes the error, and the
  wheel smoke test runs on 3.13 too.
- `benchbook` with `--json` and exit codes 0/1/2/3: `init`, `doctor`, `migrate`, `status`, `statusline`, `brief`, `get`,
  `search`, `link`, `decide`, `discard`, `sql`, `export`, `exp`, `task`, `claim`, `agent`, `check`, `piece`, `finding`,
  `pr`, `blob`, `db`, `ar`, `install`, `uninstall`, `hook`, `mcp`, `serve`, `ui`, `--version`.
- `benchbook exp run --config '<json>' [--seed N] -- <cmd>` checks the ledger, runs the command and records the result;
  a duplicate is not run (exit 2), `--retry-failed` re-runs a config that only failed, and the exit code passes through.
- `benchbook doctor` prints the build and schema revision and checks the Claude Code connection (CLI on its PATH,
  plugins current, environment equal to the shell's, hook failures, stuck or dead reports, each harness's hook input);
  each failure prints the command that fixes it. An outdated plugin of another checkout is named, not a failure; one the
  settings turn off here is neither.
- `benchbook get <id>` prints at most 400 tokens (status, `checked:` label, links, last decisions); lookups go to
  `lookups.jsonl`. `benchbook task claim <id>` claims one task.
- `benchbook install [--harness claude-code|codex|cursor|gemini] [--mcp] [--no-cli] [--dry-run]` (the CLI from PyPI for
  a release, from the git commit and subdirectory a development build was installed from, or left as it is when that is unknown, always with `--python` set to the running interpreter's path, since a version alone can resolve to a free-threaded build; `X.Y+gil` when that path is gone) and `benchbook uninstall [--purge] [--dry-run]`; uninstall removes the plugins that are installed, each in its scope, names other checkouts' with a command that leaves the main checkout's settings alone when the folder is gone, keeps `.benchbook/` when git cannot say whether it is tracked, and `--purge` removes only a
  cluster `benchbook db stop` confirmed stopped.
- `benchbook mcp` (stdio) and `benchbook serve` (HTTP at `/mcp`, a token for non-loopback binds) with worker and
  orchestrator tool sets and `benchbook://schema`; it starts before the project is initialized, and a worktree finds the
  main checkout's config. `benchbook ui` is a read-only live viewer: best-so-far curve, verified-best staircase, claims
  board, tasks, in-flight work, lineage and knob pages, `train.py` diffs, a partition selector.

### Code pack: verified completion

- `benchbook init` without `--metric` and `--pack` makes a code project: it proposes the test and lint commands it finds
  as `[checks.<name>]` with `[guard]` paths (for Python, `tests/` folders at any depth; for Node, the test folders and
  test runner configs that exist) and base, pins them, excludes `.benchbook/` from git, writes `[report] agents = ["*"]`
  and `worker_intents = true`, and ends with the next commands. `--yes` does not ask. A Makefile's targets come first, a
  `typecheck` script joins the lint check, ruff runs through `uvx` where uv's default groups have none, and a Node repository gets
  `[verify] prepare` from its tracked lockfile, whose package manager runs the checks too; where a
  Next.js type check needs `next-env.d.ts`, init prints the `prepare` that writes it.
- `benchbook check verify <piece> <commit>` re-runs the checks declared at the merge-base (or pinned with `check pin` or
  `piece start --check`) on the commit in a clean worktree, without the ledger's credentials, and records the completion
  claim and the attempt linked supports or refutes. Options: `--reported-by`, `--claim`, `--base`, `--checks`,
  `--trace-ref`, `--no-decide`. Under `BENCHBOOK_TOKEN` the token's agent is the verifier. `[verify] copy` and `prepare`
  set up the worktree (a failed preparation is an environment failure; a `copy` file that a subagent's linked worktree
  lacks comes from the main worktree); `parallel_baseline` runs the merge-base's JUnit
  checks beside the commit's.
- With lead authority verify decides `verified` (every check passed, no test weakened, `[checks]` unchanged) or
  `inconclusive` (attempts disagree); otherwise it records and prints the command that decides. Runs from the
  implementer's checkout, partial runs and runs with uncommitted changes never verify.
- A `junit = true` check that exits 0 fails unless tests ran and none failed. Tests added are not tests weakened:
  deleted or changed lines (adding an import name excepted), skip markers, conftest.py changes and fewer JUnit tests
  than at the merge-base are (`guard_weakened`). A new binary data file, a new conftest.py in a folder that had no
  files at the merge-base (unless it carries a skip marker, or a `pytest_` name or a `*` import in it could bring a
  hook), and elsewhere a new conftest.py that only imports plain functions from inert repository modules (no autouse
  fixture, hook, `pytest_plugins`, code run on import, or fixture name the repository already uses), are tests added.
- A check that fails the same way at the merge-base is an environment failure (no refutation, no discarded approach)
  when an implementer passed it, or when all it lacks is type declarations for images and CSS modules (an ignored
  `next-env.d.ts`) in files the piece did not change, imported by a relative path or a `paths` alias of `tsconfig.json`.
- Failure signatures (first failing test, TypeScript codes, or exit code and last-line hash; never the output). A failed
  attempt leaves a discarded approach, and a later run that fails the same way names it. `check run --approach NAME` or
  `BENCHBOOK_APPROACH` names the approach; a lead records its own with `benchbook discard <piece> --approach NAME --why
  "..."`.
- A run on a pin that the working tree's config.toml no longer matches says so and names `benchbook --agent lead check
  pin [PIECE]`, with the piece when the pin that ran was a piece's (in `check verify` and in the re-run's line to the lead), records `checks_pin_stale`, and leaves no discarded
  approach; `benchbook doctor` reports the mismatch as `checks pin`, and `check pin` without an agent names the lead.
- Stacked pieces: `benchbook --agent lead piece base <piece> <ref>` (or `piece start --base <ref>`) records the commit a
  piece branches from, and every run of the piece (`check verify`, the hook's re-run, `check run`, the Bash hook) computes
  its guard against it, ignoring records by the piece's implementers and by agents without lead authority; attempts
  record `guard_base_source` and `guard_base_sha`.
- `benchbook check run <name>` runs a declared check from the checkout with its own output and exit code and records it
  through the hook spool.
- Path occupancy: `benchbook piece start <piece> --paths 'glob'...` refuses paths a live piece holds (exit 2); `piece
  done` releases them, `piece list` shows who holds what, and starting again renews the lease or restores an expired
  piece's paths.
- Out-of-scope findings are recorded from an implementer's report (`[report] out_of_scope_heading` or a `범위 밖:` line),
  from the reports of the subagent types in `[report] agents`, and by `benchbook finding add "..." [--file PATH]`;
  `finding accept <claim> --issue URL --oracle human --as human` accepts one, and
  `decide <claim> refuted --oracle human --rationale "..." --as human` rejects it.
- [docs/code-brief.md](docs/code-brief.md#record-coverage) has the queries for record coverage (`observed.jsonl`), and
  docs/code.md the one for the false completion rate.

### Hooks and plugins

- Claude Code plugins `benchbook` 0.2.10 (hooks only) and `benchbook-mcp` 0.2.4 (the MCP server, the `benchbook-worker`
  subagent and the lead skill `/benchbook-mcp:benchbook-lead`). Manual install files and an AGENTS.md snippet cover
  other setups. Workers use the task's integrated evaluation command or `exp run`, and recover saved receipts first.
- `hook subagent-stop` captures the types in `BENCHBOOK_HOOK_AGENTS` (default `benchbook-worker`) and confirms cited ids
  against write receipts; compaction's SubagentStop is never captured. A `benchbook-worker` report with over 600 characters
  besides its ids, citing the run's own records, is sent back once for a rewrite (`decision: "block"`) and kept whole
  as a `sent-back` note; a report handed back through `SubagentHandback` is not shortened.
  `hook bash-result` records a declared check run (exit code and last-line hash, never the output) and returns within
  50 ms for any other command; a raw Bash JUnit pass is observed only.
- The completion gate (`hook task-completed`) keeps a task open on a live piece's branch (or with `BENCHBOOK_PIECE`)
  until HEAD passes every declared check.
- The merge gate (`hook bash-start` on `git merge` and `git cherry-pick`) holds a merge or cherry-pick once when the
  reported commit's re-run did not pass cleanly within 30 s, with the command to run; doing it again goes through. The
  ref is looked up after a `cd` earlier in the command (`cd integration && git cherry-pick part`), also where the
  command started since a `cd` can fail (`cd x || git merge a`), and under `git -C` within a command the hook runs
  for (one that starts with `git -C <dir> merge` matches neither `if` and is not held). A held
  command of several commits carries the clean verdicts it already took for the ones before.
- A report with `DONE <sha>` or a `commit: <sha>` / `커밋: <sha>` line (one parenthesised tail allowed, as in `커밋:
  1a2b3c4 (feat/x, /path/to/worktree)`) is re-run once as `rerun@<host>` (PostToolUse on Agent/Task or SubagentStop),
  a failed run retried once (runs that disagree are inconclusive); the verdict reaches only the lead, at its next hook
  that can give context.
- `session-start` gives the branch's brief and writes `.benchbook/STATE.md`, the fallback when the ledger does not
  answer; a new code-project session gets a short guide for a lead. `pre-compact` gives ids and statuses to keep.
- The hook spool has a lane for re-runs and one for the rest, one directory per token; `benchbook hook replay` replays
  both, adopts a rotated token's entries and reports unconfirmed ones as `held`.
- Codex, Cursor and Gemini CLI manifests, and OpenCode V2 and Pi extensions, record checks, capture reports, inject the
  brief and deliver notes (docs/harnesses.md).

### Brief and status

- A deterministic brief within a token budget (`Ledger.brief`, `compile_brief`), footer `benchbook get <id>`; a task's
  brief shows the unjudged findings under its tags, and its spec with `config_space` first.
- The code brief: verified pieces marked `applies at HEAD`, `changed since (N commits)` or `not merged into this
  branch`; "Re-run, not decided" with why, per piece its newest completion reported or re-run in the last 3 days;
  "Reported done, not re-run" for the last 3 days, with the reason when a re-run ended in an environment error, until
  the checks it left unjudged run again (both count older ones; `search --status a,b` finds them); discarded
  approaches; findings; occupied paths (`test changed since`, `commit not in this checkout`; pack.toml `[brief] rerun`
  and `[brief.labels]`). `brief --here` scopes it to the branch and the pieces merged into it, `--tags` (MCP
  `benchbook_brief(tags=...)`) to tags.
- `benchbook status` shows piece outcomes, open findings, hook queue health and recording failures (`--json`:
  `pieces.rerun_undecided`); `benchbook statusline` prints a cached one-line summary.

### CI

- The GitHub Action (`integrations/github-action`) re-runs each piece a `Benchbook-Piece:` trailer names on a pull
  request, with a shared ledger or a ledger of that run only (the head as `pr-<number>`), with the run's URL in
  `trace_ref`, and keeps one summary comment; fork and Dependabot pull requests get a notice and pass. `benchbook pr
  pieces [--claims]`, `pr summary` (both `--whole-as NAME`) and `pr comment` do the same by hand.
- The PR summary's notes on the states and `check verify --help` say that a weakened test or a changed `[checks]`
  sends a piece to a person; a commit that only adds tests does not.

### Experiment swarms and autoresearch

- The `ml-research` pack and `benchbook ar` (`init`, `brief`, `claim`, `run`, `replicate`, `sync`, `note`, `idea`,
  `status`, `referee`), `program.benchbook.md` and `launch_local.sh`; the deterministic referee calibrates and asks
  distinct agents for replications against a verified baseline.
- `benchbook ar import --from pi-autoresearch|uditgoenka|codex-autoresearch <path>` records those skills' logs and makes
  their keeps candidates that others re-run; `benchbook ar gate on [--from <skill>]` turns on the reproduction gate in
  one command.
- A CPU simulator with scripted agents, and the circle-packing demo with an LLM-free swarm.

### Benchmarks and measurements

- `bench`: arms A baseline, B files and C benchbook, with `--dry`, cost breakdowns and usage reconciliation; the
  autoresearch launch harness; a circle-packing worker-count sweep.
- SWE-bench Verified: 7 of 39 completions failed an independent re-run, 17.9% (95% CI 9.0% to 32.7%).
- Fan-in at 8, 16 and 30 workers (H5) did not meet its pre-registered gate.
- `bench.boundary`: a six-arm boundary benchmark (H1-H6, a model-free dry run, `--force-compact`, `--compact-pct`) and
  its pilot. `scripts/qa_boundary_hooks.sh` checks on real sessions what the hooks rely on;
  `scripts/measure_rerun_queue.py` times the spool.
- Every arm passes `ToolSearch` in `--tools`, so C's lead defers the benchbook MCP tool definitions as an interactive
  session does, and `command.json` records `ENABLE_TOOL_SEARCH`.
- Real circle-packing configuration C checks, evaluates and records in one allowed Bash call through `exp run`.
  An attempt on a key already in progress returns at once. Evaluator receipts support write-only recovery, and the
  cost report counts integrations, MCP fallback and losses.
- Results are in bench/results/ and docs/results.md.

### Project

- Python 3.11 to 3.13 on Linux and macOS; CI tests 3.11 and 3.13 on Linux and 3.13 on macOS. `.python-version` makes
  a clone's `uv sync` use 3.13, the version the install commands name. The version comes from git;
  a `v*` tag publishes to PyPI with Trusted Publishing after a wheel smoke test on both systems (docs/releasing.md).
- README links are absolute GitHub URLs, so they open from the PyPI page too.
