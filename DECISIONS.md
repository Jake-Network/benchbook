# Decisions

Each entry states a rule benchbook follows now and why. When a rule changes, its entry is rewritten in place; when the
change followed repeated findings of one kind, the entry keeps one sentence on why the first fix was not enough
(CLAUDE.md, "Review findings"). What changed when, and the reviews and pilots behind it, are in git, CHANGELOG.md and
bench/results/. Pn is a product principle, §n a section of the spec, Tnn a boundary-mode task.

## Positioning

- **The pitch is the re-run of a reported DONE; the ledger is how it works.** The README leads with "Don't take a
  coding agent's DONE on its word": a new user can try the re-run in a minute, most run one to three subagents rather
  than a swarm, and it catches what a report cannot show. A hidden-test rate is never presented as what benchbook
  catches. Limits stay where they apply (concepts.md, "Honest limits"), not in a list of negatives.
- **A second start path: the experiment demo.** The experiment swarm section offers `uvx benchbook demo`; the pitch
  stays the coding re-run until a user test with newcomers says otherwise (owner decision). The SciFact record is
  quoted as one owner's run, not a benchmark.
- **The first install is the hook plugin alone.** The re-run needs only the hooks, the CLI and the ledger; the MCP
  server serves experiment swarms and its tool definitions cost every prompt, so it is opt-in (`--mcp`). Install
  lines name no Python, since a pinned `--python` made a 3.11+ package look 3.13-only.

## Name

- **benchbook.** The notebook kept next to the bench. `assay` was taken on PyPI by packages with the same import,
  command and description. It can be read as a benchmark tool, so the README's first lines say what it does.
- **Trademark: web search only (2026-12-05).** Web searches (Nice classes 9 and 42) found no
  conflicting software name; USPTO, WIPO and KIPRIS were not searched. A database search is owed before the name is
  registered or defended.
- **Never move a user's folder on upgrade.** A server or a hook may be using it, so a pre-rename location stays in use
  while the new one has no data, and doctor prints the move.
- **Accept old names everywhere they are persisted; write only new ones.** Data from before the rename keeps working;
  the auto-capture hash domain keeps `assay:auto-captured` forever so stored hashes still match.
- **No `assay` command from the first PyPI release on.** `uv tool install` refuses an executable another tool
  already has, and three PyPI packages install `assay`. Hooks run only `benchbook`, since an `assay` on PATH can be
  someone else's; doctor guides git installs off the old name (docs/claude-code.md).
- **doctor's steps off `assay` act on this checkout only, and a server is edited, not replaced by a command.**
  A reinstall or a generated `claude mcp` command could break another checkout's or a shared install; one edit of the
  entry is right for every install. A server fails doctor only on evidence that it is ours, since another product's
  `assay mcp` looks the same.
- **Old-name notices never reach stderr on the hook path.** Hooks must stay silent; the notices go to `hook.log`.
- **Renaming existing databases is a bootstrap, not a revision.** Legacy databases are renamed in place before Alembic
  runs, so Alembic continues from the database's own revision and a renamed database equals a new one. Row data is
  never rewritten, and `LOCK_KEY` keeps its old value so old and new binaries serialise.

## Package layout

- **Subpackages by function.** `core/`, `checks/`, `code/`, `hooks/`, `cli/` beside `db/`, `packs/`, `integrations/`
  and `web/`; at the top only entry points and what every layer uses.
- **No modules at the old paths.** Before 1.0 the supported API is `from benchbook import Ledger`, the commands, the MCP
  tools and the documented `python -m` entries; shims would cost a second set of paths. Persisted names do not move.
- **The `__init__.py` of `checks/` and `hooks/` import nothing.** `hook bash-result` loads from both after every
  Bash call and must not pull in the CLI or the database layer.
- **A function that tests replace is called through its module** (`rerun.run_checks`, the spooler's functions), so
  replacing it reaches every caller. The Ledger class stays in one file: its methods share one connection and
  transaction discipline.
- **The version comes from `v*` tags only.** The `bench-*` tags pin measured runs and would break the build if read
  as versions.

## Storage and schema

### M0

- **Embedded Postgres:** `pixeltable-pgserver` with PG 16 pinned; it includes pgvector.
- **Server lifetime:** nobody stops the embedded server on exit, so one Claude Code session ending never cuts off
  another; `benchbook db stop` stops it explicitly.
- **Start-up race:** the package already serialises start-up across processes, so benchbook adds no lock of its own.
- **Connection pool** per database URL, closed at exit; otherwise every CLI call waits for pool threads.

### Schema

- **Migrations use Alembic** (the owner's choice), each revision running one plain SQL file, so the schema stays
  reviewable SQL with no ORM. Alembic is imported only for an upgrade, which keeps CLI and hook start-up fast.
  Forward-only.
- **Project ids and channels.** Ids are slugs (CHECK constraint); a notification channel name over Postgres's 63-byte
  limit is hashed.
- **An invalidated run is measured again as its repeat.** For an environment failure (sleep, usage limit, network),
  another code_ref or seed would break seed-paired comparison, so the same run is recorded again with `duplicate_of`
  naming the original. `ar run` still refuses code already run: a re-run does not fix an exploit or harness error.
- **Partitions.** `settings.partition_key` makes the leaderboard views rank per partition; without it they rank the
  whole project.
- **Reader copies are rebuilt.** The per-project copies of the `v_*` views are `SELECT *` snapshots, so a migration
  that changes a view rebuilds all of them.
- **Settings and blobs are append-only;** a settings change notifies, and each is one `settings_events` row.

### Roles and access

- **`benchbook_sql` isolation.** `sql()` connects as a separate LOGIN role to project-filtered copies, so
  `set_config('role', ...)` cannot escalate (docs/schema.md). The weaker `SET LOCAL ROLE` fallback is opt-in.
- **TRUNCATE and agent rows.** Triggers block TRUNCATE on ledger tables and keep agents from changing their role, id
  or project; agents connect as `benchbook_writer`, so the owner's privileges stay out of their reach.
- **Identity under a token (migration 0008).** The triggers hash the token on each row and never trust a name in a
  setting; the identity lasts one transaction, so pooled connections cannot leak it.
- **Trust boundary.** A session that may update `agents.token_hash` (the owner, a superuser) is trusted; others
  need a token.
- **A mismatching author is refused, not rewritten,** so a client sees its forgery attempt fail.
- **The writer's grants are explicit, table by table.** A migration that adds a table grants it to the writer, and a
  test pins this.
- **Lease cap and `worker_intents` are enforced in `guard_task`; path overlap stays in the SDK,** and so does renewal
  only while live: a database rule for renewal alone would not stop a raw writer from taking the paths.

## Ledger rules

- **Canonical JSON.** Integral floats become ints when hashing, so `1.0` and `1` are one config in dedup (JSON has one
  number type).
- **`is_new_best` and `v_best`.** `is_new_best` is `outcome == 'improved'`, so it honours `improve_epsilon`; `v_best`
  ranks raw values and can show a value that beat the best by less than epsilon.
- **Claim graph.** `inconclusive` can still be supported, refuted, superseded or retracted, and `supported` can go back
  to inconclusive. `proposed -> verified` needs `force=True`, since it skips a decision. Refuted, superseded and
  retracted are terminal.
- **Rerun rule** (default `replication`; a pack can choose `all_pass`). `verified` by oracle `rerun` needs ok re-runs of
  the original's configuration and code from `rerun_min_seeds` distinct seeds and `rerun_min_authors` authors, one
  independent, and both the mean of all evidence and the mean of the independent re-runs must beat the baseline by
  epsilon, the autoresearch referee's test. No baseline means refusal; force applies only to graph transitions. Baseline
  order: docs/concepts.md. (P4)
  - *Baseline.* A claim fixes what it beats before anyone reproduces it; a lead names baselines by id, so a weak one
    shows. The default is the best replicated configuration recorded before the original: what blocks a multi-seed claim
    should be an established result, not one lucky seed, and deciding later must not move it. A better unreplicated run
    is shown as `set_aside`, not hidden. Invalidating a baseline run flags the claim. Paired seeds are shown but do not
    decide: three or four seeds add little over two means.
  - *Refusal.* A refused `verified` writes nothing but carries its numbers, so the lead can keep them in the decision it
    records; whether it means inconclusive or refuted is the lead's call.
- **One lock for claims and experiments.** Claim transitions, experiment appends and invalidations share the project
  transaction lock, so a decision and an invalidation cannot interleave. Counts and views exclude invalidated
  experiments.
- **Identity.** `Ledger.open` has no default agent, so a process that forgot to name itself writes nothing. Read-only
  CLI commands fall back to `human`; writes need `--agent`, `BENCHBOOK_AGENT` or, for `decide`, `--as`. A name keeps its
  first role. (§7.4)
- **Leases.** Expiry is checked inside the renewing UPDATE with `clock_timestamp()` under the intent lock, since a check
  before the write, or `now()`, can be older than the lock. A holder's `complete_task` after expiry with no takeover
  still completes, marked `late`: the finished work's summary is worth more than the lease's bookkeeping. `exp run`
  renews the lease while the agent is blocked in it, never holding up the run.
- **One lease expires once.** Every path that notices a run-out lease writes `expired` through one condition (no
  `expired` since the last `claimed`): separate checks per path would let one forgotten check bring the duplicate back.
- **Task linkage.** `record_experiment` without `task_id` links the one non-intent task the agent holds a live lease on.
  A `complete_task` summary is short (1,000 characters): details belong in records.
- **Dedup mode is the pack's:** `refuse` (default) or `notify`. A notified repeat points at its original ok run. Only
  the SDK checks which projects may store repeats, since the database cannot read pack.toml. How repeats count:
  docs/concepts.md.

## Brief

- **Deterministic** given (DB state, task, budget, agent, `now`). Optional items are trimmed to fit; a request that
  cannot fit the required structure is a validation error.
- **"Already tried"** with task tags or `spec.config_space` shows only relevant items (§8.2); without them, the most
  recent. **"Since your last brief"** lists other agents' records only.
- **"Reads that changed a plan" is an upper bound:** `brief_log` does not record what a brief showed, so it counts
  citations of claims a brief could have shown.
- **A verified line says whether it still applies (T10).** With a checkout each line is marked against HEAD
  (docs/code-brief.md, "Changed since the check"), since an unmarked line reads as "no longer applies" and a
  cherry-picked piece must not read as not merged. A comparison that cannot finish in time leaves the line unmarked
  rather than guess.
- **A piece's files are its own commits' files,** since the merge-base diff alone lists other pieces' files. A commit is
  left out only on positive evidence that it is another piece's: a file listed in excess adds a mark a reader can check,
  a file left out hides a stale verification.
- **Re-run states.** "Reported, not re-run" means no evidence either way. A `supported` completion stays "reported only"
  until both rerun decisions are made.
- **An environment error is cleared per check, not per run.** It stays until every check it left unjudged has a result
  in a later `check verify` of the commit, so `--checks lint` cannot hide that `unit` never ran. A later run that
  finished every check it declares clears it, since the fix is often the definition itself.
- **Undecided completions leave the brief after 3 days** and are only counted, as are passed, undecided ones merged into
  HEAD under `--here`: otherwise they fill every session's brief, and recognising a merge is not a decision. A failed or
  weakened one stays listed. One rule decides this for the brief and `status`: fixing the brief alone let two copies
  drift apart.
- **The footer asks for the approach name:** naming it is what makes a failure a discarded approach. While no shown line
  names one, the section is titled "Failed re-runs by signature".
- **A scoped brief's findings title also counts the project's open findings** when they differ, so neither count hides
  what it leaves out. A line says when its file changed since the finding, so a fixed finding does not read as open.
- **One failure on 3 or more pieces is one brief line,** "environment suspected", first in its section: one outage
  otherwise fills "Discarded approaches", and fixing the environment comes before any piece's approach. Failures group
  by exception type, never an assertion type, which is the test's own verdict. The suspicion needs evidence, and one
  rule decides it everywhere: excluding cases one at a time, then matching on the group key alone, still let unrelated
  failures count. `status` shows it apart from `rerun failed`, since red marks caused by the user's own machine cost the
  tool their trust.
- **`--here` leaves out untracked root files of a kind nothing tracked has.** A person's `.docx` is not scope, but an
  untracked file in a directory, or a root file with a tracked suffix, counts, so new code is never dropped.
- **A checkout's brief covers the pieces merged into it:** `--here` matches pieces by completion commits in HEAD's
  history, not branch names, since workers' branches are often deleted after the merge.
- **A lead records its own dead ends and findings on purpose** (`discard`, `finding add`). Reading the lead's free text
  for them would record findings by mistake, and each costs brief space.

## Boundary mode

- **The 5-second limit covers the whole brief (T09).** Anything slower falls back to STATE.md.
- **STATE.md goes in the current checkout's git root,** since the brief is scoped by that checkout's branch. It is used
  only for the same project and ledger when the ledger could not be reached, never after a refusal (a revoked token, a
  failed login, an unknown project).
- **status groups reports by each piece's latest active commit (T13).**
- **Each harness gets context through its documented hooks (T16);** docs/harnesses.md has which. Gemini CLI injects at
  SessionStart and AfterTool because PreCompress cannot modify the summary.

## Interfaces

- **CLI.** `--json`, `--project`, `--agent` are accepted anywhere. Usage errors and failed writes exit 1, a duplicate or
  a `Conflict` 2; `exp run` passes on the command's code (124 on timeout, 128+N on signal).
- **Settings from the CLI, not MCP.** There is no settings tool: the lead has Bash, settings change rarely, and every
  MCP tool definition is read with every prompt. A record is checked against `config_schema` inside its own transaction,
  after the project lock: a schema read before it let a record checked against the old schema commit.
- **MCP.** `mcp` 2.x (`mcp>=2.3,<3`). Expected failures are raised as `ToolError` so the model sees the message. stdio
  MCP advertises its tools before opening the project, so `benchbook init` works in the same session.
- **Two Claude Code plugins.** `benchbook` carries hooks only; `benchbook-mcp` carries the MCP server, the
  `benchbook-worker` agent and the lead skill, which a hook-only install must not load.
- **Worker prompts.** Workers hand the lead a short summary with record ids, so results stay in the ledger, not the
  lead's context; the 1,000-character limit is enforced in code.
- **init** defaults to the code pack only without `--metric`, so the research quick start is unchanged. The code pack
  partitions by piece, keeping the false-completion query within `v_leaderboard`'s 50-per-partition cap.
- **init proposes what the repository already declares** (docs/code.md). A Makefile target is proposed as it is, never a
  pytest command lifted from its recipe, whose variables change what it does. A check that fails for its environment
  refutes the commit, a false "not done". pytest collection follows pytest's own code: rules written from its
  documentation missed a case each review round. init never runs pytest, since collection runs the project's code.
- **Worktrees.** With no `.benchbook/config.toml` upward, the main worktree's copy is used, and a `[verify] copy` file a
  linked worktree lacks comes from the main worktree (docs/code-verify.md).
- **uninstall and doctor read `installed_plugins.json` by scope.** Uninstall only names a project-scope install, the
  repository's committed setting. An unreadable list is not an empty one.
- **uninstall** removes the state directory, dropping unrecorded spool entries by decision. `.benchbook/` goes only when
  git tracks nothing in it, and `--purge` removes only a stopped cluster.
- **Viewer: the results panel comes first.** An experiment project's overview opens with the results summary. Chart
  points differ in shape, not only colour.
- **`demo --serve`** serves on 127.0.0.1 without MCP. SIGHUP is handled like Ctrl+C, so the embedded server stops.

## Code pack verification policy

### Declarations and the guard

- **check verify runs the merge-base's declarations,** never the commit's or the verifier's checkout's, so a piece
  cannot choose its own checks; the guard uses the same merge-base. With no config.toml there, the newest pin not made
  by the piece's implementers stands in (docs/code-verify.md).
- **Pins (T01).** The newest pin is in effect. A re-pin counts as a `[checks]` change only when it differs from the pin
  at the first attempt, so re-pinning the same declarations sends no piece to a person. A run whose pin no longer
  matches the working tree's config.toml is marked stale, so its failure is not blamed on the commit.
- **A piece's guard base is the lead's record in the ledger.** It is a commit, not a ref, so moving a branch does not
  move it; one base per project would count tests changed by the pieces below a stacked piece as weakened. An
  implementer naming its own last commit would empty its guard, and inferring the fork point from branches can hide
  weakenings.
- **Every file pytest may read as its config is compared, for every guard.** A changed one is weakened when what pytest
  can take from it differs, since an option can drop or pass tests without touching one. Emulating which file pytest
  picks missed cases each round: that depends on where a check runs, its arguments and the pytest version.
- **The guard diff uses `--no-renames`,** so a test moved out of a guarded folder shows as the deletion it is.
- **Added tests are not weakened tests (T04).** Only a weakened guarded file or a `[checks]` change sends a piece to a
  person. A changed conftest.py is weakened, since a fixture or hook can weaken every test. Lists of bad patterns were
  bypassed twice, so what passes is an allow-list.
- **A new conftest.py in a new folder is a new test module.** Its fixtures apply only below its folder, so where no file
  existed at the merge-base it cannot change an existing test. Only hooks reach every test, so a `*` import or a
  `pytest_` name is weakened (docs/code-verify.md).
- **Names added to an import are lines added.** A test file that only rewrote imports and still imports everything it
  did counts as appended. Both versions are parsed, since a textual rule would pass a rewritten assert.
- **A weakened file carries a reason, and the reason decides nothing.** An expected value changed to match a bug is the
  case the guard exists for, so the reason says what changed, never that it is harmless.
- **Fewer tests are counted per JUnit check,** since sums let tests added to one check hide tests gone from another.

### Recording and deciding

- **Recording.** The completion claim is the reporter's, one per piece and commit; the attempt is the verifier's, a
  different name. Diff text and check output are never stored.
- **A claim's identity is (piece, commit, reporter),** not the client-supplied `statement_hash`: a server-side hash
  check would refuse honest callers and not stop pre-emption.
- **Under a token the verifier records the claim,** because a token is one agent.
- **verify writes supported, then verified,** keeping the state graph instead of using `force`.
- **The verify rule is the pack's** (`replication` or `all_pass`). `min_authors` counts the implementer and must be at
  least 2, so an implementer never verifies alone.
- **Who the implementer is.** Every reporter of the piece's completions at the commit (docs/code.md); its attempts never
  count. The set only grows, so a worker cannot bar the lead or CI from deciding by naming them.
- **An attempt says what was declared.** One that does not is partial, since a missing list must not read as
  "everything": its failures block, its passes count for nothing.
- **Integrity flags and failures are sticky per commit.** Any valid attempt at the commit that failed, weakened tests or
  changed `[checks]` keeps the rerun oracle out; invalidating it is the way back.
- **A DONE at a commit the report did not make is a person's call.** A re-run of an unchanged base passes and would
  verify work nobody did, so such a report is held, not refuted, since the commit may be right (docs/code-verify.md).
  Each report keeps its own stored decision: keying it by commit or reporter name leaked it to other reports.
- **Disagreement is inconclusive in either direction; a lone failing re-run decides nothing,** because `refuted` is
  final and flakes exist.
- **A later completion of a piece supersedes its earlier undecided ones,** since nobody closes a report the implementer
  replaced. It is a replacement, not a judgement, so it never overwrites an oracle's decision.
- **A claim's judgement and its supersede never interleave:** both hold the claim's lock from the status read to the
  write. Catching the refused transition was not enough, as the judgement had chosen its branch from a stale status.
- **A retried verification finishes from the attempt it recorded,** rebuilding the run from the stored metrics, since a
  second run could disagree with what is stored.
- **A nameless re-run that could decide says how.** A nameless run only records, since CI depends on that; its line
  names the command that would decide.
- **The credential scrub in `check verify` is hygiene, not isolation:** code under test still runs as the verifier's
  user.

### Environment failures (T03)

- **A check whose program is not on the machine is the environment's** when it fails the same way at the merge-base
  (docs/code-verify.md): a false refutation is the costliest error for a tool that catches false completions. The
  shell's not-found message is required, since a list of wrappers to skip is never complete.
- **An environment failure needs a pass elsewhere, or only missing type declarations,** since a goal check fails at the
  merge-base by design. The pass must be the implementer's clean run of the same definition; else the failure refutes,
  the side a person can overturn.
- **Missing type declarations are proved, not guessed** (docs/code-verify.md). A wider rule, "type errors outside the
  piece's files", was tried three times and each version excused the piece's own unfinished work.
- **"The same way" includes subsets:** a JUnit check whose failing tests all fail at the merge-base too.
- **No merge-base result is cached:** a cache key cannot see the environment, so a failure cached while a service was
  down would excuse a real regression later.
- **"Fails at its base too" is a cause shown, not a verdict:** the run still refutes, since goal tests fail at the base
  by design. It is shown only for a base a lead recorded, since the default merge-base is where they fail.

### The automatic re-run

- **It decides as `rerun@<host>`, an orchestrator.** A project keeps a name's first role, so sharing `verifier@<host>`
  with a nameless `check verify` would let run order decide whether a re-run can decide.
- **It starts from PostToolUse on Agent/Task and from SubagentStop (T11),** since a background Agent call returns
  without the report.
- **Deduplication follows the spool's database and writer boundary,** since another writer may re-run the same piece.
- **It retries a failure once.** A flaky test would otherwise hold the merge; a failure the retry does not repeat
  decides inconclusive, not a pass. The failed run is recorded before the retry, so a crash cannot lose it.
- **`check reverify --invalidate-environment` invalidates a shared failure that is gone,** only at a lead's request, so
  a passing retry is never a pass by itself. Each failed run needs its own evidence from that reverify, not the
  ledger's history, which let a piece be verified on others' old failures; otherwise a person decides.

### JUnit evidence

- **`junit = true` means "a test ran".** Exit 0 with no report or no non-skipped testcase is a failed check.
- **A JUnit pass counts only from a report path of its own.** Three fixes that tried to tell who wrote a
  shared report each let another writer's through: a shared path cannot name its writer.

### Signatures and discarded approaches

- **One signature module** (docs/code-verify.md); its fallback is heuristic, so JUnit is recommended.
- **check run looks up only after a failure,** so a pass pays nothing.
- **Discarded approaches.** One per (piece, signature, approach); writing one never raises, so the spool never records
  an attempt twice.

### Pieces and findings

- **A piece is a task:** an intent tagged `piece:<name>`, so it needs no new table, status, queue or migration.
- **Paths are expanded once, at start,** and overlap is tested under a lock, so one of concurrent starts wins.
- **Findings use existing claim kinds and statuses:** an `out-of-scope` `observation`.
- **The finding dedup key is file + normalised sentence,** without the author, so different subagents' reports merge
  and the hash is stable across releases.
- **Findings are parsed in the background processor,** so the hook gains no work or imports.
- **A report's findings are recorded only when the report is about this repository,** since a session can delegate
  unrelated work.
- **"The repository's file" is decided by git common dir, and the scope is queued with the project.** Matching path
  strings kept admitting cases: a spelling cannot tell which repository a file is in.
- **A report's findings take the piece its commit names,** as the re-run does.

### The lead's plan

- **A card is a task tagged `plan-card`,** with no attempts so that `next_task` never hands it out, and without the
  `piece` tags, which mean a piece someone started. It needs no table, status or migration (docs/code-plan.md). The tag
  is reserved and only the plan cancels a card: a plain word is a tag others use for tasks of their own, and a card
  cancelled as a task left the ones after it waiting for good.
- **A card's state is worked out, never set.** It comes from the subagents' starts and ends, the re-runs and HEAD, by
  the rules `status` and the brief use, so the three cannot disagree. A state the lead keeps by hand is one more thing
  a cut session leaves wrong.
- **A piece is found by its name, and a changed card is replaced:** a task's title and spec do not change, and what
  happened to the piece stays with the name. New work under a finished name is therefore refused: it would count as
  done. What was begun before the goal or requirements changed does not count for the new ones either.
- **First which commit speaks for a piece, then its verdict** (`_choose`, then `status`'s rules at that commit): the one
  its last subagent gave as done, or one the lead verified itself since, because hooks do not see a refused call or a
  stopped subagent. Taking the newest report and adding exceptions by time came first, and each review found another
  order of events in which an earlier try's result stood for a later one: a late verdict, a retraction, an old session's
  subagent. With the commit chosen before any verdict is read, the order results come in does not matter.
- **What work was begun for, and what the lead chose, are recorded when they happen.** A subagent's start and the start
  of the lead's `check verify` are events of the card, so their place among its changes says which requirements they
  were for. Choosing the commit first was not enough while both were still inferred afterwards: from a run's end, which
  comes after a change made while it ran, and from a link of the lead's run, which any worker can make to any report.
- **Events are ordered by the ledger, and by the machine's own count within one.** A spool entry is recorded after what
  happened while it waited, so each has a number from a counter that all sessions and commands of the machine share. What
  a command writes itself is in the ledger at once and stays where it is; only hooks' entries move between those. A time
  for each session came first and could not tell a start from a change made in another session; one time for the machine,
  kept from going back, stayed wrong for good once the clock had been far ahead. The time now only says how long an entry
  waited. Two machines' clocks do not compare: sorting everything by them put a cut session's subagent after the
  one that replaced it. Between them only an entry that waited over two minutes is moved.
- **What the plan tells the lead to run must move the piece.** The plan reads reports, so a lead's `check verify` of
  a planned piece links its run to one without being told whose, and `check reverify` takes the commit the plan judges.
  Another role's run stays beside the reports: CI's or a subagent's is not the lead's word.
- **What a hook puts aside belongs to its project and writer.** A session can go on in another project or with another
  token, and the spool is of the ledger and writer, so an open call and a report put aside carry both and no other hook
  takes them.
- **A report that cannot say its piece waits for the call that can.** SubagentStop may come before the transcript is
  written; re-running it under its branch's name first and correcting that later gave one report two pieces.
- **A start is recorded before the subagent runs** (PreToolUse), since a foreground subagent's PostToolUse comes only at
  its end and a session cut off before that left no trace of it.
- **`after` waits for a verification or a merge,** not for a report: work built on an unchecked piece is what the re-run
  exists to prevent.
- **Shipped for its cost, not for fewer mistakes.** Against progress files the leads made as few mistakes with the plan
  as without it and spent less in both pilots (docs/results.md, "Coding work"), so the README claims no gain.

### The implementer's own runs

- **check run records through the spool, never inline:** ledger imports do not fit its time budget, and a database
  outage must not touch the exit code.
- **Implementer runs are marked** and are never independent: their passes do not verify, their failures block. Runs on
  a dirty worktree did not test the commit and are ignored.

## Hooks

- **Uncited output is captured:** subagent output that cites no existing `e:/c:/t:` id, keyed by a hash of the whole
  report so a retry is idempotent and two reports with the same opening both stay.
- **Write receipts are read where the transcript keeps them** (`content`, else `toolUseResult`, which REPL mode
  uses). A Bash line is a benchbook write only when it is that one command, with at most a leading `cd DIR &&` and a
  trailing `2>&1`, since output after it could fake the receipt. The receipt is the last receipt-shaped line:
  stripping one kind of extra line at a time left the next kind hiding it.
- **A worker's report length is held by the hook, not only asked for.** The SubagentStop hook sends a long
  `benchbook-worker` report back once for one sentence and every id: every report stays in the lead's context, and
  asking in the worker definition did not keep reports short. A report citing no record of its own run may be the only
  copy of the results and is not held. The report is spooled, and a sent-back one kept as a note, before the hook
  decides; keeping it only on some decisions lost reports one new way after another.
- **Compaction's SubagentStop is never a report:** its `agent_type` is empty and its summary repeats known findings.
- **The spool is keyed by writer.** Hooks spool writes and a detached processor retries them, so an outage loses
  nothing. The author is decided from the token at processing time, so each token has its own directory and a misplaced
  entry waits instead of being recorded under the wrong name. A rotated token's spool is attributed by its
  `writer.info`; a queue that cannot be attributed is `held`. The token is never written.
- **Adoption is idempotent.** An entry keeps its receipt through rotations, so a retry after the database committed
  reuses the row.
- **Hook matching is word equality** (after quotes, leading assignments and one `cd DIR &&`) **and redirection
  containment**: the run may add only redirections that leave the exit code the check's (docs/claude-code.md);
  pipelines and lists are observed, not recorded. Comparing a projection of the redirections let one new case after
  another through, so the matcher compares the redirections themselves.
- **An unrecorded check run is explained to the agent that ran it**, once per session, agent, repository and check,
  when `check run` would have recorded it: while only hook.log said so, agents kept running checks that way. A
  pipeline is not recorded because the hook gets only the last command's exit code.
- **The completion gate holds a task only on a live piece's branch** (a live `piece start` or `BENCHBOOK_PIECE`), and
  fails open on anything missing or any error. Gating every non-base branch held every to-do of the lead's own session.
  It is on TaskCompleted; SubagentStop blocks only to shorten a long report.

### Other harnesses

- **The harness is named in the hook command (`--harness`), not guessed:** Codex and Claude Code inputs look alike.
- **No exit code, no record.** A run whose outcome the input does not give is `unrecordable`, never a pass; `check run`
  stays the canonical path.
- **No completion gate outside Claude Code:** Codex and Cursor document no task-completed event, and their SubagentStop
  "block" only continues the agent.
- **Foreign transcripts are not read;** Codex and Cursor reports are captured as notes. Doctor compares input shape, not
  version numbers.

## Swarm fan-in

- **Notes go to the lead only.** A subagent's hooks carry the lead's `session_id` plus an `agent_id`, so every
  delivery point skips input with an `agent_id`. Any lead tool result can deliver; a note moves before it is read.
- **A merge waits for its verdict (the merge gate).** Leads merge before the verdict even when told to wait, so a hook
  holds `git merge` and `git cherry-pick` where they happen, asking nothing new of the lead. The ref is looked up
  after a `cd` and where the command started: following only the `cd` let a failed one through.
- **The spool's lanes.** Re-runs have their own lane and lock, so a worker's attempt is recorded at once; each processor
  starts the other lane's when entries wait there, so neither strands the other.
- **`[verify] parallel_baseline` is opt-in.** Overlapping the merge-base run saves about half a verify, but checks
  that use a fixed port, database or directory would then fail in a way that reads as the commit's.
- **Each run of the checks gets its own `BENCHBOOK_RUN_ID`, not a lock.** Collisions also come from runs benchbook does
  not start, so a lock would only slow benchbook's queue (docs/code-verify.md).

## CI and the GitHub Action

- **CI re-runs rather than reading other workflows' results.** The action runs `check verify` itself, so a CI attempt
  has the same shape and rule as a lead's.
- **With a shared ledger, CI never reports a completion.** It links to an existing claim or records only the attempt.
- **The summary's "verified" is the rule, not the decision.** It applies the rule check to the recorded runs and shows
  the claim's status beside it.
- **CI identity.** The job holding the credential runs the pull request's code, so CI passes `--no-decide` unless
  asked and holding a lead token.
- **Only the configured author's marked comment counts,** so a pull request cannot forge the result.
- **The action installs benchbook from its own tree,** so the commands match the action.
- **Without `database-url` the action keeps a ledger of its own run.** An independent re-run that marks weakened tests
  is worth having without a shared Postgres (docs/code-ci.md). Its checks come only from the merge-base's committed
  config, so the pull request cannot choose its own checks.
- **The workflows pin every action by commit SHA, with its version in a comment** (`tests/test_release.py`). A major
  tag can be moved to other code, and the release job holds the publishing permission.

## Experiments and autoresearch

- **exp run.** In refuse mode a valid same-key, same-seed run blocks a new one before it starts; notify mode runs it
  and reports `duplicate_of`. The wrapped command's output is unchanged apart from one `benchbook: ` line.
- **Partition-aware outcome.** Each partition's epsilon is read inside the writer's lock, since calibration sets it
  from another process.
- **Outcomes against the verified best (the default).** A new run is compared with its scope's best verified
  improvement, else the best single run while nothing is verified. Why: the best single run is often a lucky seed, and
  against it every honest run after it is `worse`, so outcomes and the brief's "improved" say nothing.
- **Intents and replication tasks.** An exclusive intent refuses a live one with the same key, so two agents do not try
  the same change. An agent takes replications only in its own partition and never two of one candidate (docs/sdk.md).
- **ml-research pack.** `val_bpb` on ok runs is checked in code, since a JSON Schema cannot see run_status.
- **Verified needs both means (T5, stricter than §10.2).** The mean of all runs and the mean of the replications alone
  must beat the verified best by epsilon: the first run was selected for being good, so it must not count twice.
- **Calibration doubles as the baseline's replication.** The first code of a partition is re-run and verified by its
  calibration, so the partition gets its first verified best (docs/autoresearch.md).
- **No auto-verify without a baseline.** A candidate whose partition has no verified result is left unjudged.
- **Distinct replicators.** Replications that share an author, or include the original's, are `inconclusive`.
- **`replicate_max_queue` counts candidates,** and a better arrival displaces the weakest, so replication goes to the
  most promising ones.
- **Candidates** are the first ok run of their config, whatever the seed.
- **Result claims** are proposed by the referee, `supported` by the oracle metric and `verified` by an oracle rerun.
- **ar run refuses failed code too,** since a crash usually repeats. A record that cannot be written is queued for the
  next `ar` command, so every started run is recorded.
- **Parent code** is compared by normalised hash, so a comment-only commit still counts as committed.
- **Hardware class.** Vendor words are dropped and form factors (pcie, sxm4, laptop) kept, since those change speed.
- **Imports are first runs only.** An imported improvement becomes a candidate and gets replicated, since no log can
  stand in for an independent re-run.
- **The evaluator is bound through the partition, not `code_ref`.** `code_ref` stays the `train.py` hash so live
  re-runs can match imported originals; the `prepare.py` hash names the partition.
- **A measured run without recorded code is `invalid`:** kept as a record that the approach was tried, never a candidate
  or a baseline.
- **`ar gate on` adds no mechanism.** It restores missing or weaker gate settings and leaves stricter ones alone.
- **program.benchbook.md** keeps the spec's §9 loop block verbatim, with an English rendering.
- **Results summary: observed and verified side by side (core/results.py).** Each scope shows its best observed run
  and its best verified improvement (docs/concepts.md, "Observed and verified results"), so a core-pack project, which
  has no result claims, still gets a verified number. It is computed in Python rather than a new view, so it needs no
  migration and shares a ledger with 0.2.0 clients.
- **`benchbook demo` runs the real ledger on scripted values,** so it shows the product's own code and the same
  numbers on every machine (docs/demo.md).
- **Simulator.** Runs sleep instead of training and print their true value, so the e2e can check every run was recorded.

## Bench

- **Circle-packing evaluator.** Violations up to 1e-9 pass, but every radius is reduced by the largest violation before
  summing, so the tolerance never adds score.
- **Deadlines use `time.monotonic()`,** since the WSL wall clock steps by tens of seconds.
- **Dry and real runs.** `--dry` and `--sim` reports are labelled pipeline checks, not evidence. Real mode prints the
  `claude -p` commands unless `--execute` is passed (CLAUDE.md, "Paid runs").
- **Arm A of the autoresearch bench:** a "false best" is a keep whose 3-run re-run mean is worse than reported by more
  than B's calibrated epsilon.
- **Token accounting.** Only transcripts reconcile all four token classes, so sessions are kept; "tokens total" is the
  lead's own `result.usage`.
- **Every arm keeps ToolSearch,** since without it Claude Code loads MCP tools upfront and a C lead's prompt would
  depend on when the server connected.
- **Arms exclude account connectors** (`ENABLE_CLAUDEAI_MCP_SERVERS=false`): C needs the plugin's MCP server, so it
  cannot use `--strict-mcp-config`.
- **Cost verdicts are computed.** A cost hypothesis is supported when its mechanism explains at least 50% of the gap it
  targets and contradicted below 20%, so the verdict does not follow the reader.
- **SWE-bench task set.** The visible check is the hidden eval without the test patch. A batch is pinned by the sha256
  of the bytes it parsed, and each phase records the commit at its start and end, so compare pairs only like runs.
  Re-hashing at each use, or recording only at the end, was not enough: a hash names bytes only when taken from the
  bytes used, and a phase spanning two commits was stored under the second.
- **A re-run of a refuted completion counts when its record shows it was graded, for its commit, mode and count.**
  One rule, `rerun_refuted.valid`, decides for both the cache and the report. Fixing the cache key and checking at
  write time was not enough, because the report had its own looser reader.
- **"Ran a test" is read from the implementer's commands by a shell tokenizer** (pre-registered), and the visible mode
  by swe_check's own `argparse` setup. Patching misread cases was not enough: each was a reimplementation of the shell
  or swe_check disagreeing with the real one. The metric is "a test command detected", not a confirmed run.
- **An arm stops when the account's limit, not the task, ended a session; that is read from the session's error.**
  The implementer's report is never searched: matching phrases was not enough, since a report about rate limiting
  stopped the arm.
- **A harness error is not a false completion.** `swe_check` exits 3, the attempt is invalidated, and the batch stops
  until the harness is fixed.
- **Phase 1 verdict for the code pack (spec §8): go ahead.** The false completion rate, 17.9% (7 of 39), is above the
  10% threshold by the pre-registered point estimate (bench/results/2026-11-23-swe-verified/).
- **Boundary trials (T15)** count a compaction only when the SDK stream contains its boundary event.

### Pilot tools

- **`--force-compact` compacts at a fixed point:** `/compact` at the same point of every phase in every arm, since
  `--compact-pct` would compact arms with different contexts at different points. A `/compact` that emits no
  `compact_boundary` stops the run.
- **The `discarded` probe asks for the identifier only,** since "and why?" drew sentences that fail the exact match.

## Known limits and not done

- **Not prevented:** a fake JUnit report written by the code under test; a raw writer taking a piece name or paths up to
  the lease cap; self-declared names in local mode; background processes a command leaves after a normal exit.
- **Autoresearch (Should):** the LLM research-director mode, the `--trust candidate` ablation, `ar init --shim`,
  hands-on MLX/macOS fork checks.
- **Several re-runs at once** wait for a swarm run that shows the queue as the bottleneck.
- **A Stop hook that holds a lead's turn while a verdict waits,** added only if a lead is seen ending its turn with one
  waiting.
- **A squash-merged piece** reads as unmerged once its paths change; telling it apart needs the PR's merge commit in
  the ledger.
- **The GitHub Action on a real runner** has not been confirmed.
