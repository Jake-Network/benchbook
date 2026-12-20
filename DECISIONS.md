# Decisions

Each entry states a rule benchbook follows now and why. When a rule changes, its entry is rewritten in place; when the
change followed repeated findings of one kind, the entry keeps one sentence on why the first fix was not enough
(CLAUDE.md, "Review findings"). What changed when, and the reviews and pilots behind it, are in git, CHANGELOG.md and
bench/results/. Pn is a product principle, §n a section of the spec, Tnn a boundary-mode task.

## Positioning

- **The pitch is the re-run of a reported DONE; the ledger is how it works.** The README opens with "Your coding
  subagent says DONE. benchbook checks.", a demo of a false DONE caught by a re-run, a two-line start, the
  re-run's output for that DONE ("What the re-run shows", with the one line a Claude Code lead gets instead), and the SWE-bench Verified finding that whether Claude Code
  implementers test before reporting done changed between releases (36 of 39 ran no test on 2.1.330; 0 of 59 on
  2.1.337 with the same model and prompt, 0 of 60 with one sentence of the prompt removed). The package summary and
  the hook plugin's description lead with the same claim ("Don't take a coding agent's DONE on its word"). The README
  is short and shows before it explains: a real verdict reads faster than a paragraph about one, and the reference
  detail (hook exit rules, every command) lives in docs/. It has a section addressed to agents ("If you are an agent
  reading this"): an agent that evaluates tools for its user reads the README, and recommends one whose contract it
  can state (when it fits, what a subagent writes, what the lead reads, why the hooks are safe to leave installed). The pitch until the second batch, "Don't build on a DONE nobody
  tested", rested on the first: two weeks later every implementer tested, and a claim about whether agents test goes
  stale with a release. "On its word" holds either way: the agent's own test run is part of its report, while the
  re-run is independent of the release, recorded in the ledger, and catches what a report cannot show, such as a DONE
  at a commit with no new work. Why the re-run leads at all: the re-run is what a new
  user can try in a minute and see work, and most users run one to three subagents, not a swarm; "a Postgres ledger
  for agent swarms", the title until 0.1.1, names the implementation rather than a value. Experiment swarms (the
  ledger, refused duplicates, replication, lead context, cost) have their own section below the coding part, and
  their numbers sit there. Numbers are quoted under the conditions the product works in: a re-run catches what the
  declared checks catch, so the visible-check refutations (2 of 39 under a stable clock, both caused by the check; none
  in either arm of the second batch) are reported apart from the completions that did not fix their issue (4 of 39;
  4 of 59 and 4 of 60, per arm, since the arms ran the same instances,
  caught only by the benchmark's hidden tests), and a hidden-test rate is never presented as what benchbook catches. The search terms people and agents use (agent swarms, multi-agent, subagents) stay in the
  package keywords and the GitHub topics. The README's scope section is "Works with": it names what benchbook sits
  beside (your orchestrator, your tests and reviewers, agent memory and tracing) instead of a list of what it is not,
  because a list of negatives reads as a list of shortcomings. The limits stay where they apply: a re-run checks only
  the declared checks, and the guarantees catch mistakes (concepts.md, "Honest limits").
- **A second start path: the experiment demo.** The README's experiment swarm section offers `benchbook demo`:
  the verification cycle on scripted values in a few seconds, with its silent 24-second loop; docs/demo.md has the
  text of its result and `--serve`. The pitch and the first install stay the coding re-run (owner
  decision, 2026-12-12). A research-first top screen was proposed for this release. The owner kept the coding pitch
  until people new to benchbook have been shown both and their choices recorded (the growth work order's user test).
  A pitch change also changes what PyPI shows. The demo line is `uvx benchbook demo`, which runs from PyPI with an
  empty uv cache. Claims stay as in the coding section: the SciFact field record is quoted as one
  owner's run, not a benchmark, with its limits linked.
- **The first install is the hook plugin alone.** The README's start is `uvx benchbook install` (the
  CLI and the `benchbook@benchbook` hook plugin) and `benchbook init`; the `benchbook-mcp` plugin is named in the
  experiment swarm's start only. Why: the re-run of a reported `DONE <sha>` needs only the hooks (SubagentStop and
  PostToolUse on Agent queue it, the lead's next prompt or tool result delivers the verdict), the CLI and the ledger
  `init` starts; the MCP server, the worker agent and the lead skill serve experiment swarms, and their tool
  definitions are in every prompt. A separate `--light` install was not added: without `--mcp` the install already
  is the light one, and a third plugin with a subset of the hooks would double-fire next to the full one. Postgres
  stays: the verdict is an experiment and a claim, and the merge gate reads them. The install lines name no Python:
  `--python 3.13` made a package that supports 3.11 and later look like a 3.13-only one, and current uv picks a
  regular (GIL) build. It guarded against one case, a free-threaded 3.14t found first, for which
  `pixeltable-pgserver` has no wheel; uv names that cause in its error, and the README's troubleshooting gives the
  fix. `benchbook install` still reinstalls the CLI under the interpreter it runs on, by path.

## Name

- **benchbook.** The notebook kept next to the bench. `assay` was dropped because four PyPI packages (`assay-ai`,
  `assay-it`, `assay-kit`, `assay-sdk`) install a top-level import `assay`, three install an `assay` command, and they
  describe themselves with the same words (AI evidence, verification layer). `benchbook` was free on PyPI, npm,
  crates.io and as a GitHub account on 2026-11-21. Weak point: it can be read as a benchmark tool, so the README's first
  lines say what it does.
- **Trademark: web search only (2026-12-05).** Web searches for `benchbook` as a product, an app and a mark (English
  and Korean, Nice classes 9 and 42) found no software or registration under the name. What uses it are judges'
  reference books (a "benchbook", such as the Canadian Trade-mark Law Benchbook) and near names in other fields (Bench
  bookkeeping, Benchling). The USPTO, WIPO Global Brand Database and KIPRIS searches themselves were not run: they need
  a browser session. The owner chose to release 0.1.0 on this result; a database search is still owed before the name
  is registered or defended.
- **Never move a user's folder on upgrade.** A server or a hook may be using it. A pre-rename location (config folder,
  embedded cluster, state directory) stays in use while the new one has no data, and doctor prints the move.
- **Accept old names everywhere they are persisted; write only new ones.** Blob URIs, transcript markers, the viewer
  cookie, bench keys. The auto-capture hash domain keeps `assay:auto-captured` forever so stored hashes still match.
- **No `assay` command from the first PyPI release on.** Three packages on PyPI install one, and `uv tool install` stops
  with "Executable already exists" when another tool has it, so benchbook could not be installed beside them. Nobody who
  installs from PyPI ever ran `assay`; for the git installs from before the rename, doctor names what still calls it in the
  plugins, the Claude Code settings and `.mcp.json`, and prints numbered steps. The old plugin started its MCP server that way, so the `assay_*` tool
  names went with it, and the hook script runs only `benchbook`: an `assay` on PATH can be someone else's.
- **doctor's steps off `assay` act on this checkout only, and a server is edited, not replaced by a command.** The old
  plugin is replaced in the scope whose settings turn it on here, not where its install entry points: `benchbook install`
  installs for the user and would take a shared project install away from everyone else, and the entry can be another
  checkout's or a deleted folder's. Generated `claude mcp add` and `remove` commands were tried and dropped: two servers of
  one scope got the same name and the second was lost, an environment could be neither printed nor carried over, and
  each fix left another combination. Few installs predate the rename, and one edit of the entry is right for all of them.
  A server fails doctor only on evidence that it is ours (`--toolset`, an `ASSAY_*` variable, the old build's script on
  PATH), since another product's `assay mcp` looks the same.
- **Old-name notices never reach stderr on the hook path.** They wait in memory and go to `hook.log`, and only for a
  worker's event.
- **Renaming existing databases is a bootstrap, not a revision.** Legacy databases (0007 at most) are renamed in place
  before Alembic runs, keyed on schema names, so Alembic continues from the database's own revision. Function bodies are
  re-created from the newest definition in the SQL files up to that revision, so they cannot drift from a new database
  (tests assert `pg_dump` equality). Roles are cluster-wide: only the old role, rename it; both, grant the new one and
  revoke the old; only the new one, re-grant. Statements that need an administrator run first; if refused, the whole
  transaction rolls back and the exact SQL is printed. Anything else in the catalog that still names the old schema
  blocks the commit. Row data is never rewritten. `LOCK_KEY` keeps its pre-rename value so old and new binaries
  serialise.

## Package layout

- **Subpackages by function.** `core/` (ledger, models, ids, dedup, tokens, blobs, identity, brief, lookup, runner,
  globs), `checks/` (`check run`, attempts, signatures, verify requests and the stages of `check verify`), `code/`
  (pieces, findings, pr, status), `hooks/` and `cli/`, beside `db/`, `packs/`, `integrations/` and `web/`. At the top
  stay the entry points and what every layer uses (`entry`, `errors`, `config`, `mcp_server`). The runner is core:
  `benchbook ar run` uses it too, and docs/sdk.md offers it.
- **No modules at the old paths.** Before 1.0 the supported API is `from benchbook import Ledger`, the commands, the MCP
  tools and the documented `python -m` entries, which work through `cli/__main__.py` and `hooks/__main__.py`, so a hook
  command line written before an upgrade still runs. Persisted names (pack.toml `brief_compiler`, the pre-rename names)
  do not move. A process of an older version that outlives an upgrade fails its next lazy import: the spool processor
  leaves the entry queued, the MCP server and `benchbook ui` need a restart. Shim modules would avoid the restart at the
  cost of a second set of paths.
- **The `__init__.py` of `checks/` and `hooks/` import nothing.** `hook bash-result` loads modules from both and has 50
  ms, imports included; the import tests name the heavy modules exactly (`benchbook.core.ledger`,
  `benchbook.checks.verify`).
- **A function that tests replace is called through its module** (`rerun.run_checks`, the spooler's functions), so
  replacing it reaches every caller. The Ledger class stays in one file: its methods share one connection and
  transaction discipline.
- **The version comes from `v*` tags only** (hatch-vcs with `git describe --match 'v[0-9]*'`). The `bench-*` tags pin
  the code of measured runs and are named in bench/results; read as versions, `bench-h5-lead-context` stopped every
  build of a commit after it. Matching the version tags keeps those names, instead of moving or deleting them.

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

- **Migrations use Alembic** (the owner's choice; the spec said not to). Each revision runs one plain SQL file, so the
  schema stays reviewable SQL and there is no ORM. Alembic and SQLAlchemy are imported only for an upgrade; the version
  check is plain SQL, which keeps CLI and hook start-up fast. Forward-only. (P7, P10)
- `task_events` has a `project_id` column (not in the spec DDL) so per-project views and export need no join.
- **Project ids and channels.** Ids are slugs (`[a-z0-9][a-z0-9_-]*`, CHECK constraint). The notification channel is
  `benchbook_` + the id up to 53 bytes and a hashed form above that (Postgres limits a channel name to 63 bytes).
- **An invalidated run is measured again as its repeat.** A run is invalidated for an evaluator bug or because its
  environment spoiled the measurement (the machine slept, a usage limit, a network error); the decision's oracle says
  which, `environment` for the second (migration 0010; the database refuses it on a claim). Changing `code_ref` is the
  fix for the first; for the second `code_ref` is the commit under evaluation and another seed breaks seed-paired
  comparison, so the same config, code_ref and seed is recorded again with `duplicate_of` naming the invalidated
  original, in every mode. Refuse mode takes it only after that human decision and keeps one valid ok run per key and
  seed: a valid repeat refuses the next record until it is invalidated too. Letting a project setting override
  `dedup_mode` was not chosen, since it would also take repeats nobody invalidated. `ar run` keeps refusing code that
  already ran in its partition, invalidated or not: it binds the evaluator through the partition, and its referee
  invalidates for an exploit or a harness error, where running the same train.py again is not the fix. The unique
  indexes still hold one original per key and seed: two partial indexes, one over non-NULL seeds and one for NULL,
  replace `coalesce(seed, -1)`; migration 0009 narrows both to rows without `duplicate_of`, so repeats need no
  migration.
- **Partitions.** `settings.partition_key` adds a `partition` column to the leaderboard views; without it the expression
  is NULL and every view ranks the whole project.
- **Reader copies are rebuilt.** The per-project copies of the `v_*` views in `benchbook_q` are `SELECT *` snapshots, so
  a migration that changes a view drops and rebuilds all of them.
- **Settings and blobs are append-only;** a settings change notifies. `update_settings` is a JSON merge patch (RFC
  7386), orchestrator or human only, one `settings_events` row each.

### Roles and access

- **`benchbook_sql` isolation.** The copies in `benchbook_q` are filtered by `current_setting('benchbook.project')`.
  `benchbook_reader` is a LOGIN role and `sql()` connects as it, so `set_config('role', ...)` cannot escalate. Migration
  0006 revokes EXECUTE on `set_config` from PUBLIC, database-wide, which suits a database dedicated to benchbook; where
  it cannot, a NOTICE is raised and the keyword and post-query checks remain. The weaker `SET LOCAL ROLE` fallback, for
  a managed Postgres that refuses the reader login, needs `BENCHBOOK_SQL_ALLOW_SET_ROLE=1`. Only SELECT, WITH, TABLE and
  VALUES are accepted; a server cursor bounds the rows, and the 4,000-token cap includes response metadata.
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

- **Canonical JSON.** Integral floats become ints when hashing, so `1.0` and `1` are the same config in dedup (JSON has
  one number type). Experiments keep the original values that passed the project schema.
- **`is_new_best` and `v_best`.** `is_new_best` is `outcome == 'improved'`, so it honours `improve_epsilon`; `v_best`
  ranks raw values and can show a value that beat the best by less than epsilon.
- **Claim graph** (§6.1 left gaps): `inconclusive` -> supported/refuted/superseded/retracted; `supported` ->
  inconclusive/superseded/retracted as well. `proposed -> verified` needs `force=True` (two decisions otherwise).
  Terminal: refuted, superseded, retracted.
- **Rerun rule** (default `replication`; a pack can choose `all_pass`). `verified` by oracle `rerun` needs valid
  successful runs of the same configuration and code as an original run cited by a supported decision or support link:
  three distinct seeds and two authors by default (`rerun_min_seeds`, `rerun_min_authors`), including an independent
  author. The mean of all evidence runs and the mean of the independent re-runs must both beat a baseline by epsilon,
  the test the autoresearch referee applies. Baseline, first to last: the runs the decision names (`baseline_ids`,
  their mean), `payload.baseline` if numeric, else the best mean of another dedup_key with `rerun_min_seeds`
  distinct seeds among the valid ok runs in the original's partition recorded before the original, else the best such
  single run; none means refusal, except for `payload.measurement: true` claims
  (calibration included), which state the evidence mean in `payload.mean` as result claims do. Epsilon is the larger of
  the partition epsilon and `payload.epsilon`, re-read inside the decision transaction. Force applies only to graph
  transitions. (P4)
  - *Why the lead names the baseline when it decides.* A claim says what it beats, and the claim's author fixed
    `payload.baseline` before anyone reproduced it. In the SciFact swarm three claims beat the HyDE first stage on
    every seed (+0.013 to +0.036) and were refused against single runs of other configurations (0.82191, 0.82695).
    `baseline_ids` takes ids, not a number, so a decision shows which runs it beat (`benchbook get`, the viewer)
    and a weak baseline is visible. The ids must be valid ok runs of one other dedup_key in the original's partition.
    The same-seed comparison (`paired`) is stored for the reader but does not decide: with three or four seeds it
    adds little over the two means, and a second test would need its own threshold.
  - *Why the default baseline is a replicated configuration.* A claim needs `rerun_min_seeds` seeds to be verified,
    so what blocks it should be an established result too, not one lucky seed. (This is a new rule, not the one
    `v_tried.summary_outcome` uses: that view also takes one-seed configurations as candidates.) Seeds are counted
    distinct, so repeats in notify mode do not make a configuration look replicated, and its mean is the mean of its
    per-seed means, so they do not weight it either. A run without a seed is in neither its n nor its mean (both are
    over the same seeded runs; a mean that took it in once let n=3 stand for four runs) and can still be the best single
    run. The default reads the candidate runs once and averages them in Python with the function the evidence mean
    uses (`_mean`), so equal scores give equal means and the verdict cannot come from arithmetic: averaging in SQL
    first overflowed (`avg` of float8 near the float limit), and its numeric fix rounded (float8 to numeric keeps 15
    digits), which verified a claim whose runs equalled the baseline's. Only runs recorded before the
    original count: counting later runs would make the verdict depend on when the lead decides (in the swarm,
    `c:5df8add0` would then be blocked by the sentence-window configuration, replicated after it, mean 0.81598). With no replicated configuration the best
    single run stays the baseline, with `baseline_n: 1` shown. A better single run of an unreplicated configuration is
    kept as `set_aside` and shown, because a weak replicated configuration (a deterministic BM25 run under three
    seeds) could otherwise hide it. In the swarm this verifies two of the three refused claims; `c:153a3ce0`, whose
    original ran before the first stage had its third seed, still needs `baseline_ids`. `c:21db3622`, verified
    against 0.76098, is unchanged.
  - *Why a refusal carries its numbers.* A refused `verified` writes nothing, so the reason a high score is not
    verified lived only in the lead's context. `InvalidTransition.check` holds the rerun_check the decision would
    have stored, and the lead can keep it with the decision it records instead (`inconclusive`,
    `oracle_detail.rerun_check`), as `benchbook demo` does; the results summary then shows the means and baseline
    next to that claim. No decision is written for the lead: whether a refusal means inconclusive or refuted is its
    call (the refusal text says which fits).
- **One lock for claims and experiments.** Claim transitions, experiment appends and invalidations share the project
  transaction lock. The latest decision's evidence controls `evidence_invalidated` (support links when it has none).
  A verified decision by rerun also rests on its baseline: `rerun_check.baseline_runs` lists the runs the baseline
  came from (named, replicated or the single best), and invalidating any one of them flags the claim (revision 0011),
  which takes it out of `v_partition_best` and so out of later outcome baselines. Any one, not all as for evidence:
  the evidence's remaining runs still are the claim's runs, but a mean or a best run computed with a spoiled run is
  not the comparison the verdict passed. The ids were first only readable as decision detail, which the view did not
  read, so the claim stayed verified after its baseline was invalidated.
  Support counts and research activity views exclude invalidated experiments.
- **Identity.** `Ledger.open` has no default agent, so a process that forgot to name itself writes nothing. CLI commands
  that only read fall back to `human`, `brief` included: its `brief_log` row records who read how much, not a claim.
  Commands that write need `--agent`, `BENCHBOOK_AGENT` or, for `decide`, `--as`. Unknown names are registered as
  workers on first use, and a project keeps the role a name was first registered with. (§7.4)
- **Leases.** `settings.lease_seconds` is the live default (900). The renewing UPDATE checks
  `lease_expires_at > clock_timestamp()` itself, so `heartbeat` raises `LeaseLost` once the lease ran out, even if
  nobody took the task. Renewal and occupation share the intent advisory lock, and lease arithmetic under it uses
  `clock_timestamp()`, since `now()` can be older than the lock. `lease_expires_at` tells expiry from release
  (`complete_task` and `cancel_task` clear it), so no new column is needed. A `LeaseLost` renewal without `--paths`
  restores the paths only if the intent ran out; after a release or a takeover it asks for `--paths`.
- **A run-out lease nobody took still completes.** `complete_task` by the holder after expiry, with no takeover, is
  accepted and marked late (`late` and `expired_at` on the `done`/`failed` event, `late: true` in the MCP and CLI
  answers): the work was done and its summary is worth more than the lease's bookkeeping. Refusing it, as a heartbeat
  is refused, made workers in the SciFact swarm drop finished tasks. Once another agent took the task over,
  `complete_task` raises `LeaseLost`, whose message says which case it is (run out / taken over / finished), because
  the old one-size message ("stop work on that task") told workers to abandon tasks nobody else held. Intents keep
  their own rules (pieces release them; no late marking).
- **One lease expires once.** Four paths notice a run-out lease: a takeover (`next_task`), exhaustion (the same
  query's CTE), the holder's heartbeat and its late `complete_task`. All write `expired` through one condition, no
  `expired` since the last `claimed` (`Ledger._mark_expired`, the CTE inlines the same SQL), so whichever path is
  first writes it and the others skip it. Each path checking on its own would let one forgotten check bring the
  duplicate back.
- **Task linkage.** `record_experiment` without `task_id` links the one non-intent task the agent holds a live lease on
  (with several, the CLI warns). `exp run` settles the task before the command starts and passes it explicitly (with
  no task when it found none or several, `auto_task=False`), so a lease lost during the run does not unlink the
  experiment and a lease claimed during it does not link it. While the command runs, `exp run` renews the lease
  itself: the agent is blocked in that one tool call and cannot send heartbeats (SciFact evaluations ran up to 53
  minutes against the 900 s default). Each renewal is a `heartbeat` of `settings.lease_seconds` (so a changed
  setting applies at once), sent once the time left is within that length, with two conditions in the renewing
  UPDATE itself: `extend` (the expiry never moves earlier) and `attempt` (only the claim the run started under).
  Checking them before the heartbeat was not enough: the setting can drop between the check and the renewal, and the
  worker can claim the task again while the run goes on. The keeper looks after a third of the time left by the
  database clock (at least 0.1 s, at most 5 minutes); the local clock is not used to read the lease because the
  database may be on another machine and a WSL clock steps. The lease is read again when the command ends (three
  tries), so a takeover after the last renewal is reported, and a lease that cannot be read then is reported as
  unknown (`lease_unknown`). The keeper never holds up the run: a renewal waits at most 5 s for the task locks
  (`heartbeat(lock_wait=)`, a `lock_timeout`), a failed reading is retried with a backoff from 0.2 s kept within the
  time the lease had left at the last reading (failed renewals count too: one refused every time was retried ten times a
  second), and the end of the run waits at most 1 s for a renewal in flight. Two
  review rounds found a keeper that held things up (a 1 s minimum wait, a 10 s wait after an error, then a renewal
  queued on the task locks that kept a finished run from being recorded); each wait now has a bound instead. A `complete_task` summary is at most 1,000 characters: details belong in records.
- **Dedup mode is the pack's:** `refuse` (default) or `notify`. In notify mode a repeat is stored with `duplicate_of`,
  which a trigger accepts only when it names the original ok run of the same project, dedup_key and seed. The database
  cannot read pack.toml, so which projects may store repeats is enforced by the SDK only. Every repeat points at the one
  original, counts in `v_tried` (`attempts`, `ok_runs`; not `seeds`), can be `v_best` and is never a `v_partition_best`
  candidate. Its `dedup_hits` row is `notified`, not `rejected`, so "duplicates blocked" counts refusals only.

## Brief

- **Deterministic** given (DB state, task, budget, agent, `now`); `compile_brief(..., now=, log=False)` is what the
  property test uses. Optional items are trimmed bottom-up and long header fields shortened to fit 105% of the budget; a
  request that cannot fit the required structure is a validation error.
- **"Already tried"** with task tags or `spec.config_space` shows only items with relevance > 0 (§8.2); without them,
  most recent first, labelled "total". **"Since your last brief"** lists other agents' records only.
- **The code brief has no `--pack`;** the project's pack chooses the compiler. Tags are a union; `file:` matches by
  prefix; pieces are found through their `piece start` task. Other packs refuse `--tags`.
- **"Reads that changed a plan" is an upper bound:** `brief_log` does not record what a brief showed, so it counts
  citations of claims a brief could have shown.
- **A verified line says whether it still applies (T10).** `applies at HEAD` when the piece's files are the same at HEAD
  (an unmarked line reads as "HEAD moved, so it no longer applies"); `changed since (N commits)` counting only commits
  that touched them, which says how much of the piece moved, not how busy the branch was; `not merged into this branch`
  when HEAD never had the commit (a diff alone would read that as changed); `merged (cherry-pick)` when HEAD has every
  own commit of it under another commit with the same patch id, counting changes from HEAD's copy (a field lead
  integrating by cherry-pick saw five of seven verified pieces as not merged). Each pair is confirmed with
  `patch-id --verbatim`: git's patch id leaves whitespace out, so `value = "a b"` and `value = "ab"` passed as one
  patch, and whitespace can change what code does; `commit not in this checkout`. The
  patch comparison covers merge-base..HEAD and merge-base..commit, and all of one brief's share 2 s of their own
  git time, since a long integration branch makes each one slower; past that the line keeps `not merged into this
  branch`, which HEAD's history still shows. The brief's other git calls are not charged to it: on a slow checkout
  they used it up before the first comparison. The compared
  set is the recorded files (`payload.files`), else the declared paths, else the directories: the files are what the
  re-run checked. Nothing to compare, or a git call past 2 s, leaves the line unmarked rather than guess. A discarded
  approach keeps its place unmarked: its signature still says what failed.
- **A piece's files are its own commits' files.** `check verify` records the files the piece's own commits changed since
  the merge-base (at most 200, else only directories); the merge-base diff alone lists another piece's files when the
  worker branched after that piece was merged. A commit is left out only when something says it is another piece's and
  nothing says it is this one's (another piece's reported commit, a `Benchbook-Piece` trailer naming another piece,
  another piece's check runs at it), and only if another piece's reported commit in the range reaches it. A merge commit
  contributes the files it changed itself (those that differ from every parent). Paths are kept as git has them. With no
  own commit, the merge-base diff is recorded. The errors are not equal: a file listed in excess adds a mark a reader
  can check, a file left out hides a stale verification. The first version left out every commit another piece reaches
  and every merge commit; reviews showed each hiding a stale verification, so a commit is now left out only on positive
  evidence.
- **Re-run states.** "Reported, not re-run" means no evidence either way; a completion with a supporting or refuting
  link is under review. The brief's "Re-run, not decided" is a `proposed` or `inconclusive` completion with any re-run
  linked, supporting or refuting. `status` sorts the same completions by their links: a refutation makes a rerun
  mismatch, supporting re-runs only make "re-run not decided". So a refuted completion nobody decided is in the
  brief's section and counted as a mismatch by `status`. A `supported` completion stays "reported only" until both
  rerun decisions are made.
- **An environment error is cleared per check, not per run.** It stays in the brief until every check it left unjudged
  has a result in a later `check verify` of the commit under the same definition. Taking the newest run of the commit
  instead let `--checks lint`, or a latency experiment recorded with the piece's name, hide that `unit` never ran. So
  `check verify` records `check_definitions` too, and an attempt without them matches no partial run. A later run that
  finished every check it declares clears the error whatever the definitions: the fix is often the definition itself (a
  longer timeout, another command or name), and then no run has the old one again.
- **Undecided completions leave the brief after 3 days** (`RECENT_DAYS`) and are only counted. In a field repository
  eleven completions, all merged and none decided, took most of every session's brief within four days. Recognising the
  merge instead does not work in general: a clean cherry-pick keeps the patch id, but squashes and review fixes
  change it, and recognising a merge is not a decision. Where it is recognised (`--here`: reached HEAD by a merge
  commit, off HEAD's first-parent line, or picked) and the re-run passed and decided nothing, the line is only
  counted, `(N merged without a decision)`: a later field brief's eight undecided lines were all merged, and a mark
  on each still left them in the list as work. Only those: a failed or weakened commit merged without a decision is
  exactly what a lead must see, a commit on HEAD's own first-parent line is the branch's work rather than a merge of
  it (workers committing on the lead's branch, the piece's worktree), and a completion never re-run can mean a stuck
  spool. The completion stays undecided. One rule (`MergedPasses`) decides this for the brief and for `benchbook
  status`: the first fix narrowed the brief alone and spared only HEAD itself, so status still counted weakened
  passes and an earlier commit of the lead's own branch still folded; two copies of the rule had drifted apart, and
  "in HEAD's history" was the wrong test for a merge. The pass is the completion's own evidence (support linked to
  it and no refutation), not the newest run of its commit: a third review folded a refuted completion after the
  worker's own unlinked run passed, since the rule read the runs of the commit rather than the claim. When git gives
  HEAD's history but not its first-parent line, which commits are merges is unknown, and nothing is folded. Recording the integration at the merge gate would add a record
  kind that also counts commands that failed. The cost:
  a completion that still needs a person is after 3 days only a number and a search command. "Re-run, not decided" has
  one line per piece, its newest completion among the recent ones: a piece judged recent by one commit and shown by
  another put an 8-day-old re-run on the line and hid yesterday's. `status` has no such cut and reads each piece at its
  latest reported commit.
- **The footer asks for the approach name:** naming it is what makes a failure a discarded approach. A delegated
  implementer never runs `check verify`; the hook re-runs its DONE report, so the report's own `approach: <name>`
  footer line, read by the `piece:` line's rule, is where it names one (in the field all 26 discarded approaches read
  "(no approach named)"). While no shown line names one the section is titled "Failed re-runs by signature": a list
  of failures titled as approaches told the lead nothing about what had been tried.
- **A scoped brief's findings title also counts the project's open findings** when the two differ: `(2 of 41 in
  scope, 78 in project)`. In the field `status` said 78 open and the brief 2 of 41, and neither said what it left out.
  The project's count is the one `status` gives; the lines stay those in scope. Each finding line gives its age and, with
  a checkout, `file changed since (N commits)`: 79 findings were open and none was ever accepted, and a fixed one
  read as an open one. Commits dated within 5 minutes of the finding do not count (the piece's own commit, a clock
  step). git walks back to a day before the finding and the dates are compared after: `--since` alone stopped at a
  commit dated before its parent and hid a change behind it, and walking the whole history took a large repository
  past the brief's git timeout once per finding. Closing a finding as fixed or won't-fix is left to the owner's decision (report §1.6).
- **One failure on 3 or more pieces is one brief line,** "same failure on N pieces, environment suspected", naming
  the first few. In the field 14 pieces that never touched the media module failed one media test while the object
  storage was down, and their 14 claims filled "Discarded approaches". Only the brief groups them: each claim is still
  recorded and still the piece's (whether such a failure counts against the piece is the verification policy's call,
  "Environment failures"), and `get`, `search` and the PR summary show them one by one. A noted dead end is not
  grouped, since its signature is a person's reason. The section counts lines, so its "N of M" stays what can be shown.
  A JUnit failure of 10 or more other tests (`+10 more`) is grouped by its check and the first failure's exception
  type, not its exact text (`GROUP_MIN_MORE`): a temporary database dropped under each run failed 40 to 64 tests with
  `OperationalError`, a different count each time, so exact signatures never matched. Fewer failures keep the exact
  signature, and so does an assertion type (`AssertionError`, JUnit's `failed`, `...Failure`) however many failed:
  an assertion is the test's own verdict, so three pieces' real regressions are never one environment line. The type
  is the one every test of the part failed with, which the signature names (`+40 more, all OperationalError`); a part
  of several types, or recorded before that, keeps its exact text. Keeping assertion types out by the first test's type
  was not enough: a first test's OperationalError followed by each piece's own assertion failures still grouped, since
  the signature carried the first test's type only. Whether a shared failure is the environment's is one rule
  (`environment_suspected`) for the brief's line and for `status`, and it needs evidence: every failing check timed
  out or failed JUnit tests whose types are all known and none an assertion's. Anything else (an assertion, an exit
  code and a hash of the last line, tsc errors, tests of several types) is grouped without the suspicion and stays a
  mismatch. One exception reads a JUnit part without `, all <type>` by its first test's type: 3 or more pieces sharing
  the whole signature, every part's hash included (`suspected_signatures`, the one rule for the brief, `status`,
  `check reverify` and `doctor`). Pieces that changed different things do not fail the same set of tests the same
  way, and the field's 15 outage pieces were recorded by 0.3.0, before the signature named a part's single type, so
  the rule written for them never fired on them. Matching on the group key instead (the parts it keeps whole) let
  three signatures whose grouped part differed on each piece count too (external review of PR #78). A signature
  carries no mark of the version that wrote it, so a current part of several types shared whole by 3 pieces counts
  as a 0.3.0 one does: the identical failing set is the evidence either way, and a stacked base's failure, the other
  reason for one, is told apart by "fails at its base too". Signatures that
  differ in their hash (an `OperationalError +63 more` beside a `+40 more`) still say nothing of their types; those are
  left to `check reverify` once the service is back. Two rounds excluded one case each (assertion types, then a first test's type standing for the others) and
  a third found the next one, a check without JUnit whose signature names no type at all: as long as an unknown type
  counted as the environment's, each kind of signature without a type was another such case. The
  line says how many other signatures it holds. Such lines come first in the section, whatever their age: by recency a
  group of 15 pieces whose last failure was older sat in "+4 more", and a sign to fix the environment should be read
  before any one piece's approach. `benchbook status` and the viewer count a piece refuted by such a failure as
  `environment suspected` (yellow, with `benchbook check reverify` named as the next command), apart from `rerun
  failed` (red): 26 red mismatches in the field were mostly one outage's, and a first user who sees three of four red
  marks be their own machine stops trusting the tool. A piece whose failure is its recorded base's is `fail at their
  base too` ("Environment failures"). The `--json` keys stay `rerun_mismatch` and `rerun_environment` for clients of
  0.4.0. The decision is unchanged (the claim stays refuted); only the count says where to look first. A piece one
  run also supports (a retry that passed) stays a mismatch: runs that disagree are a person's to read, and the viewer
  showed "environment suspected" beside a passing latest run.
  The `test changed since` mark is judged per claim, each at its own commit: taken from the newest claim alone, one
  failure on an older test version marked and moved a group two pieces still failed on. A group moves to the end only
  when the test changed for all its claims, else it says for how many.
- **`--here` leaves out untracked root files of a kind nothing tracked has.** Untracked files are in the scope so that
  work not yet added counts; in the field the root held a person's `.docx` and `.zip`, which became scope in every
  session (and enough of them would lift the scope to the whole repository). An untracked file in a directory, or at
  the root with a suffix some tracked file has, still counts: a suffix rule alone would drop a new kind of code in a
  directory, and a root rule alone a new root `tool.py`.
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
  excluded from git status there. It is written even when the brief is empty. Its first line names the project and the
  ledger (a hash of the URL without password, or of the data directory); it is used only for the same project and
  ledger, and only when the ledger could not be reached, never after a refusal (a revoked token, a failed login, an
  unknown project).
- **status groups reports by each piece's latest active commit (T13)** and checks the queue and the last 24 hours of
  hook failures as doctor does; an overdue report triggers the replay warning.
- **Each harness gets context through its documented hooks (T16);** docs/harnesses.md has which. Gemini CLI injects at
  SessionStart and AfterTool because PreCompress cannot modify the summary.

## Interfaces

- **CLI.** `--json`, `--project`, `--agent` are accepted anywhere on the command line. Usage errors exit 1; 2 is a
  duplicate or a `Conflict` (a live intent holds the key or the paths). `exp run` exits with the command's code, 124 on
  timeout, 128+N on signal, 2 for a duplicate, 1 for a failed write. Extra commands: `get`, `search`,
  `task heartbeat|cancel|show|claim <id>`, `db stop|url`. `python -m benchbook` and `python -m benchbook.cli` dispatch
  through one module, so there is one global state.
- **Settings from the CLI, not MCP.** `benchbook settings set KEY VALUE` (orchestrator or human) is the shell path to
  `update_settings`; the SciFact lead could not change `lease_seconds` or `partition_key` without Python. There is no
  MCP tool for it: the lead has Bash, settings change once or twice per project, and every tool definition is read
  with every prompt. `update_settings` still stores any key (packs and integrations add their own), but the CLI warns
  about a key outside `KNOWN_SETTINGS`, since a typo such as `lease_second` was otherwise kept and read by nothing.
  `init --partition-key` sets the key only on a new project; on an existing one it points to `settings set`, so
  re-running init never changes how recorded results are compared. A known key's value is checked before it is
  stored (type and range, `settings_problems`): `partition_key` `["split"]` was saved and every scored record failed
  after it, `lease_seconds` 0 was saved and silently read as 900, and one of 1e14 s made every claim fail on interval
  overflow (leases are at most a year). A record is checked against `config_schema` inside its own transaction,
  after the project lock that `update_settings` also takes, so a schema change and a record are serialized: reading
  the schema fresh before the transaction (the first fix, for an MCP server that kept the schema it was opened with)
  still let a record checked against the old schema commit after the new one. JSON Schema `false` is a schema that
  refuses everything; only a missing key checks nothing. Reads of what was recorded (`experiments(config)`) do not
  apply the current schema.
- **MCP.** `mcp` 2.x (`MCPServer`), pinned `mcp>=2.3,<3`. Expected failures are raised as `ToolError` so the model sees
  the message (other exceptions are masked). stdio MCP advertises its tools before opening the project, so
  `benchbook init` works in the same session. `benchbook serve` mounts the HTTP MCP at `/mcp` with the SDK's Host-header
  check (DNS-rebinding protection) on.
- **Two Claude Code plugins.** `benchbook` carries hooks only; `benchbook-mcp` carries the MCP server, the
  `benchbook-worker` agent and the lead skill (`/benchbook-mcp:benchbook-lead`), which serve or teach ledger tools that
  a hook-only install must not load. The worker's tools are `mcp__plugin_benchbook-mcp_benchbook__*`: Claude Code keeps
  the hyphenated plugin name in the prefix. Copied by hand, the skill is `/benchbook-lead`. bench/real.py loads both
  plugin directories.
- **Worker prompts.** The worker rules (§12.2) are an English rendering of the spec's six rules. Workers hand the lead
  "a short summary with the record ids": the lead's context stays small because results live in the ledger, not because
  of a sentence count. The hard bound is the 1,000-character task summary, enforced in code.
- **init** defaults to the code pack only without `--metric`, so the research quick start is unchanged. An existing
  config.toml is kept, with only its `project` line rewritten, so `init --pack code` can pin the `[checks]` already
  there; check proposals are appended only when it declares none, without asking off a terminal. A code project's `init`
  names the code commands next. Packs can declare `[project]` defaults; the code pack partitions by piece, which keeps
  the false-completion query within `v_leaderboard`'s 50-per-partition cap.
- **init proposes what the repository already declares.** In three field repositories the first proposal had to be
  corrected by hand: pytest at the root where the Makefile ran the suite in parts, a `uv run ruff` that synced for four
  minutes and found no ruff, and no install step for a clean worktree. A Makefile target is proposed as it is, and the
  Makefile guarded. Lifting a lone pytest command out of it, to keep the JUnit report, was tried and dropped: prerequisites,
  other rules, conditionals, variables and includes all change what the recipe does, and each way of reading them halfway
  proposed half a suite, or a suite without its environment. init names the JUnit command instead.
  Test runner configs are guarded by file name and test folders whole; the configs are code, and reading `setupFiles`
  out of them with a pattern would be right only for the simple ones. `[verify]` is proposed from what a clean worktree
  has, never from what this checkout happens to hold: the tracked lockfile decides the package manager. For a
  generated file (`next-env.d.ts`) init only prints the command. Copying it was the first proposal, and in a new clone,
  which has no such file, the copy failed before any check ran. `next typegen` in `prepare` was the second: it rewrites
  `tsconfig.json` and, outside CI, installs missing type packages, so a commit broken there passed. Restoring the file and
  setting `CI=1` stops that, but then a commit without its type packages fails in `prepare`, which counts as the
  environment and not against the commit; the command also needs what `next.config` needs. That is the owner's choice.
  A compose file's services that publish ports get a `prepare` line that checks each one runs (`docker compose -p
  <project> ps --status running --services | grep -qx <service>`), written as a comment: required by default, a
  service the tests never use would fail every re-run as the environment, and init cannot tell which ones the tests
  use. Services under a profile get a line of their own, since `docker compose up` does not start them. `-p` names
  the checkout's compose project, which a re-run's worktree, in another folder, would not share, resolved as compose
  does (`COMPOSE_PROJECT_NAME` from the shell, then `.env`, then `name:` with its variables filled, then the folder):
  the file's `name:` taken as written was `${STACK_NAME:-...}`, which compose refused as a project name (external
  review of PR #78). The service is matched with `grep -Fqx --`, so `db.prod` is not a pattern. In the field 17 of 26
  red re-runs were a stopped object storage and a shared database, which such a probe turns into environment failures
  that refute nothing; `benchbook doctor` warns when 3 or more pieces failed one environment suspected failure in the
  last 7 days and `prepare` checks no service.
  Python tests without a pyproject.toml (beside `setup.py`, `setup.cfg` or `requirements.txt`, or alone) get
  `python -m pytest`, since a repository with tests and no check gets nothing verified. It is looked for last: a
  Makefile, a package.json test script, go.mod or Cargo.toml says more about how the suite runs, and a Node repository
  with a Python script named `test_*.py` keeps `npm test`. Without a runner the command names `python`, or `python3`
  when only that is on PATH at init: in a clean Debian container `python -m pytest` exited 127, and the re-run refuted
  the commit for its environment, the false "not done" this product must not produce. Which files pytest collects is
  read from its config by one module that follows pytest's own code (`checks/pytestcfg.py`: the config file's order,
  `testpaths` globbed, `python_files`, `norecursedirs`, `--ignore` and `--ignore-glob` in `addopts`, a file named in
  `testpaths`), and its tests compare it with pytest's own `--collect-only` on each layout: three review rounds found
  a rule written from pytest's documentation missing one more case each time. init itself never runs pytest: collection imports the project's test modules and
  conftest files, which is running its code.
- **Worktrees.** With no `.benchbook/config.toml` upward, the main worktree's copy is used
  (`git rev-parse --git-common-dir`). A `[verify] copy` file that a linked worktree lacks is taken from the main worktree
  too: an ignored `.env` exists only there, and a subagent's report is re-run from the subagent's worktree. The linked
  worktree's own file comes first, since a different `.env` there was put there on purpose. The folder that holds the git
  directory is not proof of a main worktree (`git init --separate-git-dir`, a bare repository named `.git`), so git is
  asked in each candidate whether it is the top of a working tree on that git directory; with none, nothing is copied.
- **uninstall and doctor read `installed_plugins.json` by scope.** `claude plugin uninstall` without `--scope` means the
  user scope, and a local install is found only from the folder it was made in. Uninstall removes user and local installs
  of this checkout. A project-scope install is the repository's committed setting, so it is only named. doctor asks another
  question, what runs here, and the settings decide that: a plugin enabled in a linked worktree runs although its install
  names the main one. A list that cannot be read is not an empty one: uninstall then tries every plugin, and doctor fails.
  The command for an install whose folder is gone recreates the folder as a git repository of its own: Claude Code edits
  the settings of the checkout around the folder it runs in, which for a deleted worktree is the main one. An outdated
  plugin that runs here and is listed only for a deleted folder is installed again in this checkout instead.
- **uninstall** removes the whole state directory, dropping unrecorded spool entries by decision, and lists what it
  removed. `.benchbook/` goes only when `git ls-files` exits 0 with nothing tracked there: a failing git prints nothing,
  which must not read as "untracked". `--purge` removes a cluster, not any directory: it needs `PG_VERSION` and
  `pg_ctl status` saying no server runs, and otherwise keeps the directory and says why.

- **Viewer: the results panel comes first.** An experiment project's overview opens with the results summary of one
  scope, in the order a reader needs it: the scope and metric, best observed, best verified improvement, what that
  verdict was compared with, the next run's baseline, why the best observed run is not the verified one, then the
  chart and the decisions. A partitioned project that is not autoresearch gets this page per partition. Before, it
  got the autoresearch page, whose figures read `config.partition`, so a `partition_key = "split"` project showed
  empty counts. Autoresearch keeps its cards below the panel. A `?p=` that names no partition is a 404 that lists
  the partitions, rather than the first partition shown in its place; runs without the key are their own scope,
  `(none)`. The chart is SVG drawn on the server, not uPlot: each kind of point has its own shape (circle, diamond
  and line, cross) besides its colour, and an htmx refresh replaces it with the rest of the page
  (`hx-sync="this:replace"`, so an older response cannot land after a newer one). After the event stream reconnects, the page reloads once, since changes made while it was down sent no event.
- **`demo --serve`** serves the demo's ledger on 127.0.0.1 without the MCP endpoint until Ctrl+C. A port in use
  takes a free one, and the URL printed is the one bound. SIGHUP is handled like Ctrl+C: when only the demo's
  process gets a signal, it cleans up its own embedded server. During database initialization it lets the startup
  subprocess finish before handling the interrupt. Temporary database files are kept if shutdown cannot be confirmed.

## Code pack verification policy

### Declarations and the guard

- **check verify runs the merge-base's declarations,** never the commit's or the verifier's checkout's, so a piece
  cannot choose its own checks; guard and `checks_changed` use the same merge-base. With neither `.benchbook/config.toml`
  nor the pre-rename `.assay/config.toml` at the merge-base, verify uses the newest ledger pin of the piece, else of the project, leaving out pins by the
  piece's implementers, and refuses without one. A config.toml there (at either path) must declare valid `[checks]`: a pin
  does not stand in for an empty or broken table. Default `[guard] paths`: `tests/**`, `**/conftest.py`,
  `.benchbook/config.toml`.
- **Pins (T01).** `checks_source`, `checks_pin`, `checks_pin_id`, `checks_pin_piece` and `checks_sha256` are written
  only on pinned runs, so other runs keep exactly their metrics. The newest pin is in effect; a re-pin counts as a `[checks]` change only when the pin in effect
  at the first attempt is missing or has another sha256, so re-pinning the same declarations sends no piece to a person.
  Only a pin taken from config.toml is compared with the working tree. When it no longer matches, the run is marked
  `checks_pin_stale` and says to re-pin, and `doctor` checks the same before any run: the field case was a `[verify]
  copy` added after `init`, whose failure was reported as the commit changing `[checks]`.
- **A piece's guard base is the lead's record in the ledger.** Stacked pieces branch from other pieces, so one ref per
  project (`[guard] base`) counts every test the pieces below changed as weakened by the piece above, so every piece
  of a stack goes to a person. `benchbook piece base` records the
  commit as a note claim, read with the pin's trust model: before the work, append-only, records by the piece's
  implementers left out. One function picks the base for every run (`--base`, the record, `[guard] base`,
  `origin/main`), because one weakened attempt of any run sends the completion to a person, so a re-run on the right
  base alone would still be blocked by the implementer's own runs. Not chosen: reading a `base:` line from the
  implementer's report (an implementer naming its own last commit empties its guard, and the guard is there so the
  implementer is not trusted), and inferring the fork point from branches (a branch the implementer makes on a commit
  of its own piece moves the base past its earlier commits and hides their weakenings). Only a lead's record counts
  (orchestrator or human role), since the Bash hook's attempts carry no agent name to leave out; a record whose commit
  is missing or at or past the commit under test is skipped, as it would fail every run or empty the guard. The record
  is a commit, not a ref resolved at run time, so nobody moves it by moving a branch; the lead records again when the
  piece below moves.
- **Every file pytest may read as its config is compared, for every guard.** Three reviews of PR #67 found init's
  guard missing what pytest collects: the `python_files` patterns, then `*_test.py` and the `testpaths` folders, then
  a pattern with a folder (`qa/spec_*.py`), a wildcard `testpaths` and the config file itself, whose `testpaths` a
  commit moved off a failing test and was verified. Each fix added paths to a list written once at init, and the
  config can change under it, so `check verify` compared the config pytest reads at the root, chosen and parsed as
  pytest 9 does. A fourth review got past that four ways: a `pytest.ini` with a UTF-8 BOM (the parser failed at both
  commits, and two failures compared equal), `cd pkg && pytest`, `pytest -c configs/custom.ini`, and pytest 8, which
  does not read the `pytest.toml` pytest 9 picks first. Emulating which file a run picks needs where the check runs,
  what it passes and the pytest version, none of which a declaration shows (`make test` hides all three). So nothing
  is picked: a changed file that any pytest could read as its config, in any folder, is a weakened guarded file when
  what pytest can take from it differs. `pytest.toml`, `.pytest.toml`, `pytest.ini` and `.pytest.ini` count by
  their bytes, as does a file a check hands pytest (`-c`, `--config-file`, `@args` after the word that names pytest
  or a runner that can hand pytest its arguments without naming it (tox, nox, hatch, make, just, poetry, pdm, uv),
  or in a `PYTEST_ADDOPTS` a command sets; another program's `nginx -c conf/nginx.conf` is not pytest's, and a word
  that names pytest or a runner as another program's argument still counts, since guarding too much costs a review
  and too little lets a weakening through) and
  an arguments file named with `@` inside such a file or in a config's `addopts`, followed as pytest follows them
  (recursively, at both commits): a selector file two `@` away decides which tests run as much as the command does.
  What the checks name, and what those files name, is read before the configs found by an `@` in them, so a config
  with an e-mail address cannot spend the reads; past a bounded number of reads every changed file counts as
  weakened, since what an unread file names is unknown and unknown must not read as no change. Any other `.toml`, `.ini` or `.cfg` (the suffixes pytest reads a `-c` file by) counts
  by its `[pytest]` and `[tool.pytest]` tables or `[pytest]` and `[tool:pytest]` sections, parsed, so a dependency
  bump in `pyproject.toml` stays no change. A file that does not parse on either side counts when its bytes differ, for
  `pyproject.toml`, `tox.ini` and `setup.cfg` always and for another name when it mentions pytest. Every option can
  drop or pass tests without touching one (`testpaths`, `addopts` with `-k` or `--ignore`), and a test count does
  not see a failing test swapped for a passing one. The cost is a review for a config pytest does not read (a
  sub-project's `pyproject.toml` with its own pytest table). The comparison holds whatever the declared checks run:
  a `make test`, tox or a script runs pytest without naming it, so leaving out a check that does not name pytest
  (`test -f impl.txt`) could miss one that runs it. Not followed: a module `-p` loads, which is code like a
  conftest.py and is found through `sys.path`, and options a script or Makefile passes to pytest without a file.
  Not chosen: guarding the files by name only, since `pyproject.toml` is also the manifest and a dependency bump
  would go to a person. init still guards the test files the config names (`python_files` anywhere, `testpaths`
  whole).
- **The guard diff uses `--no-renames`,** so a test moved out of a guarded folder shows as the deletion it is.
- **Added tests are not weakened tests (T04).** A piece usually adds tests, so the guard splits changed guarded files
  into added and weakened (table in docs/code-verify.md, "Added tests and weakened tests"); only a weakening or a
  `[checks]` change sends a piece to a person. `guard_weakened` is written on every attempt. A change to a conftest.py is
  a weakening, since an autouse fixture or a collection hook can weaken every test without deleting any, except a new
  conftest.py that only imports plain functions from the repository (rules in docs/code-verify.md). Two review rounds
  found ways around a list of bad patterns (an autouse decorator, a hook name; then default arguments, annotations,
  a submodule a from-import loads, an aliased fixture name, a parent fixture's request), so the rule is an
  allow-list of what Python evaluates: an import statement loads the modules it names, the packages above them and
  the submodules a from-import names; a def statement evaluates its decorators, defaults, annotations and type
  parameters. Every repository module reached that way must be inert under that list, and anything the checker does
  not recognise is weakened. Fixture names are checked the same way: an imported fixture passes only with a name the
  repository does not use yet, since a request can reach it from any test, fixture or ini file. A new binary file is
  added when it is data: it cannot change an assertion, a test that reads it is classified on its own, and a
  compiled module or archive Python can import from stays weakened.
- **A new conftest.py in a new folder is a new test module.** In a real repository the import-only rule passed almost
  nothing: nearly every module a conftest reaches defines an enum, a constant or `__all__` (not inert), and
  re-importing a shared fixture, the main use of an import-only conftest, always reuses a name the repository has. But
  pytest applies a conftest's fixtures only to the tests below its folder, so in a folder that held no file at the
  merge-base it cannot change an existing test; its top-level code runs at collection just as a new test module's,
  which the guard already counts as added. Only hooks reach every test, so a `*` import, or a `pytest_` name bound
  or named by the code that runs at import, is weakened. Function bodies are not looked at: they run after pytest has
  registered the module's hooks, and a first version that also read them sent a fixture returning
  `tmp_path / "pytest_cache"` to a person. Not chosen: widening `_inert` to classes and assignments (a class body or an assignment's right side
  runs arbitrary code, so the list would never end and real modules would still fail it), and dropping the fixture
  name check (in an existing folder a new conftest can replace a fixture its tests use). In a folder that had files
  the import-only rule stays. The scan stops the plain ways a conftest brings a hook, not code written to dodge it
  (a name built at run time, `globals().update(...)`, a fixture that calls `pluginmanager.register`), and code that
  changes something global for the tests that run later (a patch never undone, a module that shadows another on
  `sys.path`) passes too: a new test module can do all of these and is added, and a list of such patterns would never
  end, the lesson of the import-only rule. A conftest.py is found by name case-insensitively and folders are compared
  case- and normalization-insensitively, as macOS does.
- **Names added to an import are lines added.** A Python test file whose deleted lines all sit inside import statements,
  and that still imports every (module, level, name, alias) it did, counts as appended; otherwise adding one name to a
  multi-line import sends a verified piece to a person. Both versions are parsed: a textual rule also passes
  `assert f(1)` rewritten as `assert f(1,` + `2)`. Other languages keep the line rule, and a file that does not parse is
  weakened (tests/test_mutations.py, `IMPORT_ROWS`).
- **A weakened file carries a reason, and the reason decides nothing** (`guard_weakened_reasons`): in the field all 21
  decisions sent to a person were intended test changes (imports moved, an expected value updated by a review), and
  the brief named only the files. Counting removed tests and asserts from the diff's lines, comments and string
  literals left out, is rough, and an expected value
  changed to match a bug is the case the guard exists for, so "N assert lines rewritten" still goes to a person, and the
  reason says what changed, never that it is harmless: `assert total == 42` loosened to `assert total or True` reads
  the same as an updated value. It only makes that decision quicker.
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
- **Who the implementer is.** The claim's author and `payload.reported_by` (the author is left out only when a lead,
  person or harness names another reporter). Every completion claim of a piece and commit adds its reporter,
  `reported_by` is trusted only on claims a lead, person or harness recorded, and sets never shrink, so a worker cannot
  bar the lead or CI from deciding by naming them. The implementer's attempts never count, and it cannot decide
  `verified` on its own completion. In local mode one process can still use two names; tokens on a writer login stop
  that.
- **An attempt says what was declared** (`checks_declared`). Only complete attempts are evidence under all_pass and in
  the PR summary; one without the field is partial, since a missing field must not read as "everything". A failed check
  in a partial run still blocks; a partial pass is not linked and does not make a full failure "disagree".
- **Integrity flags and failures are sticky per commit.** Any valid finished attempt at the commit that failed, weakened
  tests or changed `[checks]` keeps the rerun oracle out, cited or not; invalidating it is the way back.
- **A DONE at a commit the report did not make is a person's call.** In the SWE-bench second batch an implementer
  that found the bug already fixed reported `DONE <HEAD>`; a re-run of the base passed and would have verified work
  nobody did (the hidden tests showed the bug was not fixed). `check verify` decides for each report whether its
  commit is new work: not when the commit is empty, or was committed more than 2 minutes before the reporting agent's
  run started (from the subagent's transcript, or `--started-at` with `--reported-by` or `--claim`). The decision
  is stored on the attempt that report's re-run records, with the start, and the lead's line for that report says
  it, so a merge waits. The claim is held (neither `check verify` nor `decide --oracle rerun` verifies it) while
  some report of its reporter started after the commit and none before it; an empty commit holds every claim.
  The decision is the report's, not the commit's or the reporter name's, because both of those are shared: the first
  version marked the commit for every claim, so a reviewer reporting the implementer's commit would have held the
  implementer's work; the second named the reporter, but a reporter is an agent type, which two agents share, and
  the hook kept one verdict line per commit. A latecomer of the implementer's type reporting first held the
  implementer's claim and line, reporting second got the implementer's clean line, and a mark read only from valid
  finished attempts was lost when the first run failed in its environment and `check verify --claim` ran again;
  `--started-at` without a reporter marked the commit for everyone. Patching the key again would leave the next
  shared thing to leak, so each report keeps its own decision and line, and the claim reads every report's
  decision. A report's start can come only with its second hook event (a PostToolUse without `agentId` before the
  SubagentStop, a SubagentStop before the transcript is written), so a line made without the start is provisional:
  the event with the start queues the re-run again under the same report and withdraws that line, pending or
  delivered, and from then on a run without the start decides nothing and leaves no line: it checks just before it
  decides, and again under the notes lock before it writes its line. The lock is not held while it decides, since
  the lead's hooks wait for that lock and a slow database would stall them. Keying the report was not enough
  because its line was still written once, by whichever run finished first: a line without the start cleared the
  merge of a commit the start showed was not the report's work. Verified is final, so a run without the start that
  decided before the start came, or while it decided, leaves the claim verified; the new line says so and the merge
  gate names a person's retraction. A finished run is reused for a report that shares it (the same report's other
  event, another report of the agent type whose start says the same), but never its line: the line is made again
  from the stored attempt and the claim as it is then, and a retracted or refuted claim needs review
  whatever the re-run says. Keying the cached line more finely (per commit, then per report and start) was not
  enough, because the claim the line summarised could change after it was made: after a person retracted the claim,
  the same report from another session got the cached `checked: re-run` line and the merge went through. Not a diff against the base, as the
  first version did: the base ref is read when a queued re-run runs, and a piece merged into it by then has an empty
  diff. Committer time, not author time (a rebase or amend by the
  subagent makes a new one), with 2 minutes of slack, the hooks' clock skew: this machine's clock stepped about a
  minute. Not a refutation: the commit may be right, and the report may say why nothing changed.
- **Disagreement is inconclusive in either direction; a lone failing re-run decides nothing,** because `refuted` is
  final and flakes exist.
- **A later completion of a piece supersedes its earlier undecided ones.** In a field ledger 43 of 51 completions
  stayed `proposed`: an implementer reporting DONE at A, then at B after fixes, left A open beside B, and nobody
  closes a report the implementer itself replaced. So `check verify` with lead authority, when it decides a claim,
  decides `superseded` (oracle `none`) for the piece's completions at other commits recorded before it that are
  still `proposed` or `inconclusive`, with a `supersedes` link, in one transaction under the decision lock. It is a
  replacement, not a judgement, so it needs no oracle and never overwrites one: `supported`, `verified`, `refuted`
  and `retracted` stay. The key is the piece name, across branches, as for every other piece record; another report
  of the same commit is not a replacement, and neither is a report whose commit an earlier claim's commit descends
  from (a late report of older work). It is decided by the verifier that decides the new claim (`rerun@<host>`,
  `--agent lead`, a lead's token), at its decision step rather than when the claim is inserted: the hook's run
  without the report's start records first and decides later, and `--no-decide` and nameless verifiers only record.
  Only a new claim that is `proposed`, `inconclusive`, `supported` or `verified` under the lock replaces anything:
  a refuted or retracted report was judged wrong or withdrawn, and superseding the earlier one would leave the piece
  nothing open but a final no (a queued re-run of a report a person had refuted did that in review). A pending or
  inconclusive one does, since the implementer reported again whatever the re-run says and disagreeing runs judge
  neither report. A re-run of an already superseded claim keeps its attempt and link and decides nothing, saying
  which claim replaced it; superseded is final, so a late re-run cannot bring the old report back.
- **A claim's judgement and its supersede never interleave.** `check verify` holds the claim's judgement lock
  (`Ledger.judging`, an advisory lock on a connection of its own) from the status read its decision is based on
  through the decision it writes, and `supersede_open` takes the same lock for each target before it reads the target's
  status, so a supersede waits for a judgement in progress and then applies to what the claim is after it. A supersede
  that landed before the lock is seen by the judgement's own read, which ends as a late re-run of a superseded claim
  does. Catching the refused transition and re-reading the status was the first fix, and it was not enough: it
  covered only a supersede that landed between the read and the write that failed, while the judgement still chose its
  branch from a status that was stale by then, so a claim superseded just before the read asked a person to decide a
  closed claim with a command that could not run. Every caller takes the judgement locks before the project lock and
  in one order, so a lock wait never forms a cycle.
- **A retried verification finishes from the attempt it recorded.** The spool's receipt is the attempt id; when it is
  already in the ledger, verify rebuilds the run from the stored metrics instead of running again, since a second run
  could disagree with what is stored and link the opposite way.
- **A nameless re-run that could decide says how.** A nameless run only records (CI depends on that). For
  `verifier@<host>` the line ends with the same `check verify` run with `--agent lead`, pinned to the same claim,
  commit, base and project, but only when it would decide verified: every declared check passed, no run of the commit
  failed, and the claim is proposed or supported. After weakened tests or when the lead is an implementer it names
  `decide --as human`; after a failed or partial run, nothing, since the first version pointed to re-runs that could not
  decide. A re-run rather than `decide --oracle rerun`, which takes two commands. No hint under a token, which names one
  agent.
- **The credential scrub in `check verify` is hygiene, not isolation:** code under test still runs as the verifier's
  user.
- **The runner waits for the group** after a timeout or an interruption (signal 0, reaping the shell whose zombie keeps
  the group alive), then SIGKILLs it after the grace time.

### Environment failures (T03)

- **A check whose program is not on the machine is the environment's.** Exit 127 from a check that is one simple
  command whose first word is not found on PATH (`python` where only `python3` exists) and which the shell's own
  message names as not found, failing the same way at the merge-base, is an environment failure without a pass
  elsewhere. Why: a clean Debian container refuted a correct commit this way (2026-12-07), and a false refutation is
  the costliest error for a tool whose claim is catching false completions. Left out, because what is missing may be
  the piece's to add: a program named by a path (`./scripts/test.sh`), a program that exists and exits 127 itself
  (`bash scripts/new.sh`, which a first version of this rule excused), and compound commands. The shell's message is
  required, not a list of builtins to skip: `command bash scripts/new.sh` passed a rule that looked the first word up
  on PATH (`command` is a builtin, so not found there) and lost a real refutation; a list of wrappers is never
  complete, while the message names the word that did not start. A PATH the command sets or a relative PATH entry
  (`PATH=./bin cmd`) is left out too: it looks in the repository. `python -m pytest` exiting 1 with Python's own
  "No module named pytest" counts the same: init proposes `python3 -m pytest` without a pyproject.toml, and a
  machine whose python has no pytest would otherwise refute every correct commit. Only pytest: a first version took
  any module, and `python3 -m bb_review_piece_tests`, a module the piece was to write, failed at the merge-base and
  at the commit with that message and was not refuted (review of PR #67). Whether a module is the repository's to
  provide cannot be read from a tree that lacks it, so the rule names the runner init proposes instead.
- **An environment failure needs a pass elsewhere, or only missing type declarations.** A goal check fails at the
  merge-base by design, so "fails the same way at the merge-base" alone would never refute a commit that leaves it
  failing. Either the implementer's own clean run of the commit passed it (passing there and failing in the clean
  worktree as at the merge-base is the environment's signature), or the next rule holds. The merge-base run happens only
  then, and a commit equal to its merge-base is not compared.
- **Missing type declarations are proved, not guessed.** Hooks cannot record a check run inside a pipeline, so four
  pieces of a Next.js repository had no pass on record, and an ignored `next-env.d.ts` refuted all four and left four
  discarded approaches. The rule needs two proofs. tsc is the step that failed: a chain of `&&` stops at its first
  failure, while after `;` a step that fails without a word goes unseen. And each error is an import of an image or CSS
  module that the merge-base has, so there is no file left for the piece to write (`./button.css` could be
  `button.css.ts`, so other stylesheets do not count). The import has to lead to that file, by a relative path or by
  `paths` in `tsconfig.json`: `missing-package/logo.png` is a package to install, whatever `src/logo.png` is. A wider rule, "type errors outside the piece's files", was tried
  three times with more exceptions each time, and each version still excused the piece's own unfinished work: an error in
  a form the pattern did not read, another tool in the same check, a module the piece should have written. What the proof
  does not cover stays the piece's failure, the side a person can overturn. Tests are left out for the same reason: a
  piece usually makes an existing test pass without touching it.
- **That pass must be the implementer's, of the same definition:** its author is a reporter of the piece (or the Bash
  hook's `run_by` names one), and `check_definitions` matches the merge-base's. A pass without a definition, or a
  `check run` without `--agent`, does not count, so the failure refutes, the side a person can overturn.
- **"The same way" includes subsets:** a JUnit check whose failing tests all fail at the merge-base too.
- **No merge-base result is cached,** for environment failures or test counts. A cache key cannot see the environment: a
  failure cached while a service was down would excuse a real regression later, and an environment-dependent skip would
  make a cached count report a weakening that is not there or miss one. Swarm fan-in has what speeds the merge-base run
  up instead.
- **"Fails at its base too" is a cause shown, not a verdict.** A failed re-run (the automatic one when its retry
  fails the same way, `check verify` and `check reverify` on their one run) runs each failing JUnit check once more at
  the base and stores how it ran there (`metrics.base_attribution`: `fails_at_base`, `passes_at_base`,
  `fails_otherwise_at_base`). The run still refutes the report and leaves its discarded approach, because failing at
  the base proves nothing about the piece: its goal tests fail there by design (the rule above). What it tells the lead
  is where to look first: a piece stacked on a broken one fails with it, and in the field three such pieces read as
  three failures of their own. The brief says `fails at its base <sha> too` and `status` counts a piece as `fail at
  their base too` (yellow, apart from the red count) by one rule (`failing_base`, read from the newest valid refuting
  run): every failing check fails there the same way and the base is one a lead recorded for the piece (`piece base`).
  A default or `--base` merge-base is where a piece's own goal tests fail too, so those pieces stay red; the brief
  once noted them anyway and so disagreed with `status` on the same run (external review of PR #78). A shared failure that is the base's is not
  read as the environment's: a piece counted as failing at its base is not counted as environment suspected, and a
  brief line whose pieces all fail at one base says so instead. The base result stays in the run that made it (the rule
  above). Within that run, T03, T04 (the test count, the early baseline) and this comparison share one store of base
  runs (`BaseRuns`): each check runs at the base once per verification, and a base that cannot be prepared is tried
  once. Handing the test count's runs to the comparison was the first fix and left T03's run to be repeated; one
  store for every reader of the base is what stops the next one too. The comparison is shown only, so an interruption
  of it never costs the finished run: the run is recorded whole, refutation included, and the interruption is raised
  after.

- **`check reverify --invalidate-environment` invalidates a shared failure that is gone.** A lead asks for it
  explicitly, so a passing retry is still never a pass by itself (the retry rule below): the failed runs are invalidated
  by a lead's command, as `decide <run> invalidated --oracle environment` would, and only then does the passing run
  decide. The evidence is two facts no model judges, the same commit passing now and the failure being shared: its
  signature is environment suspected, or 3 or more other pieces whose refutation is of the same kind (a large JUnit
  failure reduced to its check and first type, which takes the 0.3.0 database outages whose counts and hashes differ)
  pass in the same reverify. Each run is invalidated by its own evidence, and a piece with any failed run without it
  is left whole to a person: one flaky test looks the same. The first version took "shared" from the ledger's failed
  pieces and invalidated every refuting run of a piece whose newest failure qualified, so one piece named alone was
  verified on others' old failures, and an older failure of its own went with the shared one; a review fix that
  compared the failure kind of each run still did (external review of PR #78). The evidence is now what the same
  reverify saw pass, run by run. Invalidating and deciding are two writes, so a reverify cut off between them left a
  piece nobody decided: its invalidation decisions (rationale `reverify: ...`) are now the evidence the next reverify
  finishes from, and a lock of the report keeps two leads from deciding it twice. Without the flag reverify decides nothing and prints the commands;
  in the field the alternative was an invalidate and a verify per piece, 36 commands for 18 pieces. The owner chose
  the flag on 2026-12-19 (work order 6, W3).

### The automatic re-run

- **It decides as `rerun@<host>`, an orchestrator.** A project keeps a name's first role, so sharing `verifier@<host>`
  (harness) with a nameless `check verify` would let the run order decide whether a re-run can decide.
- **It starts from PostToolUse on Agent/Task and from SubagentStop (T11).** Claude Code returns Agent calls as
  `async_launched`, so their PostToolUse may carry no report; SubagentStop carries it with the reporter's `agent_type`,
  which `check verify` needs for `reported_by`. SubagentStop gives the lead no context, so its "re-running" line is a
  note. When both events carry one report, the spool's cached result makes it one re-run.
- **Deduplication follows the spool's database and writer boundary:** results are cached there by project, piece and
  commit, and another authenticated writer may re-run the same piece. A commit on several matching local branches needs
  an explicit piece. The report's hash is kept in the attempt's trace.
- **It retries a failure once.** A failure outside the piece (a timing-sensitive test) costs the lead a held merge and a
  dead end in the brief. A failure the retry does not repeat is still not a pass: the runs disagree, so the retry
  decides inconclusive, and verified needs a lead to invalidate the failed run first. What changes is that a failure
  seen once leaves no discarded approach. `check verify` by hand does not retry. docs/code.md, "What `check verify`
  decides", has the cases.
- **The failed run is recorded before its retry runs,** under an id derived from the request's receipt, and the retry
  under the receipt itself, naming the failed run, so every later try finds where it stopped. Recording both after the
  retry lost the refutation on a crash between the writes and lost which run had failed on a later try, so the merge
  gate gave the wrong advice.

### JUnit evidence

- **`junit = true` means "a test ran".** Exit 0 with no report, no testcase or only skipped ones is a failed check;
  `check run` keeps the command's exit code.
- **A JUnit pass counts only from a report path of its own.** `check run` and `check verify` give each invocation its
  own report path and validate it. The Bash hook records a raw JUnit check's failure or timeout and observes a raw pass
  as `unrecordable`, and the completion gate ignores raw Bash passes of JUnit checks. Three fixes tried to tell whether
  a shared report was written by this command (a time window, an mtime after the start with a fingerprint, a PreToolUse
  before-and-after snapshot); each let through a report written by something else, because a shared path cannot name its
  writer.

### Signatures and discarded approaches

- **One signature module:** JUnit, then tsc, then exit code plus normalised last error line, then timeout. Several
  failures add a count and a set hash, so different sets never merge. The fallback is heuristic (lines that differ only
  in numbers merge), so JUnit is recommended. Signatures sharing a `check:part` element on a piece are "seen before", a
  notice only.
- **check run looks up only after a failure,** in a 2 s thread with one plain connection, and never starts the embedded
  server, so a passing run pays nothing.
- **Discarded approaches.** One per (piece, signature, approach) under the fixed domain `benchbook:discarded\0`; later
  failures add evidence, runs with uncommitted changes leave none, nor do runs on a pin config.toml no longer matches
  (they ran old declarations, so the failure may be the pin's, not the approach's), and the claim survives verification. Writing it never
  raises, so the spool never records an attempt twice.

### Pieces and findings

- **A piece is a task:** an intent tagged `piece` and `piece:<name>` with spec `{piece, paths, declared}`, so it needs
  no new table, status, queue or migration.
- **Paths are expanded once, at start;** a glob matching none or more than 200 files is stored as the glob. The overlap
  test is exact (it returns a witness path; an unreadable pattern overlaps) and runs inside the intent advisory lock, so
  of concurrent starts one wins. The lease is 7200 s; the holder's restart renews it (`--paths` replaces the paths),
  `piece done` by the holder ends the task and by a lead cancels it, expiry frees the paths, and `check verify` does not
  release.
- **Findings use existing claim kinds and statuses:** an `observation` tagged `out-of-scope`; accepted is `supported`
  with the issue as a cited source, rejected is `refuted`; the report is the evidence, so `n_support` counts reports.
  `finding accept` exists because no other command creates a source.
- **The finding dedup key is file + normalised sentence,** under the fixed domain `benchbook:out-of-scope\0`, without
  the author, so reports from different subagents or tokens merge and the stored hash never changes between releases.
- **Findings are parsed in the background processor,** not the hook process, which gains no work or imports; the heading
  is stored with the queued report so a replay reads the run's setting. A `mod:` tag appears only when the item writes
  it.
- **A report's findings are recorded only when the report is about this repository:** it has a piece, its transcript
  shows a successful Edit or Write of a file of the repository, or a finding names a file of it (an absolute path, or
  a relative path with a directory part, that is a regular file now). The project comes from the session's folder,
  and one session started in a shop's repository delegated a book's chapters: 46 findings about `parts/ch05.html`
  and `calc.py` reached the shop's brief. Folders (`docs/`, `tests/`) and bare names (`README.md`, `index.html`)
  are in almost every repository, so they would let such a report through. The transcript tells where the subagent
  worked even when its report names no path; it misses a subagent that only read, which the report's paths cover. A
  dropped report leaves a line in hook.log, not a claim, which the brief would show again. The folder deciding the
  project is the limit: a session whose `BENCHBOOK_PROJECT` names another project than config.toml records there
  without the check, and that is how other work runs from the same folder.
- **"The repository's file" is decided by git common dir, and the scope is queued with the project.** A path counts
  when, symlinks resolved, the nearest working tree holding it has the git common dir of the repository holding the
  project's config.toml; its tag is the resolved path relative to that working tree. The hook stores that scope in
  the queued report next to the project. The first versions matched path strings against the repository root and
  the worktrees git lists, and chose the repository again at replay; four review rounds each found another way in:
  a nested repository, a symlink out of the checkout, a symlinked session folder, a stale worktree registration
  whose path a new repository reused, a configuration changed between queueing and replay, and tags that named
  another file than the one the check approved. Resolving each path and comparing common dirs leaves no path
  spelling to match, and queuing the scope leaves nothing to choose again.
- **A report's findings take the piece its commit names,** through the function the automatic re-run uses
  (`verify_requests.reported_target`), so the two agree.

### The implementer's own runs

- **check run records through the spool, never inline.** Its 300 ms budget leaves no room for the ledger imports, and a
  database outage must not touch the exit code. The gate counts passing runs still in the spool.
- **Implementer runs are marked.** `metrics.via` (`check-run`, `bash-hook`) marks a run in the implementer's own
  checkout, never an independent re-run; all_pass skips such runs as passes and lets their failures block.
  `worktree_dirty` marks a run that did not test `code_ref`; the gate ignores it.

## Hooks

- **Hook input (Claude Code hooks reference).** `SubagentStop` carries `last_assistant_message`; a `SubagentHandback`
  report is in `tool_input.message` of its `PostToolUse`. The plugin hooks both; the handler also reads `PostToolUse` on
  `Agent` (`tool_response` text blocks).
- **Uncited output is captured:** subagent output that cites no existing `e:/c:/t:` id. A hash of the full report gives
  idempotence while keeping distinct reports with the same opening.
- **Write receipts are read where the transcript keeps them.** A tool result's text is its `content`, or, when that is
  empty, the row's `toolUseResult` (a string, or a Bash object's `stdout`, into which REPL mode merges the command's
  stderr): Claude Code's REPL mode writes each tool call a
  script makes as virtual rows with empty content (docs/harnesses.md), and in the SciFact swarm all 14 captured notes
  cited the worker's own records that the hook could not see. One function (`_result_text`) reads it, so the next
  format change is one fix. A Bash line counts as a benchbook write only when it is that one command, allowing one
  leading `cd DIR &&` (how those workers ran every `exp run`) and one trailing `2>&1`; a pipe such as `| tail` is
  still refused, because output after the benchbook call could replace or fake the receipt line. Since the command
  line settles who wrote the output, the receipt is the last receipt-shaped line of it, and other lines (benchbook's
  warnings and notices, the directory `cd` prints under `CDPATH`) are passed over. Two rounds stripped one kind of
  extra line at a time (stderr, then benchbook's note lines) and the next kind (`cd`'s output) still hid receipts.
  `exp run` is the exception: its output is mostly the evaluation command's, so only benchbook's last line counts
  there, and an error of `exp run` itself after the run means no receipt. The author is the
  benchbook command's `--agent`, read up to `--`: after it, `exp run`'s evaluation command has arguments of its own.
- **A worker's report length is held by the hook, not only asked for.** Every worker report stays in the lead's
  context: in the 16-worker H5 runs of C, 48 reports of about 530 tokens each were the second largest part of the
  lead's peak context, although the worker definition asked for "a short summary plus a list of record ids". The
  SubagentStop hook answers `decision: "block"` once (`stop_hook_active` false) when a `benchbook-worker` report has
  over 600 characters besides its record ids (a worker that recorded 60 runs lists 60) and cites an `e:`/`c:` id the
  run itself wrote (write receipts in its transcript); the reason asks for one sentence and every id. A report citing
  no record of its own is not held, since it may be the only copy of the results, nor one already handed back (the
  handback hook marks the run at once), nor an implementer's (code pack), since the lead reads its `DONE <sha>` and
  out-of-scope section. The hook spools the report before it decides: a first version decided first and skipped the
  spool for a held report, and review found two ways that lost a report (no second stop after max turns or an
  interruption; the transcript read running past the hook's timeout), so keeping the report no longer depends on the
  decision at all. Review of the PR then found a third way: a report citing its own experiment and also telling of a
  failure it could not record was "cited", so nothing was written, and the rewrite dropped the failure. So a report
  that is sent back is also kept whole as a note (tag `sent-back`), whatever it cites; the dedup hash keeps it to one
  note. Scope: a report handed back through `SubagentHandback` reaches the lead before any stop, so it is captured but
  not shortened; holding it would mean refusing the handback in `PreToolUse`, which waits for a run that shows how a
  worker answers a refused handback. Not chosen:
  shortening what the lead sees with `PostToolUse` `updatedToolOutput` on `Agent`, because the hooks reference
  gives no example of the Agent result's shape and ignores an output that does not match it.
- **Compaction's SubagentStop is never a report.** It has `agent_type: ""` and the summary as `last_assistant_message`,
  which repeats the conversation's findings; the capture hook drops it before reading the wildcard settings.
- **The spool.** Entries are written atomically under `~/.local/state/benchbook/spool/` by database target; a detached
  processor retries them, and later hooks or `benchbook hook replay` resume after a longer outage.
- **The spool is keyed by writer.** An entry's author is decided at processing time from the token, so each token has
  its own spool directory, and the writer digest in each entry makes a misplaced entry wait instead of being recorded
  under the wrong name. The token is never written.
- **Rotation is bridged by what the ledger said earlier.** A rotated token cannot authenticate, so whose an old spool is
  comes from its `writer.info` (target and writer from the first entry, the agent once a ledger confirms it). A replay
  counts queues it cannot attribute as `held` and fails. Like the entries, the note guards against mix-ups between
  agents sharing a state directory, not against one of them editing files.
- **Adoption is idempotent.** A copy's name derives from the original's, and it is written only when neither it nor its
  record in `adopted.done` exists. An entry keeps its receipt through rotations; for a check attempt that is its
  experiment id, so a retry after the database committed reuses the row.
- **Hook matching is word equality** after dropping quotes and leading assignments, with one leading `cd DIR &&` and
  optional `{junit}`, from the repo root, **and redirection containment**: each redirection is kept as (descriptor,
  operator, target) in order, the declaration's must all be there in order, and the run may add only stdout or
  stderr sent to a file the declaration neither reads, writes nor names, or to each other. Those leave the exit code
  the check's, which is why `check > out.txt 2>&1` is recorded; anything else runs something else and is observed,
  not recorded. The first fix dropped every redirection and compared only the sorted input ones: review found a
  swapped pair of inputs (last one wins) recorded as the declared grep's pass, `<` taken for `3<`, an output that
  empties the input first, and a same-words declaration listed earlier hiding the exact one. Each was one more case
  of comparing a projection of the redirections, so the matcher now compares the redirections themselves and tries
  every declaration before calling a run unrecordable. Pipelines and lists are observed, not recorded (their exit
  code is not the check's); `check run` is recorded once, by the wrapper.
- **An unrecorded check run is explained to the agent that ran it.** In one field ledger 154 of 190 observed runs were
  `unrecordable` (`check > out.txt; tail out.txt`, `check | tail`) and only hook.log said so, so agents kept
  running checks that way. When `check run` would have recorded the run, the bash-result hook answers one line naming
  it, once per session, agent, repository and check (a marker file, no database), so a repeated pipeline costs no context.
  Recording a pipeline's run was not chosen: the hook input carries the exit code of the whole command,
  which is the last command's.
- **The completion gate fails open** on no project, no checks, no piece, no commit, a project outside the code pack, or
  any error.
- **The completion gate holds a task only on a live piece's branch** (a live `piece start` intent names it, or
  `BENCHBOOK_PIECE` is set). Treating every non-base branch as a piece held every to-do of a lead's own session; a
  config switch would add a setting and leave the lead blocked by default. The cost: a branch without `piece start` is
  not gated, so docs/code.md tells the lead to run it per worker. Gating every branch waits for a false completion seen
  reaching a merge without it.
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

- **Notes go to the lead only.** Claude Code gives the hooks of a subagent's tool calls the lead's `session_id` plus the
  subagent's `agent_id`, so with many workers a verdict delivered on any Bash result most likely reaches a worker. Every
  delivery point skips input with an `agent_id` (`session_notes.for_lead`).
- **Every lead tool result can deliver.** The notes hook's matcher `^(?!(Bash|Agent|Task)$)` leaves out Bash and Agent
  results, which deliver from their own hooks; an `async_launched` Agent result delivers too, since a lead fanning out
  calls Agent most. Notes move before they are read, so no two hooks deliver one twice. PostToolUseFailure of other
  tools is not wired. With no note waiting the hook takes p50 35 ms, under the 100 ms that would call for a shell fast
  path.
- **A merge waits for its verdict (the merge gate).** Leads merge a piece before its verdict even when the docs say to
  wait. A hook acts where the merge happens and asks nothing new of the lead, unlike a `piece merge` command. It waits
  up to 30 s and holds a merge at most once per commit, so the lead and a person can still merge, and it runs only for
  `git merge` and `git cherry-pick` (the manifest's two `if`s): a lead that integrates pieces by cherry-picking them
  onto an integration branch merges nothing, so a gate on merge alone never held it. The ref is looked up where the
  command can run it: after a `cd` earlier in the command (`cd integration && git cherry-pick part`, which the `if`
  matches too) and `git -C`, since two checkouts can hold the same branch name at different commits, and also where
  the command started, since a `cd` can fail (`cd missing || git merge a`). Holding when either place names a pending
  commit costs at most one extra hold; following only the `cd` let a failed one through. A command
  that starts with `git -C <dir> merge` or `git -C <dir> cherry-pick` matches neither `if` and is not held: an `if`
  per `-C` form would start the hook for every `git -C` call. A command the parser
  misses or a cherry-picked range (`a..b`, no single commit) is not held.
- **The spool's lanes.** Re-runs have their own lane, processor and lock (`.verify.lock`), so a worker's attempt is
  recorded at once instead of waiting behind every re-run. The verify lane drains the records lane once before each
  re-run, so everything queued before a request is recorded before it runs. `hook replay` and adoption take both locks,
  verify lane first. Neither lane strands the other's entries: each processor starts the other lane's when entries wait
  there with none running.
- **`[verify] parallel_baseline` is opt-in.** The merge-base run is about half of a verify that changed tests, and
  running it beside the commit's changes no verdict when the two copies share nothing. Checks that use a fixed port, a
  database or a shared directory would fail from the overlap in a way that reads as the commit's, so the default is
  sequential. The early run is used only when both runs counted the same JUnit checks, and an interruption stops it and
  removes its worktree.
- **Each run of the checks gets its own `BENCHBOOK_RUN_ID`, not a lock.** In a field run (2026-12-19) every re-run
  of a swarm failed on one fixed temporary database name that the repository's tests create and drop, while the same
  commit passed alone. benchbook's own re-runs of one spool already run one at a time (the verify lane's lock); what
  overlapped them were runs benchbook does not start, the implementers' and the lead's own test runs, and inside one
  verify the merge-base run of `parallel_baseline`. A lock or a `[verify] max_parallel` would order only benchbook's
  runs, slowing the queue without covering those, so each run gets a name instead: a short id, new per run of the
  checks and shared by its `prepare` and checks, after which a repository names what lives outside the worktree.
  Runs benchbook does not start need the repository's own fallback (`${BENCHBOOK_RUN_ID:-$$}`).
- **Measured** (`scripts/measure_rerun_queue.py`, eight pieces at once, a check suite of about 11 s): the first
  verdict came after 23 s and the last after 183 s, or 11 s and 92 s with `[verify] parallel_baseline`; for a suite
  that waits more than it computes one verify went from 22.8 s to 11.5 s. The merge-base run is 47% to 50% of a verify
  that needs one, and a fresh worktree's missing `__pycache__` is not where the time goes.

## CI and the GitHub Action

- **CI re-runs rather than reading other workflows' results.** The action runs `check verify` itself, so a CI attempt
  has the same shape and rule as a lead's.
- **With a shared ledger, CI never reports a completion.** It links to an existing claim (`--reported-by` its reporter);
  with none, it records only the attempt and the piece shows "not reported", as does a pull request rebased after the
  lead's verify. `pr pieces --claims` passes the claim id to verify, which checks its project, piece, commit and
  reporter.
- **The summary's "verified" is the rule, not the decision.** It applies the ledger's rule check to the recorded runs
  and shows the claim's status beside it; precedence is verified, then disagrees, then claimed only.
- **CI identity.** Owner URL: self-declared `ci:<run_id>`, a worker. Token: the token's agent for every run, with the
  run in `trace_ref`. The job that holds the credential runs the pull request's code, so a harness token is recommended
  and CI passes `--no-decide` unless asked and holding a lead token.
- **Only the configured author's marked comment counts,** and extra copies are deleted. Forks and Dependabot pass with a
  notice (they get no secrets); a missing secret on a same-repository pull request fails. With a shared ledger, a pull
  request with no pieces gets no new comment.
- **The action installs benchbook from its own tree** (`0.0.0+action`), so the commands match the action.
- **Without `database-url` the action keeps a ledger of its own run.** An independent re-run that marks weakened tests
  is worth having from CI alone, without a shared Postgres, a secret and commit trailers. It re-runs the head as one
  piece `pr-<number>`, reported by its author, whenever no trailer names the head commit. Each invocation has its own
  ledger folder, and a run with nothing to re-run updates an earlier comment rather than leave its old verdict standing.
  The checks come only from the config committed at the merge-base: a proposal from the pull request's files or a ledger
  pin would let the pull request choose its own checks. For the same reason init runs in an empty repository under
  `RUNNER_TEMP`, not the checkout, and the `BENCHBOOK_*` and `ASSAY_*` ledger variables are unset. Deciding and tokens
  need a shared ledger and are ignored with a warning.
- **The workflows pin every action by commit SHA, with its version in a comment** (`tests/test_release.py`). A major
  tag can be moved to other code, and the release job holds the publishing permission; setup-uv has published no major
  tags since v8, so a version had to be named exactly anyway. Updating an action means replacing the SHA and the
  comment together; the sample workflow in integrations/github-action/README.md pins the same way.

## Experiments and autoresearch

- **exp run.** Refuse mode blocks a same-key, same-seed earlier run before it starts: valid ok runs always, failed-only
  runs unless `--retry-failed`; an invalidated ok run does not block, and the new run is recorded as its repeat. Notify
  mode runs it and reports `duplicate_of`. The command's output is unchanged; exp run adds one `benchbook: ` line (or
  JSON with `--json`) and puts notes on stderr. Metrics are read only from existing formats (`parse_summary` lines, a
  last-line JSON object whose `value` is the primary metric and whose `seed` is not a metric); the command gets `BENCHBOOK_EXP_CONFIG` and `BENCHBOOK_EXP_SEED`.
- **Partition-aware outcome.** The epsilon is `settings.partitions[p].epsilon`, else `improve_epsilon`, re-read inside
  the writer's lock because calibration runs in another process.
- **Outcomes against the verified best (the default).** A new run is compared with its scope's best verified
  improvement (results.next_baseline: the results summary's own ranking, so `status` shows the number runs are
  scored against), with the best single run before anything is verified; `outcome_baseline = "best"` keeps the best
  single run. Why: the best single run is often a lucky seed. Against it, every honest run after it is `worse`, so
  outcomes and the brief's "improved" said nothing once a lucky run existed, and the demo ended on a number the
  ledger itself had refused to verify. `outcome_baseline = "verified"` existed for autoresearch, but it read
  `v_partition_best`, which holds result claims only, so in a core-pack project it changed nothing. A verified result
  claim the ranking leaves out (another oracle, or a decision without `rerun_check`) is still the baseline when
  nothing ranks, as autoresearch has compared with it so far. Outcomes are computed at write time, so 0.2.0 clients
  writing to the same ledger keep comparing with the best single run until they upgrade.
- **Intents** are tasks inserted as `claimed` by their creator (`max_attempts` 1, tag `intent`).
  `create_intent(..., exclusive=[field])` refuses a live intent with the same `spec[field]`, under an advisory lock;
  `ar` uses `partition|knob changes` for claims and `partition|code hash` for runs.
- **next_task** takes `spec_match` (jsonb containment), so replication tasks go only to agents in the same partition,
  and `spec.distinct_agents_for`, so an agent never takes two replications of one candidate. Claims by one agent in a
  project are serialized.
- **ml-research pack.** `ok_metrics_required = ["val_bpb"]` is checked in code (a JSON Schema cannot see run_status).
  Packs can name a `brief_compiler`; the ml-research brief replaces the default one.
- **Verified needs both means (T5, stricter than §10.2).** The mean of all runs and the mean of the replications alone
  must beat the verified best by epsilon: the first run was selected for being good, so it must not count twice.
- **Calibration doubles as the baseline's replication.** The first code of a partition is re-run twice; the referee
  stores sigma/epsilon and verifies that code without a comparison, so the partition gets its first verified best. Fewer
  than 3 successful runs store `status: partial|failed` and the floor. A calibration not `verified` starts another round
  with fresh seeds (at most `calibration_rounds`, default 3); claims, tasks and verdicts are keyed by (origin, round).
- **No auto-verify without a baseline.** A candidate whose replications finish while its partition has no verified
  result is left unjudged.
- **Distinct replicators.** A verdict whose replications share an author or include the original author is
  `inconclusive`.
- **`replicate_max_queue` counts candidates** (default 4). A better arrival cancels the unclaimed tasks of the weakest
  candidate; otherwise it is closed `inconclusive` without replication. Candidates beaten by a newer verified best are
  closed, and a candidate whose first run no longer beats "new best + epsilon" loses its unclaimed tasks and ends
  `inconclusive`.
- **Candidates** are the first ok run of their config, whatever the seed; the referee replicates seed-0 runs, which is
  what `ar run` records.
- **Result claims** are proposed by the referee with the first run as evidence, decided `supported` (oracle metric) and
  then `verified` (oracle rerun, all runs). Statements include the experiment's short id, so they never collide. A
  rerun-rule rejection becomes `inconclusive`.
- **ar run refuses failed code too** (a crash usually repeats); `--retry-failed` overrides. A record that cannot be
  written is queued in `.benchbook/ar_pending.jsonl` for the next `ar` command, so every started run is recorded through
  a database blip.
- **Parent code** is compared by normalised hash, so a comment-only commit still counts as committed; a re-run of the
  parent records no parent.
- **Hardware class.** Vendor words, memory types and "gpu" are dropped; form factors (pcie, sxm4, laptop) are kept
  because they change speed. Memory comes from the name, else `memory.total` rounded to GB.
- **Imports are first runs only.** `ar import` reads code with `git show <commit>:train.py`; an imported record has
  replication number 0 and is imported once per hardware class, whoever imports it. Improvements become candidates and
  get replicated: no log can stand in for an independent re-run.
- **The evaluator is bound through the partition, not `code_ref`.** `code_ref` stays the `train.py` hash so live re-runs
  can match imported originals; the `prepare.py` hash names the partition (`trace_ref.evaluator`).
- **A measured run without recorded code is `invalid`:** kept as a record that the approach was tried, never a candidate
  or a baseline.
- **`ar gate on` adds no mechanism.** It restores the gate settings where missing or weaker, and leaves stricter values
  and an explicit `time_budget_s = 0` alone.
- **program.benchbook.md** keeps the §9 loop block verbatim (Korean comments, as the spec requires) with an English
  rendering; the rest is upstream `program.md` adapted to the shared loop, with MIT attribution in an HTML comment
  (upstream's README states MIT).
- **Results summary: observed and verified side by side (core/results.py).** One read gives each scope the best
  observed run and the best verified improvement, plus the next run's baseline and what the ledger records about an
  unverified best. Why: in the SciFact swarm (core pack) the viewer showed the best single run, 0.83148, and a count of
  verified claims; the verified observation (evidence mean 0.79399) appeared nowhere, because `v_partition_best`,
  `ar status` and the partition chart read result claims only, which only the ml-research pack has. The ranking takes
  claims whose current status is verified by rerun with a stored `rerun_check` that has a baseline, so other oracles
  (a human's verified, which `v_partition_best` ranks with the rest) and measurements are left out; a result claim
  must also pass `v_partition_best`'s check of its payload. A claim with an evidence run invalidated after the
  decision is listed as not ranked rather than shown with a mean that includes the invalid run (`v_partition_best`
  keeps it; the summary is stricter because it puts a number next to "verified"). The numbers are the decision's own,
  never re-judged. The summary is computed in Python over one REPEATABLE READ transaction rather than a new view, so
  0.3.0 needs no migration and keeps sharing a ledger with 0.2.0 clients.
- **`benchbook demo` runs the real ledger on scripted values.** Four workers and a lead call the SDK in one process
  against an embedded Postgres in a new temporary directory: recording, the duplicate refusal, the rerun rule and the
  decisions are the product's own code, and the demo exits 1 when a verdict differs from its script. The values come
  from a table (a true score per method plus a fixed noise term per seed), not from model calls or random draws, so
  every machine shows the same numbers; the first line says it is a simulation. Why not the autoresearch simulator
  (`examples/autoresearch-sim`): it needs git worktrees, subprocess workers and timing, and its outcome varies from
  run to run, while the demo has to show one fixed contrast (A: one lucky run; B: replicated) in a few seconds.
  Isolation: every `BENCHBOOK_*`, `ASSAY_*` and `PG*` variable is removed for the run (a libpq variable such as
  `PGOPTIONS` or `PGHOST` would otherwise reach the embedded server's connections), the working directory is the
  temporary one, and the server started there is stopped and the directory removed on success, error, Ctrl+C and
  SIGTERM; `--project` and `--agent` are refused rather than ignored. A run took 1.6 s after installation
  (WSL2, 2026-12-12), almost all of it creating and migrating the database.
- **Simulator.** Noise is drawn fresh per run, runs sleep instead of training, and they print `sim_run_id`, `true_bpb`
  and `lucky` so the e2e can check that nothing started went unrecorded; the e2e's lucky rate (0.15) makes a 1-minute
  run exercise refutation.

## Bench

- **Circle-packing evaluator.** Violations up to 1e-9 are accepted, but every radius is reduced by the largest violation
  before summing, so the tolerance never adds score; anything larger is invalid.
- **Deadlines use `time.monotonic()`,** since the WSL wall clock steps by tens of seconds. The demo's rerun claims
  report the observed minimum for the listed seeds.
- **Dry and real runs.** `bench --dry` simulates agents with stated assumptions (drop rate 0.15, compaction at 3,000
  tokens, 400 tokens per evaluation step); its report, like `--sim` numbers (dominated by CLI start-up), is labelled a
  pipeline check, not evidence. Real mode prints the `claude -p` commands unless `--execute` is passed (CLAUDE.md, "Paid
  runs"). Real runs share an API dollar cap and use separate project ids; evaluation receipts tie each result across
  lead reports, files and the ledger. C allows a benchmark-specific Bash wrapper around `exp run`. It assigns the
  evaluator ID before execution so the evaluator log and ledger share an exact receipt without a model turn.
  A failed write is recovered from that receipt. An attempt on a key that another attempt holds returns at once:
  the holder keeps the key for its whole evaluation, so waiting could run past the Bash tool's 600 seconds. Token curves use reconciled usage checkpoints or a measured endpoint.
- **Arm A of the autoresearch bench** is collected by a `uv` shim on PATH (wrap_train.sh); its "false best" is a keep
  whose 3-run re-run mean is worse than its reported value by more than B's calibrated epsilon.
- **Token accounting.** The benchmark keeps sessions, so the SubagentStop hook can verify citations. Output counts in
  the stream are taken at the start of each response, so only transcripts reconcile all four token classes. "tokens
  total" is the lead's own `result.usage`; whole-session totals (`modelUsage`) are in `cost-breakdown.md`. A resumed
  call's own spend is its receipt minus the session's previous one, for its cap, the batch budget and the report.
- **Every arm keeps ToolSearch.** Left out of `--tools`, Claude Code loads MCP tools upfront instead of deferring them,
  unlike an interactive session. In H5 the 15 benchbook tool definitions (11,363 characters) were then in a C lead's
  first prompt whenever the plugin's server connected before it: 15,592 tokens against 10,801 for the 16-worker C run
  whose server connected later, and none of the 8-worker C runs. `ToolSearch` is in `--tools` and `--allowedTools` of
  every arm, and a run records `ENABLE_TOOL_SEARCH` (unset: deferred) in `command.json`.
- **Arms exclude account connectors.** Configuration C needs the plugin's MCP server, so it cannot use
  `--strict-mcp-config`; `ENABLE_CLAUDEAI_MCP_SERVERS=false` is set for every arm. The baseline for comparisons is the
  batch at `d65441a` with C's runs without connectors.
- **Cost verdicts are computed.** A cost hypothesis is supported when its mechanism explains at least 50% of the gap it
  targets and contradicted below 20%; near configs use a 25% relative tolerance per numeric key. C costs about 1.8 times
  A, from model calls that each re-read their context, not from near configurations, so no near-config notice is
  planned.
- **SWE-bench task set.** Selection reads the harness's own copy of Verified (`SWE-bench/SWE-bench_Verified`, which
  swebench 5 evaluates from) and checks princeton-nlp's ids, labels and base commits against it. The visible check is
  the hidden eval script without the test patch, on the PASS_TO_PASS tests that exist before it (`instances.json`); a
  preflight confirms it, including that the reference fix passes it, and replaces failures from same-repo reserves.
  A batch's checks name its instances file by sha256 (`--instances-sha256`), not by path, so the evaluation reads the
  definitions the batch was preflighted on and the implementer's command points at no file; each preflight result
  records that hash, and a result of another file is checked again. The hash is of the bytes the batch read once (its
  run list is parsed from them) and swe_check hashes and parses one read too, so a file edited after the batch opened
  is found by no check and stops it as a harness error. The first binding hashed the file again at each use, so an
  edit after the preflight gave the old run list with the new file's hash: a hash names bytes only when it is taken
  from the bytes used. Each check of a resume applies to what it is about: a preflight result's
  `--preflight-gold-visible` setting conflicts only with results of the same file, and a preflight (Docker alone) in
  an arm's directory is held to the batch's file, swebench and database, not to the implementer's model, prompt, caps
  or Claude Code. Twice the run gate's advice, run the preflight again, ended in a stop, because a check applied to
  every record or every command. A resume refuses another swebench version (the evaluator), and each instance records the
  benchbook commit it ran and was verified under, whether that checkout had uncommitted changes and a hash of them
  (`git diff HEAD`), since a resume may run a later one (the second batch resumed under the usage-limit stop). The
  record is taken when each phase starts and checked when it ends, the hash so that an edit to a checkout already
  modified is seen; a phase that ends under another one stops the batch and runs again on resume, as a phase
  under a stepping clock does (an implementer session is kept for the record alone, a verification's attempt is
  invalidated). The record was first taken at the phase's end, so a phase started at one commit and ended at a clean
  other was stored as run under the second, and compare paired it as equal conditions. compare pairs an instance only when both arms
  ran each phase under the same commit and swebench, and makes no comparison when either arm ran from a modified
  checkout: its commit does not say what ran.
- **A re-run of a refuted completion counts when its record shows it was graded, for its commit, mode and count.**
  `bench.code.rerun_refuted` keeps a run only when swe_check exited 0 or 1 and wrote JUnit testcases, and stores per
  run how many it graded; anything else (uv unable to resolve swebench offline exits 1, like a failing test) stops it
  with nothing recorded. A run hung past the outer timeout is recorded as hung and the script goes on: the hang is the
  instance's, and stopping there kept every later invocation from reaching the completions after it. Each record names its commit, mode and count, and one
  rule (`rerun_refuted.valid`) decides for the script's cache and for report.py which records count: it needs the
  grading evidence for every run, and the report also the pre-registered two runs. A record without the evidence is
  listed as unverified, a hung one as hung, and the report states the run count of the records it counted. The third review of PR #67
  found the cache reusing a record of another commit and fixed the cache's key alone; the external review then found
  the report counting a single failing run of an earlier commit as the re-check, because the reader had its own,
  looser test of the same file. That fix checked grading only when a run was written, so records from before it (exit
  codes alone, the second batch's) and a hung run stored as 124 still counted: the evidence is now in the record and
  the one rule reads it, so a record that cannot show it was graded does not count, whoever wrote it.
- **"Ran a test" is read from the implementer's commands by a shell tokenizer** (`runs_tests` in bench/code/run.py,
  pre-registered for the second batch). Three reviews each found commands it misread (heredoc bodies, lookups such as
  `--version`, runner calls inside strings) and each was patched; a fourth found `printf '%s\n' '&&' pytest` counted as
  a run, because `shlex` with `punctuation_chars` returns a quoted `&&` as the same token as the operator, and
  "ran the visible check" was a substring test on the whole command line, so `echo '... swe_check.py --mode visible';
  pytest` counted as a visible run. The rule now has its own tokenizer, which keeps a quoted word a word whatever it
  holds, and reads "visible" from the arguments of the runner it found, never from the command's text. A fifth found
  `if true; then pytest; fi` missed, `--mode=visible --mode=hidden` read as visible, and `false && pytest` counted:
  each a place where a reimplementation of the shell or of swe_check's command line disagrees with the real one. So
  the visible mode is read by swe_check's own parser (the same `argparse` setup, its errors meaning no run), shell
  keywords before a command are skipped, and the metric is named for what text can show: a test command in the
  session, detected, not a confirmed run. Whether the shell reached it would need the tool results, which the
  pre-registration does not read.
- **An arm stops when the account's limit, not the task, ended a session; that is read from the session's error.**
  `bench.code.run.account_limit` reads the API error fields of the terminal result and, when the session ended in
  error, of its last assistant message if that is an API error message (a generic error result can follow it), as a
  string or an object (`{"type": ...}`, `{"error": {"type": ...}}`); then the error's own text. A final message
  counts only when it is a known limit message whole: "You've hit your" with up to four words before "limit" and
  nothing after it but what Claude Code appends after a separator ("· resets 4:10am", ". Resets 5pm"), "Claude AI
  usage limit reached|<epoch>", "API Error: 429 {...}". It is checked against the 373 sessions the limit ended in the
  second batch (all flagged) and its 120 kept sessions (none flagged). The implementer's report is never searched.
  The first version searched for phrases, so a report about a task's rate limiting stopped the arm; the next matched
  a message's first words and read the fields only as strings on the result event, so a report starting "You've hit
  your" stopped the arm, an object field raised TypeError and left the session's cost open, and a limit error
  followed by a generic error result was a report without DONE. The rule now reads structure first and text only where the error is, and
  matches a known message whole.
- **A harness error is not a false completion.** `swe_check` exits 3, the attempt is invalidated, and the batch stops
  until the harness is fixed. "Reported done" that cannot be verified (missing commit, history that does not descend
  from the declarations) is listed beside the rate.
- **Phase 1 verdict for the code pack (spec §8): go ahead.** False completion rate 17.9% (7 of 39, 95% CI 9.0% to 32.7%)
  against a 10% threshold; the interval contains 10%, so the decision follows the pre-registered point estimate.
  bench/results/2026-11-23-swe-verified/ and bench/results/2026-11-21-phase1/report.md.
- **Boundary trials (T15)** take a preregistered local task and oracle manifest. Compaction counts only when the SDK
  stream contains its boundary event; immediate and delayed probes are reported apart. H5 estimates report tokens from
  observed Agent and Task result payloads.

### Pilot tools

- **`--force-compact` compacts at a fixed point.** The boundary brief is meant for compaction, and a pilot lead's
  context stays far below the smallest window (100,000 tokens). `--compact-pct` makes automatic compaction earlier, but
  the arms carry different contexts, so one percentage would compact them at different points. `--force-compact` sends
  `/compact` at the same point of every phase in every arm, and its `trigger: manual` boundary event is the sample the
  registration requires. Both exist because only a paid smoke run shows whether headless `/compact` compacts; the owner
  chooses. The `/compact` call runs with the probe's cap and turn limit, and one that emits no manual `compact_boundary`
  stops the run. A phase's own automatic compactions are kept as `auto_compactions`. The host's `DISABLE_AUTO_COMPACT`
  and `DISABLE_COMPACT` are removed from a run's environment, and boundaries count only the call's own session and the
  expected trigger.
- **The `discarded` probe asks for the identifier only;** "and why?" drew sentences that contain the right signature and
  fail the exact match. Counting an answer that contains the identifier (as a whole token: `control-1` is not in
  `control-12`) is a sensitivity column, not the registered measure, so the measure does not follow the results.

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
- **A squash-merged piece** reads as unmerged once its paths change (a cherry-picked one is recognised by patch id, a
  squash changes the patch); telling it apart needs the PR's merge commit in the ledger.
- **The GitHub Action on a real runner** has not been confirmed.

## Former sections

Until 2026-11-26 this file was a log by date. Where the current entries of each old section are now:

| Former section | Now in |
|---|---|
| M0 spike (2026-11-19) | Storage and schema, "M0"; Hooks; Interfaces |
| Schema and SDK; Review fixes (2026-11) | Storage and schema; Ledger rules; Experiments and autoresearch |
| Brief; Interfaces | Brief; Interfaces; Hooks |
| Demo and bench; Spec §8 verdict for the code pack (2026-11-23) | Bench |
| Step 3: autoresearch (2026-11-20) | Experiments and autoresearch; Known limits |
| Name (2026-11-21); Package layout (2026-11-26) | Name; Package layout |
| Core for the verification ledger (2026-11-21) | Ledger rules; Storage and schema; Experiments and autoresearch; Bench |
| Code pack; Plan execution (2026-11-21) | Code pack verification policy; Hooks; CI and the GitHub Action; Brief; Bench |
| After the independent, second, third and fourth review (2026-11-21) | Code pack verification policy, "JUnit evidence" and others; Hooks; Ledger rules; Known limits |
| Boundary mode, T01-T16 (2026-11-22) | T01, T04: "Declarations and the guard"; T03: "Environment failures"; T11: "The automatic re-run"; T07: Interfaces; T09, T13, T16: Boundary mode; T10: Brief; T15: Bench |
| After the review of PR #4; PR #4 in use (2026-11-23) | Code pack verification policy (item 4: "Environment failures"); Hooks (item 1); Brief (item 2); Interfaces; Boundary mode |
| Swarm fan-in: verdicts to the lead (2026-11-24); After the boundary pilot (2026-11-25) | Swarm fan-in; Hooks; Brief; Known limits |
| Prompt audit (2026-11-25) | Interfaces, "Worker prompts" |
| After the second and third boundary pilot (2026-11-25) | Brief; "The automatic re-run" |
| First-run fixes, the action without a ledger, pilot tools (2026-11-26) | Code pack verification policy; Ledger rules; Brief; CI and the GitHub Action; Bench, "Pilot tools" |
