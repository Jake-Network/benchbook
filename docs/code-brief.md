# Coding work: the brief and record coverage

Part of [the code pack](code.md).

## The brief

`benchbook status` counts each piece at its latest active reported commit, open out-of-scope findings, pending
and dead reports, and recent hook failures. Run in a checkout, it says how many pieces whose re-run decided nothing
are merged passes, by the rule the brief folds them by below (`2 re-run not decided (1 merged into HEAD)`;
`rerun_undecided_merged` in `--json`). A piece whose newest refuting re-run failed
with a signature the brief groups as environment suspected (section 4) is `environment suspected`
(`rerun_environment`, with `benchbook check reverify` to run once the service is back), not `rerun failed`
(`rerun_mismatch`), unless a run supports it too (runs that disagree, such as a retry that
passed, stay a mismatch); the viewer shows it on its own card, not in red. A piece whose newest refuting re-run fails
the same way at the base a lead recorded for it (`piece base`; [code-verify.md](code-verify.md#a-failure-its-base-has-too))
is `fail at their base too` (`rerun_base`), also on its own card and not in red: fix the piece below it first. If recording needs attention, the brief leads with the reason and
the `benchbook hook replay` command. The spool and the cached `benchbook statusline` refer to the selected
database and writer.

`benchbook serve` (http://127.0.0.1:7466) shows the same piece counts and open findings, then each piece with its
latest report and the latest re-run of that report's commit (check verify or the hook's re-run; the implementer's own
run in a clean checkout, marked as such, when there is none; never a run with uncommitted changes, which tested
something else): pass, fail or error, checks passed, and the failure signature. Failed re-runs come first (`rerun failed` in red, then `fail at their base too` and `environment suspected` in yellow,
their cards too). The statusline names the same counts: `benchbook: verified 3/8, 1 rerun failed, 4 environment
suspected, open findings 2`, each left out at 0, as in `status`. A check
run is pass, fail or error on every page of a code project's viewer, never an experiment's outcome, and the viewer
has no lineage, knob or GPU-time pages for it.

In a code project `benchbook brief` (MCP `benchbook_brief`) is the code pack's
(`benchbook.packs.code.brief:compile_brief`, `brief_compiler` in pack.toml); other harnesses load the same brief
when a session starts ([harnesses.md](harnesses.md)). Narrowed to a module:

```bash
benchbook brief --tags mod:media                     # comma separated; --budget N (default 2000 tokens)
benchbook brief --tags mod:media,file:src/app/modules/media/
benchbook brief --here                               # what this branch changed: file:<dir>/ tags and piece:<branch>
```

It shows, in this order:

1. **Last verified commit per piece**: the newest `verified` completion of each piece in scope, with how it was
   checked (`checked: re-run`, `checked: person`, ...; the oracle of its last decision named by pack.toml
   `[brief.labels]`).
2. **Re-run, not decided** (only when there is one): for each piece the newest completion reported or re-run in the
   last 3 days that a re-run supported or refuted and nobody decided, unless a later completion of the piece is verified;
   most recently re-run first. An older commit re-run yesterday is shown when the piece's newer one was last touched 8
   days ago. Each line says why: `passed, needs review (tests weakened: <file> (<reason>))`, `(fewer tests in <check>)` or `([checks]
   changed)` (a person decides, see [the guard](code-verify.md#added-tests-and-weakened-tests)), `failed (<checks>)`, `runs disagree
   (inconclusive)`, or `passed, not decided` (the run did not count, such as a worker's own run).
3. **Reported done, not re-run**: completions still `proposed` with no supporting and no refuting evidence, newest
   first, each `checked: none`. A report is not a check; this section keeps the two apart. When a re-run ended in an
   [environment failure](code-verify.md#environment-failures), which links nothing to the completion, the line says
   `re-run error 20h ago: <why>` instead: what to fix is usually `[verify]`. The error stays until each check it left
   unjudged (every requested check when the preparation failed, else the failing ones) has a result in a later
   `check verify` of the commit, in one run or several, under the same definition (`metrics.check_definitions`), or
   until one later run finishes every check it declares, whatever their definitions. A pass of another check (`--checks
   lint`), the implementer's own runs and other experiments of the piece leave it.
4. **Discarded approaches, do not repeat** (titled **Failed re-runs by signature** while no line it shows names an
   approach; a grouped line names none, and a line the budget leaves out is not shown): the claims above for the pieces in scope, each with its approach, piece,
   signature, first attempt and number of failed attempts; most recently failed first. A failure signature that
   discarded approaches of 3 or more different pieces share is one line instead, before the others whatever its age
   (a test changed since for all its claims still sends it to the end), with its newest claim's id: `- c:1a2b3c4d same failure on 14 pieces, environment suspected: <signature> · pc-docs,
   agent-decision-api, console-ask-markdown (+11) · 14 claims, ×15, last 2h ago → benchbook check reverify` (the
   command that re-runs them once the service is back, on lines that read `environment suspected`). Such a failure is more likely the
   environment's (a service that was down) than each approach's. A dead end recorded with `benchbook discard` is never
   grouped. A JUnit failure with 10 or more other failing tests, all of one exception type (`... +N more, all
   OperationalError #hash`), is grouped by its check and that type, whatever the count and tests, unless that type is an
   assertion's (`AssertionError`, `failed`, `...Failure`), and the line adds `(+N signatures of the same
   error)`. A failure whose tests failed with several types, or recorded before the signature named one, keeps its
   exact text; when 3 or more pieces share that exact text, hash included, its first test's type stands for the part
   (the same set of tests failing the same way on pieces that changed different things). A shared failure reads `environment suspected` only when every failing check of it timed out or failed
   JUnit tests whose types are all known and none an assertion's; any other (an assertion, an exit code and a hash of the
   last line, tsc errors, tests of several types) is still one line, without it, and `benchbook status` counts it as a
   mismatch. A line, or a single failure's line, whose runs all fail the same way at one base a lead recorded for the
   piece ends `· fails at its base <sha> too` instead of reading `environment suspected` (`· N of M claims fail at their base too` when only some do);
   the "Re-run, not decided" line of such a piece ends the same way. The section's counts are lines: a grouped failure counts once (of the 200 newest claims read; older ones
   count a line each).
5. **Open out-of-scope findings**: [findings](code-findings.md#out-of-scope-findings) still `proposed` or `inconclusive`, matched by
   tag or by `file:` prefix; most reported first. A scoped brief whose count differs from the project's also gives
   the project's, the number `benchbook status` shows: `(2 of 41 in scope, 78 in project)`. Each line starts with where the finding came from:
   `- c:1a2b3c4d [w5-review-fix] "<text>" (<files>)` names the piece that reported it, `[lead]` a `benchbook finding
   add` without a piece, `[no piece]` a report the hook recorded without one. Claims are append-only, so the tags and
   payload are those of the first report: a later report of the same finding by another piece does not change it.
   The line ends with the finding's age and, with `--here`, `· file changed since (N commits)` when N commits of HEAD
   dated 5 minutes or more after the finding changed its first three `file:` paths: it may be fixed, or stale.
6. **Occupied paths**: live pieces ([path occupancy](code-pieces.md#path-occupancy)) with their holder, time left, tags and paths.

Sections 2 and 3 list completions reported or re-run in the last 3 days. Older ones are one line at the end of the
section, `(N older than 3 days: benchbook search --kind completion --status proposed,inconclusive --limit 200)`
(`--status proposed` in section 3): nothing closes a merged piece's completion unless a person decides it or the
piece is reported done again. With `--here` a line whose commit HEAD has says so (`· merged into HEAD`, or
`· merged (cherry-pick)` as below). In section 2 a completion whose re-run passed and decided nothing (runs linked to
it support it and none refutes it), at a commit merged into HEAD, is not listed: `(N merged without a decision)` at the end of the section counts
those, and `{total}` leaves them out. Merged means reached HEAD by a merge commit (in HEAD's history, off its
first-parent line) or by cherry-pick. A failed or weakened commit in HEAD still needs a person, a commit on HEAD's own
first-parent line is the branch's work (workers committing on the lead's branch, the piece's worktree; a fast-forward
merge reads the same), and a completion never re-run may be a stuck spool, so those stay listed, as does every line
when git does not give HEAD's first-parent line. Past the lines the section shows only HEAD's history is read, so there a pick is
not counted. A piece merged by squash or with review fixes has another patch in HEAD than the reported one, and its
line has no mark. A later completion of the piece supersedes the earlier ones still `proposed`
or `inconclusive` when a re-run with lead authority records it ([What `check verify` decides](code.md#what-check-verify-decides)),
so sections 2 and 3 hold a piece's newest report, not every report it went through.

The footer names `benchbook get <id>` for one record's details (at most 400 tokens).

**Changed since the check.** With `--here` (and from the boundary hooks) the brief compares each line with the
checkout's HEAD and ends it with a mark:

| mark | when |
| --- | --- |
| `· applies at HEAD` | the piece's paths are unchanged between its commit and HEAD |
| `· changed since (N commits)` | N commits since the piece's commit changed its paths |
| `· commit not in this checkout` | this checkout lacks the commit |
| `· merged (cherry-pick)` | the commit is not in HEAD's history, but HEAD has each of its own commits (merge-base to the commit, merges left out) under another commit with the same patch id, as `git cherry HEAD <commit>` compares them, and with the same patch once whitespace is kept (`git patch-id --verbatim`: `value = "a b"` and `value = "ab"` differ); `, changed since (N commits)` follows when N commits after HEAD's copy changed its paths |
| `· not merged into this branch` | the commit exists but is not in HEAD's history, and HEAD lacks at least one of its patches (a piece's branch read from the base, or the lead's branch before the merge) |
| `· test changed since` | a discarded approach whose failing test file (the signature before `::`) changed since the commit it failed at; the line moves to the end of its section. A grouped failure is judged claim by claim: when the test changed for all of them it is marked so and moves; when only for some, it keeps its place and reads `· test changed since for 1 of 3 claims` |

The paths compared (`git diff --quiet <commit> HEAD -- <paths>`) are the files the piece's own commits changed since
the merge-base (`payload.files`, recorded by `check verify` when there are at most 200: a merge commit counts with
the files it changed itself, and a commit merged in from another piece is left out when it is that piece's reported
commit, carries its trailer or has its check runs, and nothing ties it to this piece), else those the piece's newest
task occupies, else the directories its completion recorded. A squash-merged piece reads `applies at HEAD` while
its paths match. Only the lines shown are compared, each git call has 2 seconds, the patch comparisons of one brief
share 2 seconds of their own git time (after that a verified line not in HEAD's history reads `not merged into this
branch` and an undecided one has no mark), and nothing is stored: the same ledger at the same
HEAD gives the same text. Without a checkout (`--tags`, MCP) the brief shows no marks.

**Scope.**

- A tag matches records that carry it exactly (`mod:media`, `piece:x`); a `file:<prefix>` tag matches by prefix
  the `file:` tags of findings and the paths pieces occupy. With several tags the sections hold the union; without
  `--tags` the brief covers the whole project.
- A piece is in scope when one of its tasks (`piece start`, any status) carries a matching tag or occupies a
  matching path. Discarded approaches and verified commits are found through their piece (a discarded approach also
  through its own `mod:` tags), and also carry the directories their commit changed (`payload.paths` and
  `file:<dir>/` tags, at most 20), so a piece never started with `piece start` is found by path. Findings are
  matched by their own tags only, as in the [query](code-findings.md#reading-open-findings).
- `--here` computes the scope from the checkout: the directories the current branch changed since its merge-base
  with the base ref (as `check verify` picks it: the base recorded for the piece named like the branch, else `[guard]
  base`, else `origin/main`) plus the working tree's changes and untracked files, the
  deepest lifted to their parent until at most 20 remain, as `file:` tags. An untracked file at the root of the
  repository counts only when a tracked file has its suffix (`tool.py` next to tracked `.py` files does, a dropped
  `notes.docx` or `bundle.zip` does not); one in a directory always counts. The scope adds `piece:<branch>`. It then adds
  `piece:<piece>` for every piece with a completion at a commit in HEAD's last 5,000 commits, and the Scope line ends
  `+ N pieces merged into HEAD`, so on an integration branch the records of the pieces merged into it belong to it.
  On the base branch itself the scope is empty and the brief covers the whole project. The boundary hooks use the
  same scope.

**Budget.** At most 8 items per section (pack.toml `[brief]`), each line cut to a fixed length; then items are
dropped from the last section upwards until the brief fits `--budget` (with the same 5% slack as the default brief),
and each section says how many it left out (`(+3 more: benchbook piece list)`). Header and footer always stay; a
budget too small for them is an error. A character limit (`max_chars`, 6,000 in the boundary hooks) is applied the
same way: whichever limit is reached first trims. Each brief is logged in `brief_log`.

`--pack` is not an option: the project's pack already chooses the compiler. Other packs refuse `--tags` rather than
ignore it; their briefs are unchanged.

## Reads that changed a plan

**Looking an id up.** Every brief line carries an id; `benchbook get <id>` prints that record in at most 400 tokens:
its kind and id, status and how it was checked (`checked: re-run`, `person`, `none`; pack.toml `[brief.labels]`),
its statement or signature and the payload keys that matter, up to five links each way and the last three decisions,
with what was cut counted ("… 45 more (--json)"). `--json` prints the whole record. Each lookup appends one line to
`lookups.jsonl` in the state directory (time, project, id): an id a brief carried that was then looked up is the
cheapest sign that the brief was read.

A read that changed a plan is counted as a claim id cited by a plan document. Two things are recorded:
the claims themselves (with their ids, tags and times) and `brief_log` (one row per brief compiled: project, agent,
task, tokens and time; not what it showed). The count, for one plan document:

```bash
ids=$(grep -oE '\bc:[0-9a-f]{8}\b' plan.md | sort -u | sed "s/.*/('&')/" | paste -sd, -)
benchbook sql "WITH cited(ref) AS (VALUES $ids) ..."     # the statement below, with $ids in VALUES
```

```sql
WITH cited(ref) AS (VALUES ('c:1a2b3c4d'), ('c:5e6f7a8b')),
found AS (
  SELECT c.ref, s.id, s.kind, s.tags, s.status, s.created_at
  FROM cited c LEFT JOIN v_claim_status s ON left(s.id::text, 8) = substr(c.ref, 3)
)
SELECT count(DISTINCT ref) AS cited,
       count(DISTINCT id) AS in_ledger,
       count(DISTINCT id) FILTER (WHERE 'discarded' = ANY(tags)) AS discarded_approaches,
       count(DISTINCT id) FILTER (WHERE 'out-of-scope' = ANY(tags)) AS findings,
       count(DISTINCT id) FILTER (WHERE kind = 'completion' AND status = 'verified') AS verified_commits,
       count(DISTINCT id) FILTER (WHERE ('discarded' = ANY(tags) OR 'out-of-scope' = ANY(tags)
                                         OR (kind = 'completion' AND status = 'verified'))
                                        AND created_at < '<plan written>') AS reads_that_changed_the_plan
FROM found
```

`<plan written>` is when the plan was written (its commit time, `git log -1 --format=%cI -- plan.md`). The last
column counts the cited claims of the kinds the brief shows that existed before the plan. Summed over the plans of a
delegate run it is the number the stop rule reads: after five delegate runs with none, drop signatures and the
brief, and keep verification.

What it can tell: that a plan names a discarded approach, an open finding or a verified commit by its id, and that
the claim was in the ledger before the plan was written. What it cannot: that the id came from a brief rather than
`benchbook search`, `get` or a PR summary (`brief_log` says a brief was compiled, not what it contained, and
`benchbook sql` cannot read it: `Ledger.sql_internal` can); that the citation changed the plan rather than confirmed
it; a read that changed a plan without its id being written down; a plan kept outside files. It counts an upper
bound on citations that came from the brief, and a lower bound on reads that mattered.

## Record coverage

The share of declared check runs that reached the ledger (target 95%): ledger attempts over the runs the
Claude Code hook observed.

- **Denominator.** Every Bash call the hook matches to a declared check appends one line to `observed.jsonl` in the
  spool directory of the database target and writer (`~/.local/state/benchbook/spool/<key>/`; `benchbook doctor`
  prints the path on its `hook failures` line). A line has `ts`, `project`, `piece`, `check`, `kind`,
  `exit_code`, `reason`, `session_id`, `tool_use_id` and `harness` (`claude-code`, `codex`, `cursor`, `gemini`,
  `opencode` or `pi`; docs/harnesses.md; Cursor's lines add `harness_version`). `kind` is `direct`, `wrapped` or
  `unrecordable`, with the `reason` of an unrecordable run (docs/claude-code.md, "`benchbook hook bash-result`").
- **Numerator.** The attempts with `via` `bash-hook` or `check-run` in the ledger.

```bash
grep -c '"project": "my-project"' "$SPOOL/observed.jsonl"          # observed runs
grep '"project": "my-project"' "$SPOOL/observed.jsonl" | grep -c '"kind": "unrecordable"'
benchbook sql "SELECT metrics ->> 'via' AS via, count(*) AS attempts FROM v_leaderboard WHERE metrics ->> 'via' IN ('bash-hook', 'check-run') AND created_at >= '<since>' GROUP BY 1 ORDER BY 1"
```

Coverage is the sum of `attempts` over the observed count, both from the same start (`<since>`: the first
observation of the delegate run measured). Read it with three limits in mind: `check run` used outside Claude Code
adds attempts no hook observed, so keep the window to the measured run; `v_leaderboard` keeps finished attempts
only (an interrupted run is observed but not counted) and at most 50 per piece; and the observation file is local
to the machine whose hooks wrote it.
