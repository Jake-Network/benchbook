# The code pack

benchbook's `code` pack is for coding work that a lead splits into pieces and hands to implementer agents. It
measures the gap between *reported done* and *done*: when an implementer says a piece is complete at a commit, the
lead re-runs the declared checks on that commit in a clean worktree and records the report and the re-run as a pair.
Over many pieces that gives the **false completion rate**: the share of reported completions whose independent
re-run failed. Implementers' instructions do not change; the lead adds one line to its integration step.

The code pack's pages: this one (setting up, the lead's line, what verifies a completion, the numbers),
[re-runs and what they record](code-verify.md), [the lead's plan](code-plan.md),
[pieces and path occupancy](code-pieces.md), [the brief and record coverage](code-brief.md), [out-of-scope findings](code-findings.md) and
[CI evidence](code-ci.md).

## Set up

```bash
benchbook init                    # in a git repository, no --metric: the code pack, with the checks it finds proposed
benchbook init --pack code        # same as --pack code --metric checks_passed --direction max
```

The pack's defaults set `partition_key = "piece"` (best results and outcomes per piece) and `worker_intents = true`
(implementers can start their own pieces, [Path occupancy](code-pieces.md#path-occupancy)).

`benchbook init` proposes the checks it finds (a `Makefile`, `pyproject.toml`, `package.json`, `go.mod`,
`Cargo.toml`, or a Python repository's test files) and writes them to `.benchbook/config.toml` when you confirm
(`--yes` writes without asking). It adds guard paths for the language (the test files and test-runner config it
finds; always `.benchbook/config.toml`) and `base` from `origin/HEAD`, else a local `main` or `master`. When it
proposes no unit check (no test files, a pytest config pytest cannot read, `addopts` that leave out every test file)
it says why. Points to know:

- A Makefile's `test` and `lint` targets come first, as `make test` and `make lint`. `make test` writes no JUnit
  report: for failing test names and the test count, write the unit check as a pytest command yourself.
- A pytest check without a runner (no `uv.lock` or `poetry.lock`) names `python`, or `python3` when only that is
  on PATH. A check that cannot start fails with exit 127, which the re-run reports as an environment failure.
- In a Node repository the tracked lockfile names the package manager of the checks and of `[verify] prepare`
  ([the worktree](code-verify.md#the-verification-worktree)).
- For a Next.js repository whose type check needs an untracked `next-env.d.ts`, init prints a `prepare` for you to
  add: `npm ci && CI=1 npx next typegen && git checkout -q -- tsconfig.json` (`next build` before Next.js 15.5). Keep `CI=1` and the `git checkout`, or
  Next.js changes `tsconfig.json` and a commit broken there passes. Set the variables `next.config` needs, or list
  their env file in `copy`.

init adds `.benchbook/` to `.git/info/exclude` and pins the checks in the ledger
([Checks pinned in the ledger](code-verify.md#checks-pinned-in-the-ledger)), so nothing needs committing. For the team
mode (CI as the verifier) commit the config to the branch the pieces start from with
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
900, at most 86400). Keys other than `cmd`, `junit` and `timeout` are errors.

With `junit = true`, exit code 0 is a pass only when the JUnit file holds at least one testcase that ran and none
that failed or erred; otherwise the check fails with `exit 0, no JUnit report` or `exit 0, no tests ran`. This
catches a run that ended early or selected nothing. `check verify` and `check run` both apply it. A check without
`junit` is judged by its exit code only.

Guard globs match the whole repository-relative path: `*`, `?` and `[...]` stay inside one path segment, a `**`
segment spans any number (`**/conftest.py` matches at any depth, the root included). Without `[guard] paths` the
guard is `tests/**`, `**/conftest.py` and `.benchbook/config.toml`.

## The lead's line

With the Claude Code hook plugin, a coding agent reports its commit with a final `DONE <sha>` line, a
`commit: <sha>` or `커밋: <sha>` line, or a single unambiguous full SHA. The piece comes from the commit's
`Benchbook-Piece:` trailer, the report's `piece:` line, the `piece:` line of the prompt the subagent was launched
with, or a unique local branch at that commit, in that order. An `approach: <name>` line names the approach the
re-run's attempt records. The processor runs the declared checks in a clean worktree and sends the result to the lead
after its next tool result. A completion that needs human review says so in the note.

### In a swarm

- With several pieces, the lead writes them down once with `benchbook plan add` before the first launch;
  `benchbook plan` then says which can start, need it or can be merged ([The lead's plan](code-plan.md)).
- Before launching each worker, the lead runs `benchbook piece start <branch> --paths ...` for it. That occupies the
  paths and turns the completion gate on for the branch ([Path occupancy](code-pieces.md#path-occupancy)). With a
  plan, give the branch the planned piece's name: bases and pinned checks are looked up by it. Tell each
  worker its branch, and to end its report with `DONE <full sha>`.
- Each `DONE` queues one re-run; re-runs run one at a time and verdicts arrive one per re-run. Merge the first pieces
  without waiting for every verdict (`[verify] parallel_baseline` shortens re-runs that need a merge-base run, see
  [The verification worktree](code-verify.md#the-verification-worktree)).
- Merge a piece after its verdict line (`re-run passed`, `tests not weakened`, `checked: re-run`), not after its
  report. With the Claude Code plugin a lead's `git merge` or `git cherry-pick` of a reported commit waits for the
  verdict (docs/claude-code.md, "the merge gate").

In the integration step, for each piece an implementer reported done:

```bash
benchbook --agent lead check verify <piece> <commit> --reported-by <implementer>
```

Options:

- `--base REF`: default the piece's recorded base, else `[guard] base`, else `origin/main`
  ([Stacked pieces](code-verify.md#stacked-pieces)).
- `--checks a,b`: a subset of the declared checks; the attempt is partial and never verifies the completion.
- `--claim ID`: the completion claim the re-run is evidence for (as `pr pieces --claims` prints it); its reporter
  is the implementer, so `--reported-by` may be left out.
- `--report-file F` (the implementer's report), `--trace-ref JSON` (a JSON object or `@file`, stored as the
  attempt's `trace_ref`), `--no-decide` (record only, even with lead authority).

It prints one row per check and exits 0 only when every check passed; `--json` gives one JSON object. What it does:

1. Finds the merge-base of the base and the commit. Changed files that match the guard globs are `guard_files`;
   `checks_changed` says whether the commit's `[checks]` table differs from the merge-base's.
2. Runs the checks **declared at the merge-base** in a detached worktree of the commit, so a commit that rewrites a
   check's command still gets the merge-base's. The checks run without the ledger's credentials (`BENCHBOOK_TOKEN`,
   `BENCHBOOK_DATABASE_URL`, `PGPASSWORD` and the like); `check run` runs in the implementer's own environment.
3. Records the completion claim (`proposed`, see [What is recorded](code-verify.md#what-is-recorded)), the attempt in
   the verifier's name, and a `supports` or `refutes` link from the attempt to the claim.
4. Decides, only with lead authority ([What `check verify` decides](#what-check-verify-decides)).

The verifier is `--agent`, `BENCHBOOK_AGENT` or the token's agent, else `verifier@<host>` (harness role, so it records
and does not decide). It must differ from `--reported-by`. The hook's automatic re-run of a `DONE <sha>` runs as
`rerun@<host>` (orchestrator role), or as the token's agent under `BENCHBOOK_TOKEN`. Verifying the same commit again
is recorded as a repeat with `duplicate_of`, linked to the same claim.

### Fast checks for individual pieces

To re-run only a module's tests for its piece (say `tests/media/`, with `tests/integration/` left to the PR's CI),
pin the module's check set on the piece before the implementer starts:

```bash
benchbook init --pack code --yes
benchbook --agent lead piece start media --base main --paths 'media/**' \
  --check 'unit-media=python -m pytest -q tests/media --junitxml={junit}'
git switch -c media main
# Implement and commit the change, then report DONE <full SHA>.
```

For a piece already started, run
`benchbook --agent lead check pin media --check 'unit-media=python -m pytest -q tests/media --junitxml={junit}'`
before work begins. The automatic re-run uses the pin, or the lead runs it directly:

```bash
benchbook --agent lead check verify media "$reported_sha" --reported-by impl-media
```

A passing run of the whole pin can verify the piece; check changes, test weakening and independence are still
evaluated. In team mode, commit the module's checks as `[checks]` on a lead-maintained base and start the piece from
it (`piece start media --base media-base`); declarations committed at the merge-base take precedence over a pin
([Checks pinned in the ledger](code-verify.md#checks-pinned-in-the-ledger)).

```toml
[checks.unit-media]
cmd = "python -m pytest -q tests/media --junitxml={junit}"
junit = true
```

## Verified completion

`verified` for a completion means exactly this: **the declared checks passed in an independent re-run** of the
reported commit, by an agent other than the one that implemented it, with no test weakened and no check changed,
and no finished attempt of that piece at that commit failed.

It does not mean the code is correct or that the checks test what the piece promised; that is up to whoever declares
them. A commit that weakened a test ([Added tests and weakened tests](code-verify.md#added-tests-and-weakened-tests))
or changed `[checks]` needs a person's judgement, however green its re-run; a commit that only adds tests does not.
So does a commit that is no new work of the report: an empty commit, or one committed before the reporting agent's
run started.

### The policy

The code pack's `pack.toml` declares it:

```toml
[verify]
rule = "all_pass"
min_runs = 1      # passing independent re-runs needed
min_authors = 2   # distinct agents needed, counting the implementer: the implementer and one other
```

`benchbook decide <claim> verified --oracle rerun --evidence <attempts>` on a completion is accepted only when all of
these hold; otherwise it is refused with the reason, and a person can decide with `--oracle human`:

- every evidence id is a valid attempt with `run_status = "ok"` of the claim's piece at its commit;
- at least `min_runs` of them are full passing runs of every declared check by agents other than the implementer,
  with `guard_weakened` and `checks_changed` both `false`;
- no valid finished attempt of that piece at that commit, by anyone, failed a check, weakened a test or changed
  `[checks]`, and the commit is not marked as no new work of its reports. A lead who finds a run was broken
  invalidates it (`benchbook decide <attempt> invalidated --oracle environment ...`) and it stops counting;
- the deciding agent is not the implementer, whatever the oracle.

The `human` oracle stays open for everything else, such as a commit that changed a test on purpose. Other packs
keep the replication rule ([concepts.md](concepts.md)). Claim status is the latest decision (`v_claim_status`): a
claim goes `proposed -> supported -> verified`, and `refuted` is final.

### Reuse a CI re-run

When CI records an independent `check verify --no-decide` attempt in the shared ledger (the GitHub Action does by
default, [CI evidence and the PR summary](code-ci.md#ci-evidence-and-the-pr-summary)), the lead can cite it after
checking with `benchbook --json get "$attempt"` that:

- the attempt and completion name the same piece and full commit SHA, and its `guard_base_sha`, check definitions
  (or `checks_pin_id` and `checks_sha256` for a pin) are the intended ones;
- it is valid, every declared check passed, `guard_weakened` and `checks_changed` are false, and its author and
  `trace_ref` match the trusted CI run (a PR badge alone does not establish this);
- the piece's other attempts at that commit pass the policy above.

If any of that cannot be established, run `check verify` again. For a claim still `proposed`, record `supported`
first:

```bash
benchbook --agent lead decide "$claim" supported --oracle rerun --evidence "$attempt" \
  --rationale "Independent CI ran and passed this piece's complete declared checks"
benchbook --agent lead decide "$claim" verified --oracle rerun --evidence "$attempt" \
  --rationale "CI provenance, commit, base and check definitions confirmed"
```

### Who the implementer is

The *reporter* of a completion claim is the agent in `payload.reported_by` when the claim's author has the
orchestrator, human or harness role (it records a report for someone else), and otherwise the author itself.

The implementers of a completion are its author, the agent in `payload.reported_by` (only that agent when the author
has one of those roles), and the reporter of every other completion claim of the same piece and commit. A claim can
add a name to the set and never remove one, so an agent cannot drop itself out by having a lead or CI record the
piece again.

Attempts by an implementer never count as independent, and an implementer cannot decide the completion. Neither
does a run recorded from the implementer's checkout (`check run` or the Bash hook), whoever its author is, though its
failure still blocks the commit. A run with `worktree_dirty` true is no attempt of the commit at all.

### What `check verify` decides

With lead authority (orchestrator or human role: `--agent lead`, or a lead's token), `check verify` decides after
recording, with one of three outcomes:

1. **verified**: the policy accepts the re-run (checked first with `Ledger.check_rerun`, which writes nothing), and
   verify writes `supported` and `verified` (oracle `rerun`).
2. **inconclusive**: an earlier valid finished attempt of the piece at the commit disagrees with the re-run, in either
   direction. The evidence holds both.
3. **No decision, a person decides**: the commit weakened a test or changed `[checks]`. The output names the changed
   files and the `benchbook decide ... --oracle human` line to run.

Otherwise nothing is decided and the output says why: a check failed with no earlier pass to disagree (the refutes
link records it; the implementer reports a fixed commit), the claim is already `verified`, or the policy refused.
Without lead authority verify records the claim, attempt and link and decides nothing; a lead can decide later.

With lead authority verify also **supersedes** the piece's earlier undecided completions: each completion of the same
piece at another commit, recorded before this one and still `proposed` or `inconclusive`, gets the decision
`superseded` and a `supersedes` link from the new claim. It is a replacement, not a judgement: a decided completion
is never superseded, nor is one at a commit that descends from the new one. The decision line and `--json`
(`superseded`) name them. A later re-run of a superseded completion is recorded and decides nothing.

The automatic re-run of a subagent's report (`benchbook hook agent-result`) decides as `rerun@<host>` (orchestrator
role) or as the token's agent. When it passed and decided nothing, its line says why after `checked: none`, for
example `checked: none (recorded by a worker agent; a lead decides)`. Each report gets its own verdict line, and the
merge gate reads the line of the commit's latest report.

The automatic re-run retries a failure once when every declared check ran, one failed, nothing guarded was weakened
and `[checks]` did not change. A retry that passes decides **inconclusive** (the runs disagree); one that fails the same
way leaves the discarded approach; one that fails differently leaves no dead end. A passing retry that ran fewer tests
needs a person's review. `check verify` run by hand does not retry.

A lead who finds a failure is not the piece's (a flaky test, the machine) invalidates the failed run, with oracle
`environment` when the run's environment spoiled it and `human` otherwise, and runs `check verify` again:

```bash
benchbook --agent lead decide e:<failed run> invalidated --oracle human --rationale "flaky socket test, not the piece"
benchbook --agent lead check verify <piece> <sha> --reported-by <worker>
```

`--json` adds `decision` (`verified`, `inconclusive` or null), `decision_reason`, `needs_person`, `evidence`,
`decisions` and `superseded`. The exit code still says only whether every check passed.

### Local mode and tokens

In local mode (the owner's database URL) an agent's name is whatever a process says, so independence catches honest
mistakes, not forgery: an implementer could report as `impl` and re-run as `impl-2`.

With per-agent tokens ([multi-machine.md](multi-machine.md)) every row carries the agent whose token wrote it. A
worker token records only in its own name and decides nothing, so the independent re-run is the lead's or a CI
agent's. Under a token, `check verify` proposes the claim in the verifier's name with `--reported-by` in
`payload.reported_by` ([Who the implementer is](#who-the-implementer-is)).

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

- `completions`: reported completions (one claim per piece, commit and reporter). `rerun`: those with at least one
  finished re-run linked (a full pass or a failure; a partial pass is not linked). `false_completions`: those with
  a re-run in which a check failed. The rate is over `rerun`; invalidated attempts do not count.
- `touched_guard` and `changed_checks`: completions whose commit changed a guarded path, or the `[checks]` table.
  These read `v_leaderboard`, so they need the pack's defaults (metric `checks_passed`, partition by piece) and count
  up to 50 verifications per piece.

```bash
benchbook sql "$(cat false-completion.sql)"
```
