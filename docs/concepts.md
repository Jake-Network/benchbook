# Concepts

benchbook is a Postgres ledger for agent swarms. Workers write what they did (experiments, check runs, completions,
findings) to the ledger the moment it ends and hand back record ids. The lead reads the ledger, not the workers'
messages: a brief within a token budget, one record by id, anything else by read-only SQL. Your runtime runs the
agents; benchbook keeps the record.

## How the ledger works

```
 worker-1 ─┐  report, check run, record_experiment (+ claims with evidence)
 worker-2 ─┼──────────────────────────────►  Postgres ledger  (append-only)
 worker-3 ─┘                                       │  SQL: re-runs, dedup, replicates, failures
                                                   ▼
 lead  ◄── brief (budgeted: verified, only reported, discarded, open findings) + ids
   └──► decide: supported / refuted / verified (non-LLM oracle + evidence only)
```

Every check run and evaluation is a row the moment it ends; a hook captures subagent output that cites no record.
Failed approaches reach the brief with their failure signature. Agents propose claims; the lead, a hook or a person
verifies them with a non-LLM oracle and evidence ids.

Triggers keep the records append-only. That protects against mistakes, not against a hostile agent holding the
owner's URL ([Honest limits](#honest-limits)).

Without Claude Code, the CLI and the [Python SDK](sdk.md) do the same:

```bash
export BENCHBOOK_AGENT=worker-1                                                     # who is writing
benchbook exp tried  --config '{"lr": 3e-4, "warmup": 500}'                         # before running
benchbook exp record --config '{"lr": 3e-4, "warmup": 500}' --metrics '{"val_loss": 2.91}' --seed 0
benchbook brief
```

## Two modes, one ledger

A project's pack decides its mode. Both write the same records.

**Experiment swarms** (packs `core` and `ml-research`; `benchbook init --metric ...`). An attempt is an experiment:
a config, a code_ref and a seed, with its metrics. A result is `verified` once replicated runs by other agents still
beat the baseline ([Claim lifecycle](#claim-lifecycle)). [autoresearch](autoresearch.md) uses `ml-research`.

**Coding swarms** (pack `code`; `benchbook init` without `--metric`). The work is split into pieces; an attempt is a
commit of a piece judged by the declared checks ([code.md](code.md)). Code work maps onto the same records:

| in coding work | record |
|---|---|
| a piece | a task tagged `intent`, `piece` and `piece:<name>`; its spec holds the paths it occupies |
| a check run | an experiment: config `{"piece", "checks"}`, code_ref the commit, metrics `checks_passed`, `checks_total`; the piece is the partition |
| a worker's `DONE <sha>` | a `completion` claim `<piece> is complete at <sha12>`, tagged `piece:` and `commit:` |
| verifying it | a decision `verified`, oracle `rerun`, rule `all_pass` |
| pinned checks | a `note` claim tagged `checks-pin` |
| a discarded approach / an out-of-scope finding | an `observation` claim tagged `discarded` / `out-of-scope` |
| a subagent report that cites no record | a `note` claim tagged `auto-captured` |

## Records

| record | meaning | written by |
|---|---|---|
| project | a goal, a primary metric and its direction (code: `checks_passed`, per piece), a pack | a human or the lead (`benchbook init`) |
| agent | a contributor: worker, orchestrator, human or harness | registered on first use |
| task | a unit of work, held by one agent at a time through a lease | lead creates, worker claims |
| experiment | what was tried (config, code_ref, seed) and what happened (metrics, outcome, notes), failures included | workers, scripts |
| claim | a statement that can be supported or refuted; kinds come from the pack: `hypothesis`, `observation`, `conclusion`, `note` (`core`), plus `result`, `calibration` (`ml-research`); `completion`, `observation`, `note` (`code`) | anyone proposes |
| link | supports, refutes, derived_from, depends_on, supersedes, replicates, cites | anyone |
| decision | a status change of a claim, or the invalidation of an experiment, with oracle and evidence | lead or human only |
| source | external evidence: a URL, file or paper page | anyone |

A claim's status is never stored: it is the latest decision, or `proposed` if there is none.

## Claim lifecycle

```
proposed ──► supported ──► verified ──► superseded / retracted
   │            │
   ├──► refuted ├──► refuted
   ├──► inconclusive (──► supported / refuted)
   └──► superseded / retracted
```

`verified` requires a non-LLM oracle (`metric`, `rerun`, `pytest`, `lean`, `human`) and at least one evidence id.
`llm_judge` can only support a claim.

The default `rerun` rule (`[verify] rule = "replication"` in pack.toml) needs successful runs of the original
configuration and code with at least three distinct seeds and a run by another agent (`rerun_min_seeds`,
`rerun_min_authors`). For an improvement claim, the mean of all evidence and the mean of the other agents' runs must
both beat the baseline by epsilon. The baseline is the runs the lead names (`decide --baseline e:…,e:…`, one other
configuration in the same partition; name them when the claim says what it beats), else a numeric
`payload.baseline`, else the best earlier configuration in the partition with enough seeds (or the best single run
when none has). A claim stating a reproduced value sets `payload.measurement: true` and a `payload.mean` that must
match the evidence mean. `benchbook get` and the viewer show what a verified claim was compared with.

The code pack uses `rule = "all_pass"`: a completion is verified by passing, clean re-runs of its piece at its commit
by agents other than its implementer ([code.md](code.md#verified-completion)).

An experiment's only status change is `invalidated` (an evaluator bug, or oracle `environment` for a spoiled
measurement). Invalidated runs leave best, outcomes, "already tried" and the brief, and can be measured again
([below](#duplicates-and-replicates)). Claims resting on them are flagged `evidence_invalidated` for a lead to decide.

## Outcomes

The server sets each experiment's outcome when it is recorded, against its scope's baseline: the best verified
improvement ([Observed and verified results](#observed-and-verified-results)), or the best valid run while nothing is
verified (`settings set outcome_baseline best` always uses the best valid run). Outcomes: `improved` (beyond
`improve_epsilon`), `no_change`, `worse`, `failed` (run_status not ok) or `unscored` (no primary metric). Authors
cannot set it.

## Partitions

To keep results apart by a config key, set `partition_key` (`benchbook init --partition-key split`, or
`benchbook settings set partition_key split --as lead`) and record the key in each config, for example
`{"retriever": "bm25", "split": "holdout"}`. Best values, outcomes, the leaderboard, duplicate checks and rerun
baselines are then computed per partition, so a holdout run is compared with holdout runs only.
`settings.partitions.<value>.epsilon` sets a partition's own epsilon. Changing `partition_key` later re-splits the
views; outcomes already recorded keep their value.

## Observed and verified results

`benchbook status` (and the viewer and `benchbook demo`) shows two numbers per scope (a partition, or the whole
project):

- **Best observed**: the best value of one valid successful run. One run can be lucky.
- **Best verified improvement**: the best evidence mean among claims `verified` by oracle `rerun` that beat a
  baseline and whose evidence and baseline runs are still valid, with its independent mean, baseline, epsilon and
  decision. Verified claims left out of this ranking are listed with the reason.

When they differ, the summary says what the ledger records about the best observed configuration (its latest
decision, an undecided claim, or no claim) and the value the next run is compared with ([Outcomes](#outcomes)).

Select runs without a partition with `--partition '(none)'`; a literal value `(none)` is `--partition '\(none)'`
(a value starting with a backslash gets one more). The JSON status lists the selectors.

## Duplicates and replicates

`dedup_key = sha256(canonical config without ignored keys + code_ref)`. Ignored keys may be nested
(`optimizer.log_every`). The same key and seed with an ok run is a duplicate; the same key with another seed is a
replicate, aggregated in `v_tried`. Failed runs can be retried. Seed `NULL` and seed `-1` are different runs. Call
`check_tried` before running; it also reports invalidated runs of the key. After fixing an evaluator, change
`code_ref`.

Whether a duplicate is refused is the pack's choice, `dedup_mode` in its `pack.toml`:

| `dedup_mode` | an ok run with a key and seed that already have an ok run | `record_experiment` returns | `dedup_hits` |
|---|---|---|---|
| `"refuse"` (default; `core`, `ml-research`) | not stored; the CLI exits 2 (stored as a repeat when the earlier run was invalidated) | `id` null, `duplicate_of` the earlier valid run | `rejected` |
| `"notify"` | stored, with `experiments.duplicate_of` set | a new `id`, `duplicate_of` the first run, and a `notice` sentence | `notified` |

Notify suits packs where repeating is the point, such as a verifier re-running an implementer's checks. A repeat
counts as an ordinary valid run; the CLI prints the notice on stderr and exits 0. Briefs mark a single-seed
improvement as unreplicated.

Claims are deduplicated by their normalised statement; a duplicate's evidence is attached to the existing claim.

## Briefs

A brief is a deterministic markdown digest within a token budget (default 2,000): goal and best, your task, verified
claims, supported-but-unverified claims, what was already tried near your task (failures first), unjudged findings
under your task's tags, open questions, and what changed since your last brief. Every item carries an id; details are
one `benchbook_get` away. No LLM is involved.

## Principles

- **Append-only.** Records are never updated or deleted; a change is a new row linked with `supersedes`.
- **One writer for decisions.** Workers add evidence; only the orchestrator or a human changes status.
- **Validated on write.** Configs, metrics and claim payloads are checked against JSON Schemas; errors list each bad
  path.
- **Zero setup.** Embedded Postgres locally; a URL for teams. Traces stay in your observability tool (`trace_ref`).
- **One place for logic.** CLI, MCP server, viewer and hooks are thin layers over the Python SDK.

## Honest limits

By default identity is self-declared (`agent` in MCP, `BENCHBOOK_AGENT`/`--agent` in the CLI), so a malicious agent
could claim to be the lead or invent names to look like independent replicators. A CLI write without a name is
refused; a person deciding by hand passes `--as human`.

The database enforces append-only tables, fixed agent roles and the decision-role check for every connection, but the
owner can disable triggers. So while agents share the owner URL, these hold against mistakes, not deliberate attacks.

A team can bind every write to its agent with the `benchbook_writer` login and per-agent tokens; a token holder can
still record false results under its own name. See [Several machines](multi-machine.md#per-agent-tokens).

`benchbook_sql` reads only the per-project views, as a read-only role ([schema.md](schema.md#views)). There is no
row-level security: a writer reads every project of its database.
