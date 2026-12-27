# Coding work: the brief and record coverage

Part of [the code pack](code.md).

## The brief

`benchbook status` counts each piece at its latest active reported commit, open out-of-scope findings, pending
and dead reports, and recent hook failures. A piece whose newest refuting re-run failed with a signature the brief
groups as environment suspected (section 4) is `environment suspected` (fix the service, then
`benchbook check reverify`), not `rerun failed`. One that fails the same way at the base a lead recorded for it
(`piece base`; [code-verify.md](code-verify.md#a-failure-its-base-has-too)) is `fail at their base too`: fix the
piece below it first. If recording needs attention, the brief leads with the reason and the `benchbook hook replay`
command. `--json` gives the same counts.

`benchbook serve` (http://127.0.0.1:7466) shows the same counts and open findings, then each piece with its latest
report and the latest re-run of that report's commit: pass, fail or error, checks passed, and the failure signature.
Failed re-runs come first (`rerun failed` in red, `fail at their base too` and `environment suspected` in
yellow). The statusline names the same counts, each left out at 0: `benchbook: verified 3/8, 1 rerun failed, 4
environment suspected, open findings 2`.

In a code project `benchbook brief` (MCP `benchbook_brief`) is the code pack's; other harnesses load the same
brief when a session starts ([harnesses.md](harnesses.md)). Narrowed to a module:

```bash
benchbook brief --tags mod:media                     # comma separated; --budget N (default 2000 tokens)
benchbook brief --tags mod:media,file:src/app/modules/media/
benchbook brief --here                               # what this branch changed: file:<dir>/ tags and piece:<branch>
```

A project with a [plan](code-plan.md) has its open pieces first, what needs the lead at the top, whatever the scope; a
worker's brief leaves them out. Then it shows, in this order:

1. **Last verified commit per piece**, with how it was checked (`checked: re-run`, `checked: person`, ...;
   pack.toml `[brief.labels]`).
2. **Re-run, not decided**: per piece, the newest completion a re-run supported or refuted that nobody decided, with
   why: `passed, needs review (tests weakened: ...)` (a person decides, see
   [the guard](code-verify.md#added-tests-and-weakened-tests)), `failed (<checks>)`, `runs disagree
   (inconclusive)` or `passed, not decided`.
3. **Reported done, not re-run**: completions still `proposed` with no evidence, each `checked: none`. A report is
   not a check. After an [environment failure](code-verify.md#environment-failures) the line reads
   `re-run error 20h ago: <why>` (usually fix `[verify]`) until a later `check verify` of the commit judges
   the checks it left unjudged.
4. **Discarded approaches, do not repeat** (**Failed re-runs by signature** while no line names an approach): each
   failed claim with its approach, piece, signature, first attempt and number of failed attempts. A failure
   signature shared by 3 or more pieces is one line, listed first, ending `→ benchbook check reverify` when it
   reads `environment suspected` (every failing check timed out, or failed JUnit tests with no assertion error).
   Such a failure is more likely the environment's than each approach's. A line whose runs all fail the same way at
   the piece's recorded base ends `· fails at its base <sha> too` instead. Dead ends recorded with
   `benchbook discard` are never grouped.
5. **Open out-of-scope findings**: [findings](code-findings.md#out-of-scope-findings) still `proposed` or
   `inconclusive`, matched by tag or `file:` prefix; most reported first, with the project's total when the scope
   has fewer (`(2 of 41 in scope, 78 in project)`). Each line names its source (`[<piece>]`, `[lead]` or
   `[no piece]`) and its age; with `--here`, `· file changed since (N commits)` means it may be fixed or stale.
6. **Occupied paths**: live pieces ([path occupancy](code-pieces.md#path-occupancy)) with their holder, time left,
   tags and paths.

Sections 2 and 3 list completions reported or re-run in the last 3 days, a piece's newest report only; older ones
are one line at the end with the `benchbook search` command that lists them. Nothing closes a merged piece's
completion unless a person decides it or the piece is reported done again. With `--here`, a passed and undecided
completion at a commit merged into HEAD is counted (`(N merged without a decision)`) rather than listed; failed,
weakened and never re-run ones stay listed. A later completion of a piece supersedes the earlier ones when a re-run
with lead authority records it ([What `check verify` decides](code.md#what-check-verify-decides)).

The footer names `benchbook get <id>` for one record's details (at most 400 tokens).

**Changed since the check.** With `--here` (and from the boundary hooks) each line ends with a mark comparing it
with the checkout's HEAD. Without a checkout (`--tags`, MCP) there are no marks.

| mark | when |
| --- | --- |
| `· applies at HEAD` | the piece's paths are unchanged between its commit and HEAD |
| `· changed since (N commits)` | N commits since the piece's commit changed its paths |
| `· commit not in this checkout` | this checkout lacks the commit |
| `· merged (cherry-pick)` | HEAD has each of the commit's patches under other commits (`git cherry`, whitespace kept); `, changed since (N commits)` may follow |
| `· not merged into this branch` | the commit exists but HEAD's history lacks at least one of its patches |
| `· test changed since` | a discarded approach's failing test file changed since it failed; the line moves to the end of its section (`· test changed since for 1 of 3 claims` when only some of a group's claims) |

The paths compared are the files the piece's own commits changed since the merge-base, else the paths its newest
task occupies. A squash-merged piece reads `applies at HEAD` while its paths match. Git calls are time-limited and
nothing is stored: the same ledger at the same HEAD gives the same text.

**Scope.**

- A tag matches records that carry it exactly (`mod:media`, `piece:x`); a `file:<prefix>` tag matches by prefix
  the `file:` tags of findings and the paths pieces occupy or changed. Several tags give the union; no `--tags`
  covers the whole project. Findings are matched by their own tags only, as in the
  [query](code-findings.md#reading-open-findings).
- `--here` uses the directories the current branch changed since its merge-base with the base ref (as
  `check verify` picks it), plus working-tree changes, at most 20 as `file:` tags, plus `piece:<branch>` and every
  piece with a completion merged into HEAD (`+ N pieces merged into HEAD`). On the base branch itself the brief
  covers the whole project. The boundary hooks use the same scope.

**Budget.** At most 8 items per section (pack.toml `[brief]`); then items are dropped from the last section upwards
until the brief fits `--budget`, and each section says how many it left out (`(+3 more: benchbook piece list)`).
Header and footer always stay; a budget too small for them is an error. A character limit (`max_chars`, 6,000 in
the boundary hooks) trims the same way. Each brief is logged in `brief_log`.

Other packs refuse `--tags`; their briefs are unchanged.

## Reads that changed a plan

**Looking an id up.** Every brief line carries an id; `benchbook get <id>` prints that record in at most 400 tokens
(`--json` for all of it). Each lookup appends a line to `lookups.jsonl` in the state directory: an id a brief
carried that was then looked up is the cheapest sign that the brief was read.

A read that changed a plan is counted as a claim id cited by a plan document, using the claims and `brief_log`
(one row per brief compiled, not what it showed). The count, for one plan document:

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

`<plan written>` is the plan's commit time (`git log -1 --format=%cI -- plan.md`). The last column counts cited
claims of the kinds the brief shows that existed before the plan. Summed over a delegate run it is the number the
stop rule reads: after five delegate runs with none, drop signatures and the brief, and keep verification.

It is an upper bound on citations that came from the brief (the id may have come from `search`, `get` or a PR
summary) and a lower bound on reads that mattered (a read that changed a plan without its id being written down is
not counted).

## Record coverage

The share of declared check runs that reached the ledger (target 95%): ledger attempts over the runs the
Claude Code hook observed.

- **Denominator.** Every Bash call the hook matches to a declared check appends a line to `observed.jsonl` in the
  spool directory (`benchbook doctor` prints the path on its `hook failures` line), with `project`, `check`,
  `kind` (`direct`, `wrapped` or `unrecordable`, with a `reason`) and `harness`.
- **Numerator.** The attempts with `via` `bash-hook` or `check-run` in the ledger.

```bash
grep -c '"project": "my-project"' "$SPOOL/observed.jsonl"          # observed runs
grep '"project": "my-project"' "$SPOOL/observed.jsonl" | grep -c '"kind": "unrecordable"'
benchbook sql "SELECT metrics ->> 'via' AS via, count(*) AS attempts FROM v_leaderboard WHERE metrics ->> 'via' IN ('bash-hook', 'check-run') AND created_at >= '<since>' GROUP BY 1 ORDER BY 1"
```

Coverage is the sum of `attempts` over the observed count, both from the same start (`<since>`). Keep the window to
the measured run (`check run` outside Claude Code adds attempts no hook observed); `v_leaderboard` keeps finished
attempts only, at most 50 per piece; and the observation file is local to the machine whose hooks wrote it.
