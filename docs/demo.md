# Demo: the best run and the verified one

```bash
uvx --python 3.13 benchbook demo
```

Until a release with `benchbook demo` is on PyPI, build it from a checkout.

```bash
DIST="$(mktemp -d)"
uv build --wheel --out-dir "$DIST"
uvx --python 3.13 --from "$DIST"/benchbook-*.whl benchbook demo
```

<p align="center"><img src="assets/research-demo.gif" width="800" alt="A 30-second silent loop of benchbook demo, a simulation with scripted workers and no model calls: four workers record runs and method A scores 0.95 once; reruns by other workers average 0.665 for A, which is refused, and 0.785 for B, which is verified; the viewer shows best observed 0.95 next to best verified 0.79; the verified claim's page lists its runs and baseline; the offline HTML report"></p>

The demo needs no model, API key, GPU or Docker. It runs the verification cycle in a few seconds, in a temporary ledger
that it removes when it ends, and shows why the configuration with the highest single score is not the one that was
verified.

## What it runs

The first line says what it is: `Simulation · scripted workers · no model calls`. Four scripted workers and a lead
call the benchbook SDK. Recording, the duplicate check, the rerun rule and the decisions are the product's own code;
only the scores are scripted. Each method has a true score and each seed adds a fixed noise term, so every machine
shows the same numbers. The project maximises `score` with epsilon 0.01 on one partition, `split=dev`.

| Step | Who | What | Score |
|---|---|---|---:|
| 1 | worker-1 | baseline, seed 0 | 0.70 |
| 1 | worker-2 | method A, seed 0 (the lucky seed) | 0.95 |
| 1 | worker-3 | method B, seed 0 (recorded `worse`: the best single run so far is A's 0.95) | 0.80 |
| 2 | worker-2, worker-3 | claim that A, and B, beat the baseline; the lead marks both `supported` | |
| 3 | worker-4 | A, seed 0 again: refused as a duplicate, nothing stored | |
| 4 | worker-3, worker-4 | A, seeds 1 and 2 | 0.65, 0.68 |
| 4 | worker-4, worker-1 | B, seeds 1 and 2 | 0.77, 0.80 |
| 5 | lead | `verified` by rerun for A and B, each against the baseline run | |

A's runs average 0.76 and its independent reruns, which leave out the original author, average 0.665. The rerun
rule needs both means above 0.70 + 0.01, so the request is refused. The lead records A `inconclusive` with the refusal
and its numbers. That is not `refuted`: the claim was not shown wrong, it just did not reproduce here. B's runs average
0.79 and its independent reruns 0.785, so B is verified.

## What you read at the end

The same summary as `benchbook status` ([concepts](concepts.md#observed-and-verified-results)):

- **best observed** 0.95: one run of A, and what the ledger records about it (the refusal).
- **best verified** 0.79: B's evidence mean, its independent mean, the baseline it beat and the decision.
- **next run compared with** 0.95. A new run's outcome is computed against the best single run by default. A verified
  result is what to build on, but the ledger does not adopt it by itself.

Exit status 0 means every verdict came back as scripted. A failed candidate is part of the script, not an error. Exit 1
means a verdict differed or the demo could not run. Exit 130 indicates an interrupt before the viewer started.
An interrupt during database initialization waits for startup to finish before cleanup.

## In the viewer

`benchbook demo --serve` runs the same cycle and then serves its ledger at http://127.0.0.1:7466. If that port is
in use it takes a free one and prints the URL it bound. The viewer runs without the MCP endpoint and stops on Ctrl+C,
which also removes the ledger. The overview opens with the same numbers as the text, then a chart. Hollow circles are
single runs, the green diamonds and line are verified improvements from the time they were decided, and the red
crosses are refused claims at their evidence mean.

## As a file

`benchbook demo --report demo.html` (or `demo.md`) writes the same results before the ledger is removed, with the
simulation line kept ([reports](report.md)). An existing file is not replaced.

## What it does not touch

The demo removes every `BENCHBOOK_*`, `ASSAY_*` and `PG*` variable for the run. It starts its own Postgres in a new
temporary directory and works there. Your project, `.benchbook/config.toml`, database, hooks and git settings are
neither read nor changed. The demo removes the temporary directory after confirming PostgreSQL has stopped.
If shutdown cannot be confirmed, it reports the error and keeps the temporary files. `--project` and `--agent`
are refused.

## Your own project

[examples/python-speedup](../examples/python-speedup/README.md) runs the same cycle on real timings from your CPU,
in about ten seconds. It has one candidate that is faster and gives a wrong answer, and it lists each command and
what to replace with your own. The demo's calls are the ones a real loop makes:

- `benchbook init --metric <name> --direction max|min --partition-key split` creates the project.
- `benchbook exp run` or `exp record` records the runs, with a seed each.
- `benchbook claim add` and `benchbook decide ... verified --oracle rerun --baseline e:…` make and judge a claim.
- `benchbook status` shows the same summary.

The SDK is in [sdk.md](sdk.md) and the rerun rule in [concepts.md](concepts.md#claim-lifecycle). An autoresearch
checkout runs the cycle with `benchbook ar` ([autoresearch.md](autoresearch.md)). Coding agents use the re-run of a
reported `DONE` instead ([code.md](code.md)).

Where did it help, or where did you stop? The
[experiment feedback form](https://github.com/Jake-Network/benchbook/issues/new?template=experiment-feedback.yml)
asks four optional questions and no logs.
