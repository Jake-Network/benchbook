# Decisions

Each entry states a rule benchbook follows now and why. When a rule changes, its entry is rewritten in place; when the
change followed repeated findings of one kind, the entry keeps one sentence on why the first fix was not enough
(CLAUDE.md, "Review findings"). What changed when, and the reviews and pilots behind it, are in git, CHANGELOG.md and
bench/results/. Pn is a product principle, §n a section of the spec, Tnn a boundary-mode task.

## Positioning

- **The pitch is the re-run of a reported DONE; the ledger is how it works.** The README opens with "Your coding
  subagent says DONE. benchbook checks." and a false DONE caught by a re-run; the package summary and the hook
  plugin lead with "Don't take a coding agent's DONE on its word". The re-run is what a new user can try in a minute,
  and most users run one to three subagents, not a swarm; "a Postgres ledger for agent swarms" names the
  implementation, not a value. "On its word" survives releases: whether Claude Code implementers test before
  reporting done changed between releases (36 of 39 ran no test on 2.1.330, 0 of 59 on 2.1.337), while the re-run is
  independent and catches what a report cannot show (a DONE at a commit with no new work). The README shows before it
  explains, leaves reference detail to docs/, and has a section "If you are an agent reading this". Experiment swarms
  and their numbers have their own section. Visible-check refutations are reported apart from completions caught only
  by hidden tests; a hidden-test rate is never presented as what benchbook catches. The scope section is "Works with",
  not a list of negatives, which reads as shortcomings; limits stay where they apply (concepts.md, "Honest limits").
  The swarm search terms stay in the package keywords and GitHub topics.
- **A second start path: the experiment demo.** The experiment swarm section offers `uvx benchbook demo` (runs from
  PyPI with an empty uv cache; docs/demo.md). The pitch and the first install stay the coding re-run (owner decision,
  2026-12-12) until people new to benchbook have been shown both and their choices recorded (the growth work order's
  user test); a pitch change also changes what PyPI shows. The SciFact field record is quoted as one owner's run, not
  a benchmark, with its limits linked.
- **The first install is the hook plugin alone.** `uvx benchbook install` (CLI and `benchbook@benchbook` hooks) and
  `benchbook init`; `benchbook-mcp` is named only in the experiment swarm's start. The re-run of a reported
  `DONE <sha>` needs only the hooks, the CLI and the ledger; the MCP server, worker agent and lead skill serve
  experiment swarms, and their tool definitions are in every prompt. No `--light` install: without `--mcp` the install
  already is light, and a plugin with a subset of the hooks would double-fire beside the full one. Postgres stays: the
  verdict is an experiment and a claim, and the merge gate reads them. The install lines name no Python, since
  `--python 3.13` made a 3.11+ package look 3.13-only (free-threaded 3.14t: README troubleshooting);
  `benchbook install` reinstalls the CLI under the interpreter it runs on, by path.

## Name

- **benchbook.** The notebook kept next to the bench. `assay` was dropped because four PyPI packages install a
  top-level import `assay`, three install an `assay` command, and they describe themselves with the same words.
  Weak point: it can be read as a benchmark tool, so the README's first lines say what it does.
- **Trademark: web search only (2026-12-05).** Web searches (English and Korean, Nice classes 9 and 42) found no
  software or registration named `benchbook`, only judges' reference books and near names in other fields. USPTO,
  WIPO Global Brand Database and KIPRIS were not searched (they need a browser session). The owner chose to release
  0.1.0 on this result; a database search is still owed before the name is registered or defended.
- **Never move a user's folder on upgrade.** A server or a hook may be using it. A pre-rename location (config folder,
  embedded cluster, state directory) stays in use while the new one has no data, and doctor prints the move.
- **Accept old names everywhere they are persisted; write only new ones.** Blob URIs, transcript markers, the viewer
  cookie, bench keys. The auto-capture hash domain keeps `assay:auto-captured` forever so stored hashes still match.
- **No `assay` command from the first PyPI release on.** `uv tool install` stops with "Executable already exists"
  when another tool has one, so benchbook could not be installed beside the three packages that do. For git installs
  from before the rename, doctor names what still calls `assay` and prints the steps (docs/claude-code.md, "Installs
  from before the rename"). The `assay_*` MCP tool names went with the command, and the hook script runs only
  `benchbook`: an `assay` on PATH can be someone else's.
- **doctor's steps off `assay` act on this checkout only, and a server is edited, not replaced by a command.** The old
  plugin is replaced in the scope whose settings turn it on here: `benchbook install` installs for the user and would
  take a shared project install from everyone, and the install entry can be another checkout's. Generated
  `claude mcp add`/`remove` commands were dropped because each fix left another broken combination; one edit of the
  entry is right for every install. A server fails doctor only on evidence that it is ours (`--toolset`, an `ASSAY_*`
  variable, the old build's script on PATH), since another product's `assay mcp` looks the same.
- **Old-name notices never reach stderr on the hook path.** They wait in memory and go to `hook.log`, and only for a
  worker's event.
- **Renaming existing databases is a bootstrap, not a revision.** Legacy databases (0007 at most) are renamed in place
  before Alembic runs, so Alembic continues from the database's own revision. Function bodies are re-created from the
  newest SQL definition up to that revision (tests assert `pg_dump` equality with a new database). Roles are
  cluster-wide: only the old role, rename it; both, grant the new one and revoke the old; only the new one, re-grant;
  administrator statements run first and a refusal rolls back and prints the SQL; anything else naming the old schema
  blocks the commit. Row data is never rewritten. `LOCK_KEY` keeps its pre-rename value so old and new binaries
  serialise.

## Package layout

- **Subpackages by function.** `core/`, `checks/`, `code/`, `hooks/`, `cli/` beside `db/`, `packs/`, `integrations/`
  and `web/`; at the top only entry points and what every layer uses (`entry`, `errors`, `config`, `mcp_server`).
  The runner is core: `benchbook ar run` uses it too, and docs/sdk.md offers it.
- **No modules at the old paths.** Before 1.0 the supported API is `from benchbook import Ledger`, the commands, the MCP
  tools and the documented `python -m` entries (`cli/__main__.py`, `hooks/__main__.py`, so old hook command lines
  still run). Persisted names (pack.toml `brief_compiler`, pre-rename names) do not move. An older process that
  outlives an upgrade fails its next lazy import and needs a restart; shims would cost a second set of paths.
- **The `__init__.py` of `checks/` and `hooks/` import nothing.** `hook bash-result` loads modules from both and has 50
  ms, imports included; the import tests name the heavy modules exactly (`benchbook.core.ledger`,
  `benchbook.checks.verify`).
- **A function that tests replace is called through its module** (`rerun.run_checks`, the spooler's functions), so
  replacing it reaches every caller. The Ledger class stays in one file: its methods share one connection and
  transaction discipline.
- **The version comes from `v*` tags only** (hatch-vcs with `git describe --match 'v[0-9]*'`). The `bench-*` tags pin
  measured runs (named in bench/results) and would break the build if read as versions.

## Storage and schema

### M0

- **Embedded Postgres:** `pixeltable-pgserver` 0.7.2, PG 16 pinned (`postgres_version=16`; the wheel also ships PG 18).
  pgvector is included; pgcrypto is not needed (`gen_random_uuid()` is core). (P7)
- **Server lifetime:** `cleanup_mode=None`: the first process starts the server and nobody stops it on exit, so one
  Claude Code session ending never cuts off another (`cleanup_mode='stop'` would). `benchbook db stop` stops it
  explicitly and fails when the server is not confirmed stopped.
- **Start-up race:** the package serialises start-up with an inter-process file lock (`fasteners`), so benchbook adds no
  `fcntl.flock` of its own. All embedded-server code stays in `db/conn.py`.
- **Connection pool** per database URL, closed at exit; otherwise every CLI call waits 5 s for pool threads.

### Schema

- **Migrations use Alembic** (the owner's choice). Each revision runs one plain SQL file, so the schema stays
  reviewable SQL with no ORM. Alembic and SQLAlchemy are imported only for an upgrade; the version check is plain SQL,
  which keeps CLI and hook start-up fast. Forward-only. (P7, P10)
- `task_events` has a `project_id` column so per-project views and export need no join.
- **Project ids and channels.** Ids are slugs (`[a-z0-9][a-z0-9_-]*`, CHECK constraint). The notification channel is
  `benchbook_` + the id up to 53 bytes and a hashed form above that (Postgres limits a channel name to 63 bytes).
- **An invalidated run is measured again as its repeat.** The decision's oracle says why: an evaluator bug (fixed by a
  new `code_ref`) or `environment` (sleep, usage limit, network error; migration 0010, refused on a claim). For an
  environment, another code_ref or seed would break seed-paired comparison, so the same config, code_ref and seed is
  recorded again with `duplicate_of` naming the original, in every mode; refuse mode takes it only after that human
  decision and keeps one valid ok run per key and seed. A project setting overriding `dedup_mode` was not chosen: it
  would also take repeats nobody invalidated. `ar run` keeps refusing code already run in its partition, since its
  referee invalidates for exploits or harness errors, which a re-run does not fix. Two partial unique indexes
  (non-NULL and NULL seed), narrowed by migration 0009 to rows without `duplicate_of`, hold one original per key.
- **Partitions.** `settings.partition_key` adds a `partition` column to the leaderboard views; without it the expression
  is NULL and every view ranks the whole project.
- **Reader copies are rebuilt.** The per-project copies of the `v_*` views in `benchbook_q` are `SELECT *` snapshots, so
  a migration that changes a view drops and rebuilds all of them.
- **Settings and blobs are append-only;** a settings change notifies. `update_settings` is a JSON merge patch (RFC
  7386), orchestrator or human only, one `settings_events` row each.

### Roles and access

- **`benchbook_sql` isolation.** `sql()` connects as the LOGIN role `benchbook_reader` to the project-filtered copies
  in `benchbook_q`, so `set_config('role', ...)` cannot escalate (docs/schema.md). Migration 0006 revokes EXECUTE on
  `set_config` from PUBLIC database-wide, which suits a database dedicated to benchbook; where it cannot, a NOTICE is
  raised and the keyword checks remain. The weaker `SET LOCAL ROLE` fallback needs `BENCHBOOK_SQL_ALLOW_SET_ROLE=1`.
- **TRUNCATE and agent rows.** Statement-level TRUNCATE triggers on every ledger table; agents rows cannot change role,
  id or project, nor be deleted. The owner's privileges (DISABLE TRIGGER) stay open; agents are kept from them by a
  `benchbook_writer` login.
- **Identity under a token (migration 0008).** The session setting carries the token itself and the triggers hash it
  again on each row. A name in a setting is never trusted, and the identity lasts one transaction, so pooled connections
  cannot leak it.
- **Trust boundary.** A session that may update `agents.token_hash` (the owner, a superuser) is trusted; every other
  needs a token. The owner URL is local mode, a `benchbook_writer` login is enforced, and an owner connection can still
  write as anyone.
- **A mismatching author is refused, not rewritten,** so a client sees its forgery attempt fail; a missing author is
  filled from the token.
- **The writer's grants are explicit, table by table.** A migration that adds a table grants it to the writer, and a
  test pins this.
- **Lease cap and `worker_intents` are enforced in `guard_task`; path overlap stays in the SDK,** and so does renewal
  only while live: a database rule for renewal alone would not stop a raw writer from taking the paths.

## Ledger rules

- **Canonical JSON.** Integral floats become ints when hashing, so `1.0` and `1` are one config in dedup (JSON has one
  number type). Experiments keep the original values that passed the project schema.
- **`is_new_best` and `v_best`.** `is_new_best` is `outcome == 'improved'`, so it honours `improve_epsilon`; `v_best`
  ranks raw values and can show a value that beat the best by less than epsilon.
- **Claim graph** (§6.1 left gaps): `inconclusive` -> supported/refuted/superseded/retracted; `supported` ->
  inconclusive/superseded/retracted as well. `proposed -> verified` needs `force=True` (two decisions otherwise).
  Terminal: refuted, superseded, retracted.
- **Rerun rule** (default `replication`; a pack can choose `all_pass`). `verified` by oracle `rerun` needs valid ok
  runs of the original's configuration and code from `rerun_min_seeds` (3) distinct seeds and `rerun_min_authors` (2)
  authors, one independent; the mean of all evidence and the mean of the independent re-runs must both beat the
  baseline by epsilon, the autoresearch referee's test. Baseline order (`baseline_ids`, `payload.baseline`, best
  replicated earlier configuration, best single run) and `payload.measurement` claims: docs/concepts.md; no baseline
  means refusal. Epsilon is max(partition epsilon, `payload.epsilon`), re-read inside the decision transaction. Force
  applies only to graph transitions. (P4)
  - *Why the lead names the baseline when it decides.* A claim says what it beats, and its author fixed
    `payload.baseline` before anyone reproduced it. `baseline_ids` takes ids, not a number, so a weak baseline is
    visible. `paired` (same seeds) is stored but does not decide: with three or four seeds it adds little over the two
    means, and a second test would need its own threshold.
  - *Why the default baseline is a replicated configuration.* What blocks a claim that needs `rerun_min_seeds` seeds
    should be an established result too, not one lucky seed (`v_tried.summary_outcome` does take one-seed
    configurations). Candidates are averaged in Python with the evidence mean's `_mean`, so equal scores give equal
    means (SQL `avg` overflowed, its numeric fix rounded). Only runs recorded before the original count, so the verdict
    does not depend on when the lead decides; a better unreplicated run is shown as `set_aside` so it is not hidden.
  - *Why a refusal carries its numbers.* A refused `verified` writes nothing, so `InvalidTransition.check` holds the
    rerun_check, which the lead can keep in the decision it records instead (`oracle_detail.rerun_check`), as
    `benchbook demo` does. Whether a refusal means inconclusive or refuted is the lead's call, so none is written.
- **One lock for claims and experiments.** Claim transitions, experiment appends and invalidations share the project
  transaction lock. The latest decision's evidence (else its support links) controls `evidence_invalidated`; a claim
  verified by rerun is flagged too when any run in `rerun_check.baseline_runs` is invalidated (revision 0011), since a
  baseline computed with a spoiled run is not the comparison the verdict passed. Support counts and research activity
  views exclude invalidated experiments.
- **Identity.** `Ledger.open` has no default agent, so a process that forgot to name itself writes nothing. Read-only
  CLI commands fall back to `human` (`brief` too: its `brief_log` row is not a claim); writes need `--agent`,
  `BENCHBOOK_AGENT` or, for `decide`, `--as`. Unknown names register as workers; a name keeps its first role. (§7.4)
- **Leases.** `settings.lease_seconds` is the live default (900). The renewing UPDATE checks
  `lease_expires_at > clock_timestamp()` itself, so `heartbeat` raises `LeaseLost` once the lease ran out. Renewal
  and occupation share the intent advisory lock, and lease arithmetic under it uses `clock_timestamp()`, since `now()`
  can be older than the lock. A cleared `lease_expires_at` marks release (`complete_task`, `cancel_task`). A
  `LeaseLost` renewal without `--paths` restores the paths only if the intent ran out.
- **A run-out lease nobody took still completes.** `complete_task` by the holder after expiry, with no takeover, is
  accepted and marked `late`: the finished work's summary is worth more than the lease's bookkeeping (refusing it made
  workers drop finished tasks). After a takeover it raises `LeaseLost`, whose message names the case (run out / taken
  over / finished) so workers do not abandon tasks nobody holds. Intents keep their own rules (no late marking).
- **One lease expires once.** Takeover, exhaustion, heartbeat and late `complete_task` all write `expired` through one
  condition, no `expired` since the last `claimed` (`Ledger._mark_expired`; the `next_task` CTE inlines the same SQL).
  Each path checking on its own would let one forgotten check bring the duplicate back.
- **Task linkage.** `record_experiment` without `task_id` links the one non-intent task the agent holds a live lease on
  (several: the CLI warns). `exp run` settles the task before the command starts (`auto_task=False`) and renews the
  lease during it, since the agent is blocked in that tool call (docs/sdk.md). The renewal's `extend` and `attempt`
  conditions sit in the renewing UPDATE: checked before it, the setting could drop and the worker re-claim in between.
  The keeper reads the lease by the database clock, not the local one, and every wait it makes is bounded so it never
  holds up the run. A `complete_task` summary is at most 1,000 characters: details belong in records.
- **Dedup mode is the pack's:** `refuse` (default) or `notify`. A notified repeat stores `duplicate_of`, which a trigger
  accepts only for the original ok run of the same project, dedup_key and seed; which projects may store repeats is
  enforced by the SDK only, since the database cannot read pack.toml. How repeats count: docs/concepts.md.

## Brief

- **Deterministic** given (DB state, task, budget, agent, `now`); the property test uses `compile_brief(..., now=,
  log=False)`. Optional items are trimmed bottom-up and long header fields shortened to fit 105% of the budget; a
  request that cannot fit the required structure is a validation error.
- **"Already tried"** with task tags or `spec.config_space` shows only items with relevance > 0 (§8.2); without them,
  most recent first, labelled "total". **"Since your last brief"** lists other agents' records only.
- **The code brief has no `--pack`;** the project's pack chooses the compiler. Tags are a union; `file:` matches by
  prefix; pieces are found through their `piece start` task. Other packs refuse `--tags`.
- **"Reads that changed a plan" is an upper bound:** `brief_log` does not record what a brief showed, so it counts
  citations of claims a brief could have shown.
- **A verified line says whether it still applies (T10).** With a checkout each line is marked against HEAD
  (docs/code-brief.md, "Changed since the check"): an unmarked line reads as "no longer applies", and a cherry-picked
  piece must not read as not merged. Cherry-pick pairs are confirmed with `patch-id --verbatim`, since whitespace can
  change what code does. One brief's patch comparisons share 2 s of their own git time; nothing to compare, or a git
  call past 2 s, leaves the line unmarked rather than guess. A discarded approach stays unmarked: its signature still
  says what failed.
- **A piece's files are its own commits' files.** `check verify` records in `payload.files` the files the piece's own
  commits changed since the merge-base (docs/code-brief.md), since the merge-base diff alone lists another piece's
  files. A commit is left out only on positive evidence that it is another piece's: a file listed in excess adds a mark
  a reader can check, a file left out hides a stale verification. Leaving out every commit another piece reaches, and
  every merge commit, hid stale verifications in review, so exclusion now needs that evidence.
- **Re-run states.** "Reported, not re-run" means no evidence either way. "Re-run, not decided" is a `proposed` or
  `inconclusive` completion with any re-run linked; `status` counts a refuted one as a rerun mismatch. A `supported`
  completion stays "reported only" until both rerun decisions are made.
- **An environment error is cleared per check, not per run.** It stays until every check it left unjudged has a result
  in a later `check verify` of the commit under the same `check_definitions`, so `--checks lint` cannot hide that `unit`
  never ran; a later run that finished every check it declares clears it whatever the definitions, since the fix is
  often the definition itself.
- **Undecided completions leave the brief after 3 days** (`RECENT_DAYS`) and are only counted: merged, undecided
  completions otherwise fill every session's brief, and recognising a merge is not a decision. With `--here` a passed,
  undecided completion merged into HEAD is only counted, `(N merged without a decision)` (docs/code-brief.md); a failed
  or weakened one stays listed, since that is what a lead must see. One rule, `MergedPasses`, decides this for the brief
  and `benchbook status`, reading the completion's own linked evidence: the first fix narrowed the brief alone, and the
  two copies of the rule drifted apart. Recording the integration at the merge gate was not chosen: it would add a
  record kind that also counts failed commands. The cost: after 3 days a completion that still needs a person is only a
  number and a search command.
- **The footer asks for the approach name:** naming it is what makes a failure a discarded approach. A delegated
  implementer names it in its DONE report's `approach: <name>` footer line. While no shown line names one the section is
  titled "Failed re-runs by signature", since failures titled as approaches tell the lead nothing.
- **A scoped brief's findings title also counts the project's open findings** when they differ (`(2 of 41 in scope, 78
  in project)`), so neither count hides what it leaves out. With a checkout each line adds `file changed since (N
  commits)` so a fixed finding does not read as open; commits within 5 minutes of the finding do not count (the piece's
  own commit, a clock step). git walks back to a day before the finding and compares dates after: `--since` alone stops
  at a commit dated before its parent. Closing a finding as fixed or won't-fix is left to the owner's decision (report
  §1.6).
- **One failure on 3 or more pieces is one brief line,** "same failure on N pieces, environment suspected", first in its
  section: one outage otherwise fills "Discarded approaches", and fixing the environment comes before any piece's
  approach. Only the brief groups; each claim stays recorded and refuted. A large JUnit failure is grouped by check and
  exception type (`GROUP_MIN_MORE`), never an assertion type, which is the test's own verdict (docs/code-brief.md). The
  suspicion needs evidence (`environment_suspected`, one rule for the brief and `status`): excluding cases one at a time
  was not enough while an unknown type counted as the environment's. A JUnit part without `, all <type>` (recorded
  before 0.4.0, or of several types) counts by its first type only when 3 or more pieces share the whole signature,
  every hash included: the same failing set on pieces that changed different things (work order 6, W1). Matching on
  the group key let signatures whose grouped part differed count too; `suspected_signatures` is now the one rule for
  the brief, `status`, `check reverify` and `doctor`. `status` counts such a refutation as `environment suspected`
  (yellow, naming `benchbook check reverify`) apart from `rerun failed` (red), since three of four red marks being the
  user's own machine costs the tool their trust; a piece a run also supports stays a mismatch. The `--json` keys stay
  those of 0.4.0.
- **`--here` leaves out untracked root files of a kind nothing tracked has.** A person's `.docx` or `.zip` is not scope,
  while an untracked file in a directory, or a root file with a tracked suffix, still counts: a suffix rule alone would
  drop new code in a directory, a root rule alone a new root `tool.py`.
- **A checkout's brief covers the pieces merged into it:** `--here` adds every piece with a completion at a commit among
  HEAD's newest 5,000, by commit rather than branch name, since workers' branches are often deleted after the merge.
- **A lead records its own dead ends and findings on purpose** (`discard`, `finding add`), and a code project's session
  start says how even with an empty ledger. Reading the lead's free text for them would record findings by mistake, and
  each costs brief space.

## Boundary mode

- **The 5-second limit covers the whole brief (T09).** It runs in a daemon thread joined for 5 s, so a slow embedded
  start, query or git call falls back to STATE.md; the process then ends with `os._exit` rather than wait for the
  thread.
- **STATE.md goes in the current checkout's git root,** since the brief is scoped by that checkout's branch, and is
  written even when the brief is empty (docs/claude-code.md, "STATE.md"). It is used only for the same project and
  ledger and only when the ledger could not be reached, never after a refusal (a revoked token, a failed login, an
  unknown project).
- **status groups reports by each piece's latest active commit (T13)** and checks the queue and the last 24 hours of
  hook failures as doctor does; an overdue report triggers the replay warning.
- **Each harness gets context through its documented hooks (T16);** docs/harnesses.md has which. Gemini CLI injects at
  SessionStart and AfterTool because PreCompress cannot modify the summary.

## Interfaces

- **CLI.** `--json`, `--project`, `--agent` are accepted anywhere. Usage errors exit 1; 2 is a duplicate or a
  `Conflict`. `exp run` exits with the command's code, 124 on timeout, 128+N on signal, 2 for a duplicate, 1 for a
  failed write. `python -m benchbook` and `python -m benchbook.cli` dispatch through one module, so there is one global
  state.
- **Settings from the CLI, not MCP.** `benchbook settings set KEY VALUE` is the shell path to `update_settings`; no MCP
  tool, since the lead has Bash, settings change rarely, and every tool definition is read with every prompt. The CLI
  warns about a key outside `KNOWN_SETTINGS` and checks a known key's value (`settings_problems`), since a bad one is
  otherwise read by nothing or breaks every later record. `init --partition-key` sets the key only on a new project. A
  record is checked against `config_schema` inside its own transaction, after the project lock `update_settings` takes:
  reading the schema fresh before the transaction still let a record checked against the old schema commit after the new
  one. JSON Schema `false` refuses everything; only a missing key checks nothing. Reads of what was recorded do not
  apply the current schema.
- **MCP.** `mcp` 2.x, pinned `mcp>=2.3,<3`. Expected failures are raised as `ToolError` so the model sees the message.
  stdio MCP advertises its tools before opening the project, so `benchbook init` works in the same session. `benchbook
  serve` mounts the HTTP MCP at `/mcp` with the Host-header check on.
- **Two Claude Code plugins.** `benchbook` carries hooks only; `benchbook-mcp` carries the MCP server, the
  `benchbook-worker` agent and the lead skill, which a hook-only install must not load. Worker tools are
  `mcp__plugin_benchbook-mcp_benchbook__*` (Claude Code keeps the hyphen). bench/real.py loads both plugin directories.
- **Worker prompts.** The worker rules (§12.2) render the spec's six rules. Workers hand the lead "a short summary with
  the record ids": the lead's context stays small because results live in the ledger. The hard bound is the
  1,000-character task summary, enforced in code.
- **init** defaults to the code pack only without `--metric`, so the research quick start is unchanged. An existing
  config.toml is kept (only its `project` line rewritten), and check proposals are appended only when it declares none.
  The code pack partitions by piece, keeping the false-completion query within `v_leaderboard`'s 50-per-partition cap.
- **init proposes what the repository already declares.** (docs/code.md) A Makefile target is proposed as it is and the
  Makefile guarded, never a pytest command lifted from its recipe, whose prerequisites and variables change what it
  does. Runner configs are guarded whole, since they are code. `[verify]` comes from what a clean worktree has; a
  generated `next-env.d.ts` gets only a printed command (running `next typegen` with `CI=1` is the owner's choice). A
  pytest check without a runner names `python3` when only that is on PATH, since exit 127 would refute the commit for
  its environment, the false "not done". pytest collection follows pytest's own code (`checks/pytestcfg.py`), tested
  against `--collect-only`: a rule written from the documentation missed one more case each review round. init never
  runs pytest, since collection runs the project's code. A compose file's services with ports get `prepare` probes as
  comments only, since a service the tests never use would fail every re-run; `-p` names the checkout's compose
  project as compose resolves it (shell, `.env`, `name:` with variables filled, folder), which a re-run's worktree
  in another folder would not share. `doctor` warns when 3 or more pieces' re-runs failed one environment suspected
  failure in 7 days and `prepare` runs no service check.
- **Worktrees.** With no `.benchbook/config.toml` upward, the main worktree's copy is used (`git rev-parse
  --git-common-dir`); a `[verify] copy` file a linked worktree lacks comes from the main worktree (docs/code-verify.md).
  Git, not the folder holding the git directory, decides which worktree is the main one.
- **uninstall and doctor read `installed_plugins.json` by scope.** Uninstall removes user and local installs of this
  checkout and only names a project-scope install, the repository's committed setting. doctor reports what the settings
  make run here. An unreadable list is not an empty one: uninstall then tries every plugin, and doctor fails.
- **uninstall** removes the state directory, dropping unrecorded spool entries by decision. `.benchbook/` goes only when
  `git ls-files` succeeds with nothing tracked. `--purge` removes only a stopped cluster (`PG_VERSION`, `pg_ctl
  status`).

- **Viewer: the results panel comes first.** An experiment project's overview opens with one scope's results summary, in
  the order a reader needs it, per partition when partitioned; autoresearch keeps its cards below. An unknown `?p=` is a
  404, not another partition. The chart is server-drawn SVG, not uPlot, so each kind of point has its own shape besides
  colour; htmx refreshes use `hx-sync="this:replace"` so an older response cannot land last.
- **`demo --serve`** serves the demo's ledger on 127.0.0.1 without MCP until Ctrl+C, on a free port if needed. SIGHUP is
  handled like Ctrl+C so the demo cleans up its embedded server. Temporary database files are kept if shutdown cannot be
  confirmed.

## Code pack verification policy

### Declarations and the guard

- **check verify runs the merge-base's declarations,** never the commit's or the verifier's checkout's, so a piece
  cannot choose its own checks; guard and `checks_changed` use the same merge-base. With no config.toml there, verify
  uses the newest ledger pin not by the piece's implementers, and refuses without one; a pin does not stand in for an
  empty or broken `[checks]` (docs/code-verify.md). Default `[guard] paths`:
  `tests/**`, `**/conftest.py`, `.benchbook/config.toml`.
- **Pins (T01).** `checks_pin*` and `checks_sha256` are written only on pinned runs. The newest pin is in effect; a
  re-pin counts as a `[checks]` change only when the pin at the first attempt is missing or has another sha256, so
  re-pinning the same declarations sends no piece to a person. A pin from config.toml that no longer matches the
  working tree marks the run `checks_pin_stale` (`doctor` checks it too), so its failure is not blamed on the commit.
- **A piece's guard base is the lead's record in the ledger.** `benchbook piece base` records a commit (not a ref, so
  moving a branch does not move it); one `[guard] base` per project would count every test the pieces below a stacked
  piece changed as weakened. One function picks the base for every run (docs/code-verify.md), since one weakened
  attempt of any run sends the completion to a person. Only a lead's record counts. Not chosen: a `base:` line in the
  implementer's report (naming its own last commit empties its guard) and inferring the fork point from branches (a
  branch on the piece's own commit hides earlier weakenings).
- **Every file pytest may read as its config is compared, for every guard.** A changed file any pytest could read as
  its config, in any folder, is a weakened guarded file when what pytest can take from it differs, whatever the checks
  run (docs/code-verify.md, "Added tests and weakened tests"): every option can drop or pass tests without touching
  one. Extending a guard list and then emulating which file pytest picks each missed cases, because that depends on
  where a check runs, what it passes and the pytest version, none of which a declaration shows. Past a bounded number
  of `@` reads every changed file counts, since unknown must not read as no change. Not chosen: guarding the files by
  name, since a dependency bump in `pyproject.toml` would go to a person.
- **The guard diff uses `--no-renames`,** so a test moved out of a guarded folder shows as the deletion it is.
- **Added tests are not weakened tests (T04).** The guard splits changed guarded files into added and weakened
  (docs/code-verify.md); only a weakening or a `[checks]` change sends a piece to a person, and `guard_weakened` is
  written on every attempt. A changed conftest.py is a weakening (an autouse fixture or hook can weaken every test),
  except a new one that only imports plain functions from the repository. Lists of bad patterns were bypassed in two
  review rounds, so the rule is an allow-list of what Python evaluates at import; anything unrecognised is weakened.
- **A new conftest.py in a new folder is a new test module.** pytest applies its fixtures only below its folder, so in a
  folder with no file at the merge-base it cannot change an existing test; the import-only rule passed almost nothing
  in a real repository. Only hooks reach every test, so a `*` import or a `pytest_` name bound or named by
  import-time code is weakened (docs/code-verify.md). Not chosen: widening `_inert` to classes and assignments (a
  class body runs arbitrary code; the list never ends) and dropping the fixture-name check (in an existing folder a
  new conftest can replace a fixture). Code written to dodge the scan passes, as it would in a new test module.
- **Names added to an import are lines added.** A Python test file whose deleted lines all sit in imports and that still
  imports every (module, level, name, alias) it did counts as appended, so one name added to a multi-line import does
  not send a verified piece to a person. Both versions are parsed, since a textual rule would pass `assert f(1)`
  rewritten as `assert f(1,` + `2)`; a file that does not parse is weakened (tests/test_mutations.py, `IMPORT_ROWS`).
- **A weakened file carries a reason, and the reason decides nothing** (`guard_weakened_reasons`). It makes a person's
  call quicker, but the count is rough and an expected value changed to match a bug is the case the guard exists for,
  so the reason says what changed, never that it is harmless.
- **Fewer tests are counted per JUnit check,** since sums let tests added to one check hide tests gone from another
  (`fewer_tests_checks`).

### Recording and deciding

- **Recording.** The completion claim is proposed in `--reported-by`'s name (one per piece and commit); the attempt is
  by the verifier (`verifier@<host>`, harness role, by default), which must differ from the reporter; a supports/refutes
  link joins them. An interrupted run is recorded as error with no link. Diff text and check output are never stored; of
  `--report-file` only sha256, size and the check names it mentions.
- **A claim's identity is (piece, commit, reporter).** `statement_hash` is client-supplied and unique per project only,
  so it cannot carry identity; on a clash verify writes a statement naming the reporter, as a last resort a random hash.
  A server-side hash check would refuse honest callers and not stop pre-emption.
- **Under a token the verifier records the claim,** because a token is one agent; the reporter goes in
  `payload.reported_by`.
- **verify writes supported, then verified, after a dry run,** keeping the state graph instead of using `force`.
- **The verify rule is the pack's** (`[verify] rule`: `replication` or `all_pass`). `min_authors` counts the implementer
  and must be at least 2, so an implementer never verifies alone.
- **Who the implementer is.** Every reporter of the piece's completions at the commit (docs/code.md); `reported_by` is
  trusted only on claims a lead, person or harness recorded, and the set never shrinks, so a worker cannot bar the
  lead or CI from deciding by naming them. The implementer's attempts never count, and it cannot decide `verified` on
  its own completion. In local mode one process can still use two names; tokens on a writer login stop that.
- **An attempt says what was declared** (`checks_declared`). Only complete attempts are evidence under all_pass and in
  the PR summary; one without the field is partial, since a missing field must not read as "everything". A failed check
  in a partial run still blocks; a partial pass is not linked and does not make a full failure "disagree".
- **Integrity flags and failures are sticky per commit.** Any valid finished attempt at the commit that failed, weakened
  tests or changed `[checks]` keeps the rerun oracle out, cited or not; invalidating it is the way back.
- **A DONE at a commit the report did not make is a person's call.** A re-run of an unchanged base passes and would
  verify work nobody did. A report's commit is not new work when it is empty or was committed (committer time) more
  than 2 minutes, the hooks' clock skew, before the reporting agent's run started; the claim is then held and the merge
  waits (docs/code-verify.md). Not a diff against the base (a merge into it empties the diff before a queued re-run),
  not a refutation (the commit may be right). Keying the decision by commit, by reporter name, then caching the line
  each leaked, because those are shared or the claim changes after the line is made, so each report keeps its own
  decision and its line is made from the stored attempt and the claim as it is then. A report's start comes only with
  its second hook event, so a line made without it is provisional: the event with the start queues the re-run again
  and withdraws that line, and a run without the start then decides nothing (it checks just before deciding and again
  under the notes lock before writing its line). The notes lock is not held while deciding, since the lead's hooks
  wait for it. Verified is final: a claim verified before the start came stays verified, and the merge gate names a
  person's retraction.
- **Disagreement is inconclusive in either direction; a lone failing re-run decides nothing,** because `refuted` is
  final and flakes exist.
- **A later completion of a piece supersedes its earlier undecided ones.** Nobody closes a report the implementer
  itself replaced (43 of 51 field completions stayed `proposed`), so `check verify` with lead authority, deciding a
  claim, decides `superseded` (oracle `none`) for the piece's earlier `proposed` or `inconclusive` completions at
  other commits (docs/code.md). It is a replacement, not a judgement, so it never overwrites an oracle's decision. A
  refuted or retracted new claim replaces nothing, since that would leave the piece only a final no.
- **A claim's judgement and its supersede never interleave.** `check verify` holds the claim's judgement lock
  (`Ledger.judging`) from the status read its decision is based on through the decision it writes, and
  `supersede_open` takes it before reading each target. Catching the refused transition and re-reading was not enough,
  because the judgement still chose its branch from a stale status. Judgement locks are taken before the project lock
  and in one order, so lock waits never form a cycle.
- **A retried verification finishes from the attempt it recorded.** The spool's receipt is the attempt id; when it is
  already in the ledger, verify rebuilds the run from the stored metrics instead of running again, since a second run
  could disagree with what is stored and link the opposite way.
- **A nameless re-run that could decide says how.** A nameless run only records (CI depends on that). For
  `verifier@<host>` the line ends with the same `check verify` with `--agent lead`, pinned to the same claim, commit,
  base and project, only when it would decide verified; after weakened tests or when the lead is an implementer it
  names `decide --as human`; after a failed or partial run, nothing. No hint under a token, which names one agent.
- **The credential scrub in `check verify` is hygiene, not isolation:** code under test still runs as the verifier's
  user.
- **The runner waits for the group** after a timeout or an interruption (signal 0, reaping the shell whose zombie keeps
  the group alive), then SIGKILLs it after the grace time.

### Environment failures (T03)

- **A check whose program is not on the machine is the environment's.** Exit 127 from one simple command whose first
  word is not on PATH and that the shell's message names as not found, or `python -m pytest` with "No module named
  pytest", failing the same way at the merge-base, is an environment failure without a pass elsewhere
  (docs/code-verify.md): a false refutation is the costliest error for a tool that catches false completions. What may
  be the piece's to add is left out (a program named by a path or one that exits 127 itself, compound commands, any
  module but pytest, the runner init proposes). The shell's message is required, since a list of wrappers to skip is
  never complete.
- **An environment failure needs a pass elsewhere, or only missing type declarations.** A goal check fails at the
  merge-base by design, so "fails the same way at the merge-base" alone would never refute a commit that leaves it
  failing. Either the implementer's own clean run of the commit passed it, or the next rule holds.
- **Missing type declarations are proved, not guessed.** tsc must be the step that failed, and each error an import of
  an image or CSS module the merge-base has, so no file is left for the piece to write (docs/code-verify.md). A wider
  rule, "type errors outside the piece's files", was tried three times and each version excused the piece's own
  unfinished work; what the proof does not cover stays the piece's failure, the side a person can overturn. Tests are
  left out because a piece usually makes an existing test pass without touching it.
- **That pass must be the implementer's, of the same definition:** its author is a reporter of the piece (or the Bash
  hook's `run_by` names one), and `check_definitions` matches the merge-base's. A pass without a definition, or a
  `check run` without `--agent`, does not count, so the failure refutes, the side a person can overturn.
- **"The same way" includes subsets:** a JUnit check whose failing tests all fail at the merge-base too.
- **No merge-base result is cached,** for environment failures or test counts. A cache key cannot see the environment: a
  failure cached while a service was down would excuse a real regression later, and an environment-dependent skip
  would make a cached count wrong. Within one verification T03, T04 and the base comparison share one store of base
  runs (`BaseRuns`), so each check runs at the base once; reusing only T04's runs left T03's to be repeated.
- **"Fails at its base too" is a cause shown, not a verdict.** A failed re-run runs each failing JUnit check once at
  the base (`metrics.base_attribution`); the run still refutes, since goal tests fail at the base by design. The
  brief's note and `status`'s yellow `fail at their base too` follow one rule (`failing_base`, from the newest valid
  refuting run): every failing check fails there the same way and a lead recorded that base (`piece base`). A default
  or `--base` merge-base is where the piece's own goal tests fail, so those stay red. An interrupted comparison never
  costs the finished run: it is recorded whole, then the interruption is raised.

### The automatic re-run

- **It decides as `rerun@<host>`, an orchestrator.** A project keeps a name's first role, so sharing `verifier@<host>`
  with a nameless `check verify` would let run order decide whether a re-run can decide.
- **It starts from PostToolUse on Agent/Task and from SubagentStop (T11).** Agent calls return `async_launched`
  without the report; SubagentStop carries it with the `agent_type` that `reported_by` needs (docs/harnesses.md).
- **Deduplication follows the spool's database and writer boundary:** cached by project, piece and commit, since
  another authenticated writer may re-run the same piece. A commit on several matching local branches needs an
  explicit piece.
- **It retries a failure once.** A failure outside the piece (a flaky test) would hold the merge and leave a dead end;
  one the retry does not repeat decides inconclusive, not a pass. Manual `check verify` does not retry (docs/code.md).
- **The failed run is recorded before its retry runs,** under an id from the receipt, so a later try finds where it
  stopped; recording both after the retry lost the refutation on a crash between the writes.
- **`check reverify --invalidate-environment` invalidates a shared failure that is gone,** at a lead's explicit request,
  so a passing retry is still never a pass by itself (the owner chose the flag on 2026-12-19). Each failed run is
  invalidated by its own evidence that no model judges: the same commit passes now, and the run's signature is
  environment suspected, or it failed as the newest refutation did while 3 or more other pieces of that failure kind
  pass in the same reverify. A piece with any failed run without evidence is left whole to a person, since one flaky
  test looks the same. Taking "shared" from the ledger's history, then per failure kind, both let a piece be verified
  on others' old failures (two reviews of PR #78); the evidence is now what the same reverify saw pass, run by run.
  Invalidating and deciding are two writes, so a reverify cut off between them is finished by the next one from its
  `reverify:` decisions, under a lock of the report so two leads decide once.

### JUnit evidence

- **`junit = true` means "a test ran".** Exit 0 with no report or no non-skipped testcase is a failed check.
- **A JUnit pass counts only from a report path of its own.** A raw Bash pass is `unrecordable`. Three fixes that
  tried to tell who wrote a shared report each let another writer's through: a shared path cannot name its writer.

### Signatures and discarded approaches

- **One signature module:** JUnit, tsc, exit code plus last error line, timeout (docs/code-verify.md). The fallback is
  heuristic, so JUnit is recommended.
- **check run looks up only after a failure,** in a 2 s thread without the embedded server, so a pass pays nothing.
- **Discarded approaches.** One per (piece, signature, approach) under `benchbook:discarded\0` (docs/code-verify.md).
  Dirty runs and runs on a stale pin leave none. Writing it never raises, so the spool never records an attempt twice.

### Pieces and findings

- **A piece is a task:** an intent tagged `piece:<name>`, so it needs no new table, status, queue or migration.
- **Paths are expanded once, at start;** the overlap test runs inside the intent advisory lock, so one of concurrent
  starts wins (docs/code-pieces.md).
- **Findings use existing claim kinds and statuses:** an `out-of-scope` `observation`. `finding accept` exists
  because no other command creates a source.
- **The finding dedup key is file + normalised sentence,** under `benchbook:out-of-scope\0`, without the author, so
  different subagents' reports merge and the hash is stable across releases.
- **Findings are parsed in the background processor,** so the hook gains no work or imports.
- **A report's findings are recorded only when the report is about this repository:** a session can delegate unrelated
  work (46 findings about a book reached a shop's brief). Folders and bare names do not count (docs/code-findings.md).
- **"The repository's file" is decided by git common dir, and the scope is queued with the project.** Matching path
  strings and re-choosing at replay kept admitting cases (nested repos, symlinks, reused worktree paths): a spelling
  cannot tell which repository a file is in.
- **A report's findings take the piece its commit names,** via `verify_requests.reported_target`, as the re-run does.

### The implementer's own runs

- **check run records through the spool, never inline.** Its 300 ms budget leaves no room for ledger imports, and a
  database outage must not touch the exit code.
- **Implementer runs are marked.** `metrics.via` runs are never independent: all_pass skips their passes, their
  failures block. The gate ignores `worktree_dirty` runs, which did not test `code_ref`.

## Hooks

- **Hook input (Claude Code hooks reference).** `SubagentStop` carries `last_assistant_message`; a `SubagentHandback`
  report is in `tool_input.message` of its `PostToolUse`. The plugin hooks both; the handler also reads `PostToolUse` on
  `Agent` (`tool_response` text blocks).
- **Uncited output is captured:** subagent output that cites no existing `e:/c:/t:` id. A hash of the full report gives
  idempotence while keeping distinct reports with the same opening.
- **Write receipts are read where the transcript keeps them.** The hook reads a tool result's `content`, else its
  `toolUseResult`, through one function (`_result_text`), since REPL mode writes a script's tool calls as virtual rows
  with empty content; a Bash line is a benchbook write only when it is that one command, with at most one leading
  `cd DIR &&` and one trailing `2>&1` (docs/harnesses.md). A pipe is refused because output after the benchbook call
  could replace or fake the receipt. Since the command line settles who wrote the output, the receipt is its last
  receipt-shaped line; stripping one kind of extra line at a time left the next kind (`cd`'s `CDPATH` output) still
  hiding receipts. For `exp run` only benchbook's last line counts, and an `exp run` error after the run means no
  receipt. The author is the command's `--agent`, read up to `--`.
- **A worker's report length is held by the hook, not only asked for.** The SubagentStop hook sends a long
  `benchbook-worker` report back once, asking for one sentence and every id (over 600 characters besides record ids,
  citing an `e:`/`c:` id the run itself wrote; docs/claude-code.md). Why: every report stays in the lead's context,
  and asking in the worker definition did not keep reports short. Not held: a report citing no record of its own (it
  may be the only copy of the results), one already handed back, or an implementer's (the lead reads its `DONE <sha>`
  and out-of-scope section). The report is spooled before the hook decides, and a sent-back one is also kept whole as
  a note (tag `sent-back`) whatever it cites; while keeping it depended on the decision, review found one new way to
  lose a report after another. A `SubagentHandback` report is captured, not shortened: holding it would mean refusing
  the handback in `PreToolUse`, which waits for a run showing how a worker answers that. Not chosen: `PostToolUse`
  `updatedToolOutput` on `Agent`, because the hooks reference gives no example of the Agent result's shape and
  ignores an output that does not match it.
- **Compaction's SubagentStop is never a report.** It has `agent_type: ""` and the summary as `last_assistant_message`,
  which repeats the conversation's findings; the capture hook drops it before reading the wildcard settings.
- **The spool.** Entries are written atomically under `~/.local/state/benchbook/spool/` by database target; a detached
  processor retries them, and later hooks or `benchbook hook replay` resume after a longer outage.
- **The spool is keyed by writer.** An entry's author is decided at processing time from the token, so each token has
  its own spool directory, and the writer digest in each entry makes a misplaced entry wait instead of being recorded
  under the wrong name. The token is never written.
- **Rotation is bridged by what the ledger said earlier.** A rotated token cannot authenticate, so whose an old spool is
  comes from its `writer.info`; a replay counts queues it cannot attribute as `held` and fails. The note guards
  against mix-ups between agents sharing a state directory, not against one of them editing files.
- **Adoption is idempotent.** A copy's name derives from the original's and is written only when neither it nor its
  record in `adopted.done` exists. An entry keeps its receipt through rotations (for a check attempt, its experiment
  id), so a retry after the database committed reuses the row.
- **Hook matching is word equality** after dropping quotes and leading assignments, with one leading `cd DIR &&` and
  optional `{junit}`, from the repo root, **and redirection containment**: the declaration's redirections must all be
  there in order, and the run may add only stdout or stderr sent to an unrelated file or to each other
  (docs/claude-code.md). Those leave the exit code the check's, so `check > out.txt 2>&1` is recorded; anything else,
  and every pipeline or list, is observed, not recorded. Comparing a projection of the redirections let one new case
  after another through, so the matcher compares the redirections themselves and tries every declaration before
  calling a run unrecordable. `check run` is recorded once, by the wrapper.
- **An unrecorded check run is explained to the agent that ran it.** When `check run` would have recorded the run, the
  bash-result hook says so in one line, once per session, agent, repository and check (a marker file, no database).
  Why: in one field ledger 154 of 190 observed runs were `unrecordable` and only hook.log said so, so agents kept
  running checks that way. Recording a pipeline's run was not chosen: the hook input carries the exit code of the
  whole command, which is the last command's.
- **The completion gate fails open** on no project, no checks, no piece, no commit, a project outside the code pack, or
  any error.
- **The completion gate holds a task only on a live piece's branch** (a live `piece start` intent names it, or
  `BENCHBOOK_PIECE` is set). Gating every non-base branch held every to-do of a lead's own session, and a config
  switch would leave the lead blocked by default. The cost: a branch without `piece start` is not gated, so
  docs/code.md tells the lead to run it per worker. Gating every branch waits for a false completion seen reaching a
  merge without it.
- **The completion gate is on TaskCompleted, not SubagentStop.** The SubagentStop hook blocks only to shorten a
  worker's long report (Hooks, "A worker's report length is held by the hook").

### Other harnesses

- **The harness is named in the hook command (`--harness`), not guessed:** Codex and Claude Code inputs look alike.
- **No exit code, no record.** A run whose outcome the input does not give (Codex `exec_command`, a Cursor
  `postToolUseFailure` error, a wrapped Gemini `llmContent`) is `unrecordable`, never a pass; `check run` stays the
  canonical path. Fixtures are built from the harness documentation.
- **No completion gate outside Claude Code:** Codex and Cursor document no task-completed event, and their SubagentStop
  "block" and `followup_message` only continue the agent.
- **Foreign transcripts are not read;** Codex and Cursor reports are captured as notes. Doctor compares input shape, not
  version numbers (only Cursor's input has one).

## Swarm fan-in

- **Notes go to the lead only.** A subagent's hooks get the lead's `session_id` plus an `agent_id`, so a verdict
  delivered on any Bash result would most likely reach a worker; every delivery point skips input with an `agent_id`
  (`session_notes.for_lead`).
- **Every lead tool result can deliver.** The notes hook matches `^(?!(Bash|Agent|Task)$)`; Bash and Agent results
  (`async_launched` too) deliver from their own hooks. Notes move before they are read, so none is delivered twice.
  With nothing waiting the hook takes p50 35 ms, under the 100 ms that would call for a shell fast path.
- **A merge waits for its verdict (the merge gate).** Leads merge before the verdict even when told to wait; a hook acts
  where the merge happens and asks nothing new of the lead, unlike a `piece merge` command. It covers `git merge` and
  `git cherry-pick` (leads integrate by cherry-picking), waits up to 30 s and holds a commit at most once
  (docs/claude-code.md). The ref is looked up both after a `cd` and where the command started: following only the
  `cd` let a failed one through. `git -C <dir> merge` is not held, since an `if` for it would start the hook for every
  `git -C` call.
- **The spool's lanes.** Re-runs have their own lane and lock (`.verify.lock`), so a worker's attempt is recorded at
  once (docs/claude-code.md). `hook replay` and adoption take both locks, verify lane first, and each processor starts
  the other lane's when entries wait there with none running, so neither lane strands the other's.
- **`[verify] parallel_baseline` is opt-in.** The merge-base run is about half a verify that changed tests, but checks
  that use a fixed port, database or directory would fail from the overlap in a way that reads as the commit's.
- **Each run of the checks gets its own `BENCHBOOK_RUN_ID`, not a lock.** Collisions (a fixed test database name) came
  from runs benchbook does not start, implementers' and the lead's own tests, and `parallel_baseline`; a lock or
  `[verify] max_parallel` would order only benchbook's runs, slowing the queue without covering those
  (docs/code-verify.md).
- **Measured** (`scripts/measure_rerun_queue.py`, eight pieces, an 11 s suite): first and last verdicts after 23 s and
  183 s, 11 s and 92 s with `parallel_baseline`; the merge-base run is 47-50% of a verify that needs one.

## CI and the GitHub Action

- **CI re-runs rather than reading other workflows' results.** The action runs `check verify` itself, so a CI attempt
  has the same shape and rule as a lead's.
- **With a shared ledger, CI never reports a completion.** It links to an existing claim (`--reported-by` its
  reporter); with none it records only the attempt and the piece shows "not reported". `pr pieces --claims` passes the
  claim id to verify, which checks its project, piece, commit and reporter.
- **The summary's "verified" is the rule, not the decision.** It applies the rule check to the recorded runs and shows
  the claim's status beside it; precedence is verified, then disagrees, then claimed only.
- **CI identity.** Owner URL: self-declared `ci:<run_id>`, a worker. Token: the token's agent, run in `trace_ref`. The
  job holding the credential runs the pull request's code, so a harness token is recommended and CI passes
  `--no-decide` unless asked and holding a lead token.
- **Only the configured author's marked comment counts,** and extra copies are deleted. Forks and Dependabot pass with a
  notice (no secrets); a missing secret on a same-repository pull request fails. With a shared ledger, a pull request
  with no pieces gets no new comment.
- **The action installs benchbook from its own tree** (`0.0.0+action`), so the commands match the action.
- **Without `database-url` the action keeps a ledger of its own run.** An independent re-run that marks weakened tests
  is worth having without a shared Postgres, a secret and trailers (docs/code-ci.md). The checks come only from the
  merge-base's committed config, and init runs in an empty repository under `RUNNER_TEMP` with the `BENCHBOOK_*` and
  `ASSAY_*` ledger variables unset, so the pull request cannot choose its own checks. A run with nothing to re-run
  updates the earlier comment; deciding and tokens are ignored with a warning.
- **The workflows pin every action by commit SHA, with its version in a comment** (`tests/test_release.py`). A major
  tag can be moved to other code, and the release job holds the publishing permission. Replace SHA and comment
  together; the sample workflow in integrations/github-action/README.md pins the same way.

## Experiments and autoresearch

- **exp run.** Refuse mode blocks a same-key, same-seed earlier run before it starts: valid ok runs always, failed-only
  runs unless `--retry-failed`; an invalidated ok run does not block, and the new run is recorded as its repeat. Notify
  mode runs it and reports `duplicate_of`. The command's output is unchanged apart from one `benchbook: ` line, and
  metrics are read only from existing formats (docs/sdk.md).
- **Partition-aware outcome.** The epsilon is `settings.partitions[p].epsilon`, else `improve_epsilon`, re-read inside
  the writer's lock because calibration runs in another process.
- **Outcomes against the verified best (the default).** A new run is compared with its scope's best verified
  improvement (`results.next_baseline`, the results summary's ranking), else the best single run while nothing is
  verified; `outcome_baseline = "best"` keeps the best single run. Why: the best single run is often a lucky seed,
  and against it every honest run after it is `worse`, so outcomes and the brief's "improved" say nothing. A verified
  result claim the ranking leaves out is still the baseline when nothing ranks. Outcomes are computed at write time,
  so 0.2.0 clients writing to the same ledger keep comparing with the best single run until they upgrade.
- **Intents** are tasks inserted as `claimed` by their creator (tag `intent`); `create_intent(..., exclusive=[field])`
  refuses a live intent with the same `spec[field]` under an advisory lock (docs/sdk.md). `ar` uses
  `partition|knob changes` for claims and `partition|code hash` for runs.
- **next_task** takes `spec_match` and `spec.distinct_agents_for` (docs/sdk.md), so replication tasks go only to agents
  in the same partition and an agent never takes two replications of one candidate. Claims by one agent in a project
  are serialized.
- **ml-research pack.** `ok_metrics_required = ["val_bpb"]` is checked in code (a JSON Schema cannot see run_status).
  Packs can name a `brief_compiler`; the ml-research brief replaces the default one.
- **Verified needs both means (T5, stricter than §10.2).** The mean of all runs and the mean of the replications alone
  must beat the verified best by epsilon: the first run was selected for being good, so it must not count twice.
- **Calibration doubles as the baseline's replication.** The first code of a partition is re-run twice and verified by
  its calibration without a comparison, so the partition gets its first verified best (docs/autoresearch.md). Fewer
  than 3 successful runs store `status: partial|failed` and the floor; a calibration not `verified` starts another
  round with fresh seeds (at most `calibration_rounds`, default 3), keyed by (origin, round).
- **No auto-verify without a baseline.** A candidate whose replications finish while its partition has no verified
  result is left unjudged.
- **Distinct replicators.** A verdict whose replications share an author or include the original author is
  `inconclusive`.
- **`replicate_max_queue` counts candidates** (default 4). A better arrival cancels the unclaimed tasks of the weakest
  candidate; otherwise it is closed `inconclusive` unreplicated. Candidates beaten by a newer verified best are closed,
  and one whose first run no longer beats "new best + epsilon" loses its unclaimed tasks and ends `inconclusive`.
- **Candidates** are the first ok run of their config, whatever the seed; the referee replicates seed-0 runs, which is
  what `ar run` records.
- **Result claims** are proposed by the referee with the first run as evidence, decided `supported` (oracle metric) and
  then `verified` (oracle rerun, all runs). Statements include the experiment's short id, so they never collide. A
  rerun-rule rejection becomes `inconclusive`.
- **ar run refuses failed code too** (a crash usually repeats); `--retry-failed` overrides. A record that cannot be
  written is queued in `.benchbook/ar_pending.jsonl` for the next `ar` command, so every started run is recorded.
- **Parent code** is compared by normalised hash, so a comment-only commit still counts as committed; a re-run of the
  parent records no parent.
- **Hardware class.** Vendor words, memory types and "gpu" are dropped; form factors (pcie, sxm4, laptop) are kept
  because they change speed. Memory comes from the name, else `memory.total` rounded to GB.
- **Imports are first runs only.** An imported record (`ar import`) has replication number 0 and is imported once per
  hardware class, whoever imports it; improvements become candidates and get replicated, since no log can stand in
  for an independent re-run.
- **The evaluator is bound through the partition, not `code_ref`.** `code_ref` stays the `train.py` hash so live re-runs
  can match imported originals; the `prepare.py` hash names the partition (`trace_ref.evaluator`).
- **A measured run without recorded code is `invalid`:** kept as a record that the approach was tried, never a candidate
  or a baseline.
- **`ar gate on` adds no mechanism.** It restores the gate settings where missing or weaker, and leaves stricter values
  and an explicit `time_budget_s = 0` alone.
- **program.benchbook.md** keeps the §9 loop block verbatim (Korean comments, as the spec requires) with an English
  rendering; the rest is upstream `program.md` adapted to the shared loop, with MIT attribution in an HTML comment.
- **Results summary: observed and verified side by side (core/results.py).** One read gives each scope the best
  observed run, the best verified improvement, the next run's baseline and what the ledger records about an
  unverified best (docs/concepts.md, "Observed and verified results"). Why: `v_partition_best`, `ar status` and the
  partition chart read result claims only, which only the ml-research pack has, so a core-pack project showed the
  best single run and no verified number. A claim with an evidence run invalidated after the decision is listed as
  not ranked, stricter than `v_partition_best`, because the summary puts a number next to "verified"; the numbers are
  the decision's own, never re-judged. It is computed in Python over one REPEATABLE READ transaction rather than a new
  view, so it needs no migration and shares a ledger with 0.2.0 clients.
- **`benchbook demo` runs the real ledger on scripted values.** Workers and a lead call the SDK against an embedded
  Postgres in a temporary directory, so recording and decisions are the product's own code, and the demo exits 1 when
  a verdict differs from its script. Values come from a fixed table, not model calls or random draws, so every
  machine shows the same numbers. The autoresearch simulator was not chosen: it needs worktrees, subprocess workers and
  timing, and its outcome varies. Isolation is in docs/demo.md; `PG*` variables are removed because one such as
  `PGHOST` would otherwise reach the embedded server's connections.
- **Simulator.** Noise is drawn fresh per run, runs sleep instead of training, and they print `sim_run_id`, `true_bpb`
  and `lucky` so the e2e can check that nothing started went unrecorded; the e2e's lucky rate (0.15) makes a 1-minute
  run exercise refutation.

## Bench

- **Circle-packing evaluator.** Violations up to 1e-9 are accepted, but every radius is reduced by the largest violation
  before summing, so the tolerance never adds score; anything larger is invalid.
- **Deadlines use `time.monotonic()`,** since the WSL wall clock steps by tens of seconds. The demo's rerun claims
  report the observed minimum for the listed seeds.
- **Dry and real runs.** `bench --dry` (simulated agents with stated assumptions) and `--sim` reports are labelled
  pipeline checks, not evidence. Real mode prints the `claude -p` commands unless `--execute` is passed (CLAUDE.md,
  "Paid runs"). C's Bash wrapper around `exp run` assigns the evaluator ID before execution, so the evaluator log and
  the ledger share a receipt without a model turn; an attempt on a held key returns at once, since waiting for the
  holder's evaluation could pass the Bash tool's 600 seconds.
- **Arm A of the autoresearch bench** is collected by a `uv` shim on PATH (wrap_train.sh); its "false best" is a keep
  whose 3-run re-run mean is worse than its reported value by more than B's calibrated epsilon.
- **Token accounting.** Sessions are kept so the SubagentStop hook can verify citations. Only transcripts reconcile all
  four token classes (stream output counts are taken at each response's start). "tokens total" is the lead's own
  `result.usage`; a resumed call's spend is its receipt minus the session's previous one.
- **Every arm keeps ToolSearch.** Without it in `--tools`, Claude Code loads MCP tools upfront, putting the 15
  benchbook tool definitions in a C lead's prompt depending on when the server connected. `ToolSearch` is in `--tools`
  and `--allowedTools` of every arm; a run records `ENABLE_TOOL_SEARCH` in `command.json`.
- **Arms exclude account connectors.** C needs the plugin's MCP server, so it cannot use `--strict-mcp-config`;
  `ENABLE_CLAUDEAI_MCP_SERVERS=false` is set for every arm. The baseline is the batch at `d65441a` with C's runs
  without connectors.
- **Cost verdicts are computed.** A cost hypothesis is supported when its mechanism explains at least 50% of the gap it
  targets and contradicted below 20%; near configs use a 25% relative tolerance per numeric key. C's extra cost comes
  from model calls re-reading their context, not near configurations, so no near-config notice is planned.
- **SWE-bench task set.** Selection reads the harness's own copy of Verified (`SWE-bench/SWE-bench_Verified`). The
  visible check is the hidden eval script without the test patch, on the PASS_TO_PASS tests that exist before it; a
  preflight confirms it (the reference fix passes) and replaces failures from same-repo reserves. A batch names its
  instances file by sha256 (`--instances-sha256`) of the bytes it read and parsed once, as swe_check does, so a file
  edited after the batch opened stops it as a harness error; re-hashing at each use was not enough, because a hash
  names bytes only when taken from the bytes used. Each resume check applies only to what it is about (a preflight is
  held to the batch's file, swebench and database, not the implementer's settings). Each instance records, at each
  phase's start and checked at its end, the benchbook commit and a hash of `git diff HEAD`; recording only at the end
  was not enough, since a phase that spanned two commits was stored under the second. compare pairs an instance only
  when both arms ran each phase under the same commit and swebench, and never from a modified checkout.
- **A re-run of a refuted completion counts when its record shows it was graded, for its commit, mode and count.**
  `bench.code.rerun_refuted` keeps a run only when swe_check exited 0 or 1 and wrote JUnit testcases, storing how many
  it graded; anything else stops it with nothing recorded, and a hung run is recorded as hung. One rule,
  `rerun_refuted.valid`, decides for both the cache and report.py which records count. Fixing the cache key, then
  checking at write time, was not enough, because the report had its own looser reader and old records still counted;
  so the evidence is in the record and one rule reads it.
- **"Ran a test" is read from the implementer's commands by a shell tokenizer** (`runs_tests` in bench/code/run.py,
  pre-registered). Its own tokenizer keeps a quoted word a word, and the visible mode is read by swe_check's own
  `argparse` setup, never from the command's text. Patching each misread case was not enough: every finding was a
  reimplementation of the shell or swe_check disagreeing with the real one. The metric is "a test command detected",
  not a confirmed run, since the pre-registration does not read tool results.
- **An arm stops when the account's limit, not the task, ended a session; that is read from the session's error.**
  `bench.code.run.account_limit` reads the API error fields (string or object) of the terminal result and of the last
  assistant API error message, then the error's own text, which counts only as a known limit message whole. It flags
  all 373 limit-ended sessions of the second batch and none of its 120 kept ones. The implementer's report is never
  searched: matching phrases or first words was not enough, since a report about rate limiting stopped the arm.
- **A harness error is not a false completion.** `swe_check` exits 3, the attempt is invalidated, and the batch stops
  until the harness is fixed. "Reported done" that cannot be verified is listed beside the rate.
- **Phase 1 verdict for the code pack (spec §8): go ahead.** False completion rate 17.9% (7 of 39, 95% CI 9.0% to 32.7%)
  against a 10% threshold; the interval contains 10%, so the decision follows the pre-registered point estimate
  (bench/results/2026-11-23-swe-verified/).
- **Boundary trials (T15)** take a preregistered local task and oracle manifest. Compaction counts only when the SDK
  stream contains its boundary event; immediate and delayed probes are reported apart.

### Pilot tools

- **`--force-compact` compacts at a fixed point.** A pilot lead's context stays far below the smallest window
  (100,000 tokens), and `--compact-pct` would compact arms with different contexts at different points, so
  `--force-compact` sends `/compact` at the same point of every phase in every arm. Both flags exist because only a
  paid smoke run shows whether headless `/compact` compacts; the owner chooses. A `/compact` that emits no manual
  `compact_boundary` stops the run.
- **The `discarded` probe asks for the identifier only;** "and why?" drew sentences that fail the exact match. A
  whole-token containment count is a sensitivity column, not the registered measure, so the measure does not follow
  the results.

## Known limits and not done

- **Not prevented:** a fake JUnit report written by the code under test; a raw writer taking a piece name or paths up to
  the lease cap; self-declared names in local mode; background processes a command leaves behind after a normal exit
  (the runner kills the group only after a timeout or interruption).
- **Autoresearch (Should):** the LLM research-director mode, the `--trust candidate` ablation, `ar init --shim`,
  hands-on MLX/macOS fork checks. `sync --trust candidate` itself exists.
- **Several re-runs at once.** Pieces finish at different times in practice, and concurrent re-runs bring the
  shared-resource question to every repository; this waits for a swarm run that shows the queue as the bottleneck.
- **A Stop hook that holds a lead's turn while a verdict waits,** added only if a lead is seen ending its turn with one
  waiting; so far each verdict came as a next tool result of the same turn.
- **A squash-merged piece** reads as unmerged once its paths change (a squash changes the patch, unlike a cherry-pick
  recognised by patch id); telling it apart needs the PR's merge commit in the ledger.
- **The GitHub Action on a real runner** has not been confirmed.
