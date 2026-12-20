# Python SDK

```python
from benchbook import Ledger

Ledger.init_project("lr-sweep", goal="Minimise val loss", metric="val_loss", direction="min")  # pack="core" by default
lg = Ledger.open(project="lr-sweep", agent="worker-1")     # or BENCHBOOK_PROJECT / .benchbook/config.toml, BENCHBOOK_AGENT
lg = Ledger.open(project="lr-sweep", token="bbt_...")      # or BENCHBOOK_TOKEN: the token names the agent (docs/multi-machine.md)
```

The CLI's `benchbook init` without `--metric` makes a `code` project; code-mode commands are in [code.md](code.md).

Workers:

| call | returns |
|---|---|
| `next_task(tags=None, lease_seconds=None, spec_match=None, task_id=None)` | `Task` or `None`; the lease defaults to `settings.lease_seconds` (900); skips tasks whose `spec.exclude_agents` lists you or whose `spec.distinct_agents_for` key you already took; `spec_match` filters by spec JSON |
| `claim_task(task_id, lease_seconds=None)` | `Task`; `Conflict` when not claimable by you |
| `heartbeat(task_id, lease_seconds=None, *, attempt=None, extend=False)` | new expiry; raises `LeaseLost` when the lease ran out, another agent took the task, or it is finished. `attempt` renews only that claim; `extend` never moves the expiry earlier |
| `brief(task_id=None, budget_tokens=2000, partition=None, tags=None, repo=None, max_chars=None)` | markdown; `tags`, `repo`, `max_chars` are for the code brief ([code-brief.md](code-brief.md#the-brief)); a budget too small raises `ValidationFailed` |
| `check_tried(config, code_ref=None)` | `TriedResult(exact, replicates, best_value, dedup_key)`, the check before running (20 latest runs per list) |
| `experiments(config, code_ref=None, include_invalidated=False)` | every run of that config and code_ref as `ExperimentRecord`s, no limit |
| `record_experiment(config, metrics, run_status="ok", seed=None, code_ref=None, notes=None, artifacts=None, task_id=None, trace_ref=None, duration_ms=None, tokens=None, cost_usd=None)` | `RecordResult(id, outcome, is_new_best, duplicate_of, notice)`; an exact duplicate has `id=None` ([concepts.md](concepts.md#duplicates-and-replicates)) |
| `propose_claim(kind, statement, payload=None, tags=None, task_id=None, evidence=[(id, "supports")])` | `ClaimResult(id, duplicate_of)` |
| `link(src, relation, dst, note=None)` | link id |
| `add_source(uri, title=None, locator=None, sha256=None)` | source id |
| `complete_task(task_id, status="done", summary="")` | `Task`; a run-out lease nobody took still completes (`Task.late`); `LeaseLost` once another agent took it or it is finished |
| `create_intent(title, spec=None, tags=None, lease_seconds=900, exclusive=(), exclusive_paths=())` | a task claimed by you, tagged `intent` (workers need `settings.worker_intents`); `Conflict` when a live intent has the same `exclusive` field value or overlapping `exclusive_paths` globs |
| `update_intent(task_id, spec_patch, lease_seconds=None, exclusive=(), exclusive_paths=())`, `my_intents()` | your live intents |
| `put_blob(data, media_type)`, `get_blob(uri)` | `benchbook://blob/<sha256>`; bytes |
| `baseline(partition=None)` | `(value, epsilon)` the next outcome is compared with |
| `check_rerun(claim, evidence_ids, baseline_ids=None)`, `completion_attempts(claim)` | what `decide(claim, "verified", "rerun", ...)` would check, without writing; a completion's attempts ([code.md](code.md#verified-completion)) |
| `get(id)`, `search(text, kind, status, tags, limit, all_tags)`, `status()`, `export()` | reads |

Orchestrator / human only (`PermissionDenied` otherwise): `create_tasks([...], shared=None)` (`shared`: spec keys
merged into every task), `cancel_task(id, reason)`, `update_settings(patch)` (JSON merge patch, audited; from a
shell `benchbook settings set KEY VALUE --as lead`), and
`decide(target, new_status, oracle, rationale, evidence_ids, oracle_detail=None, force=False, baseline_ids=None)`
([concepts.md](concepts.md#claim-lifecycle)). `sql(query)` (read-only, `v_*` views) is open to every role in the
SDK; the MCP server offers it to orchestrators only.

Ids: a short id (`e:91c0a2f1`) or a full UUID. Errors, all subclasses of `BenchbookError`: `ValidationFailed`
(`.problems`), `NotFound`, `Ambiguous`, `PermissionDenied` (and `InvalidAgentToken`), `LeaseLost`,
`InvalidTransition` (`.check`), `Conflict`.

A full loop is in `examples/sdk-loop/loop.py`.

## Running a command

`benchbook.core.runner` runs one shell command and reports how it went, without touching the ledger. `benchbook ar
run` and `exp run` use it.

```python
from benchbook.core.runner import Interrupted, run_command

res = run_command("uv run pytest tests/media", cwd, log_path, timeout=900, tee=True)
res.run_status, res.exit_code, res.duration_ms, res.log_tail, res.reason, res.metrics
```

`run_command(cmd, cwd, log_path, timeout, metric=None, parse_regex=..., env=None, tee=False)` runs the command
through the shell in its own process group, output in `log_path`. `run_status` is `ok` for exit 0, `error`
otherwise, `timeout` after `timeout` seconds (the group is killed). `metrics` holds every `name: number` line;
`metric="name"` makes a missing one an `error`. `tee=True` also copies the output to stdout as it runs.
Ctrl-C raises `KeyboardInterrupt`, SIGTERM and SIGHUP raise `Interrupted`, after the group was killed: catch them to
record the run, then re-raise.

## Check, run and record in one command

`benchbook exp run` puts the ledger around this runner: one command per attempt instead of `exp tried`, the
evaluation and `exp record`.

```bash
benchbook exp run --config '{"lr": 3e-4}' --seed 0 --code-ref v3 -- python eval.py
```

- **Before running** it calls `check_tried`, which also validates the config. When this config, code_ref and seed
  already ran ok, a `dedup_mode = "refuse"` pack prints the earlier run and exits 2; a run that only failed runs
  again with `--retry-failed`. A `"notify"` pack runs it and reports the earlier id. Other seeds are replicates
  and run.
- **The command** is everything after `--`, run in the current directory with `--timeout` (default 600 s); its
  output appears as it runs. `BENCHBOOK_EXP_CONFIG` (JSON) and `BENCHBOOK_EXP_SEED` are set in its environment.
- **Metrics** come from `key: number` lines and a JSON object on the last line (as
  `examples/circle-packing/evaluator.py` prints it): its numbers are metrics, `"run_status"` and `"invalid"` can
  mark the attempt, `"notes"` goes to notes, and `"value"` stands for the primary metric.
- **Every run that starts is recorded**: exit 0 is `ok` (`error` if a metric the pack requires is missing),
  other exits `error`, the timeout `timeout`, a signal `error` with `interrupted` in notes. A failure's notes end
  with the output's tail. Other options are those of `exp record` (`--code-ref`, `--notes`, `--task`,
  `--artifacts`, `--tokens`, `--cost-usd`, `--trace-ref`).
- **The task** is `--task`, or the one task you hold a lease on when the command starts. The lease is renewed while
  the command runs; if it is lost anyway, the run is still recorded under that task and stderr (and `--json`'s
  `"lease_lost": true`) says so.
- **Output**: after the command's own output, one stdout line starting with `benchbook: `, e.g.
  `benchbook: recorded e:1a2b3c4d improved sum_radii=2.63  ★ new best (ok, 1.2s)` or `benchbook: not run:
  duplicate of e:...`; with `--json` that line is a JSON object. The capture hook reads it as a write receipt.
- **Exit code**: the command's own; 124 after the timeout; 128+N after signal N; 2 when a duplicate was not run or
  not recorded; 1 for usage errors, and when the database is unreachable (the error names the kept output log;
  there is no local queue).
