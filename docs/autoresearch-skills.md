# Autoresearch skills

A skill (pi-autoresearch, uditgoenka/autoresearch, codex-autoresearch) can run the autoresearch loop instead of
upstream's `program.md` ([autoresearch on many GPUs](autoresearch.md), scenario S5). benchbook keeps the skill's
loop: it reads the log the skill writes, records each run as an experiment, and applies the same gate as to
`benchbook ar run`.

- **The gate is the referee's ([autoresearch.md](autoresearch.md#the-referee)).** `benchbook ar gate on` sets
  `outcome_baseline = verified`, `replicates` (at least 1), `rerun_min_seeds` (at least 2) and
  `rerun_min_authors` (at least 2) where they are missing or weaker, and keeps stricter ones. A candidate can be
  verified only when `replicates + 1` reaches both `rerun_min_seeds` and `rerun_min_authors`, and a new
  partition's baseline only when both are at most 3; `gate on` does not check this. It creates the project when the
  checkout has none (without `program.benchbook.md`: the skill's loop stays).
- **An imported run is a first run** (replication number 0). A keep that beats the verified best becomes a
  candidate that other agents re-run with `benchbook ar replicate --auto`. A skill re-running its own code adds a
  duplicate, not a replication.
- **Statuses.** A measured run is `ok`, a crash or unparseable metric `error`, a run the skill must not count (a
  failed guard or check) `invalid`. The ledger computes the outcome against the verified best; the skill's own
  word is kept in `trace_ref.status`.
- **Code** comes from the commit the log names. A discard reverted without a commit has no code, so it is recorded
  as `invalid`: others see it was tried, but it never becomes a candidate.
- **Partition and time budget** are read from `prepare.py` at the run's commit. A run whose logged
  `training_seconds` is over the budget is `invalid`; no skill logs the wall clock.
- **Idempotent.** Importing the same log again, or by another agent, adds nothing for the same `--hw`. `--hw` and
  an agent name (`--agent` or `BENCHBOOK_AGENT`) are required.
- Rows for another metric are skipped and counted; `--metric NAME` maps the log's name to the project's metric.
  An import is refused while the importing agent holds a replication task.

The sample logs in `tests/fixtures/autoresearch/skills/` name the upstream commit each format was read from.

## pi-autoresearch

[davebcn87/pi-autoresearch](https://github.com/davebcn87/pi-autoresearch) appends every `log_experiment` to
`.auto/log.jsonl` (older sessions: `autoresearch.jsonl`). `keep` → ok, `discard` and `checks_failed` → invalid,
`crash` → error.

```bash
benchbook ar gate on --from pi-autoresearch      # once; add program.benchbook.pi-autoresearch.md to .auto/prompt.md
benchbook ar import --from pi-autoresearch .auto/log.jsonl --hw h100-80gb --agent gpu0-$(hostname)
```

## uditgoenka/autoresearch

[uditgoenka/autoresearch](https://github.com/uditgoenka/autoresearch) appends one row per iteration to a results TSV
in `autoresearch/loop-<YYMMDD>-<HHMM>/`. `baseline`, `keep`, `keep (reworked)` → ok; `discard` → invalid;
`crash`, `metric-error` → error; other rows are not runs. The TSV has the metric's direction but not its name.

```bash
benchbook ar gate on --from uditgoenka           # once; add program.benchbook.uditgoenka.md to CLAUDE.md
benchbook ar import --from uditgoenka autoresearch/loop-261121-0930/ --hw h100-80gb --agent gpu0-$(hostname)
```

## codex-autoresearch

[leo-lilinxiao/codex-autoresearch](https://github.com/leo-lilinxiao/codex-autoresearch) keeps
`autoresearch-results/run.json` (metric name and direction) and `events.jsonl`. It commits every trial, so all runs
have code. `keep` and `discard` → ok (invalid when the guard failed), `crash` → error.

```bash
benchbook ar gate on --from codex-autoresearch   # once; add program.benchbook.codex-autoresearch.md to AGENTS.md
benchbook ar import --from codex-autoresearch autoresearch-results --hw h100-80gb --agent gpu0-$(hostname)
```
