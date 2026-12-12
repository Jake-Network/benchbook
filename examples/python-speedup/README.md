# Python speed-up: the verification cycle on your own machine

`benchbook demo` shows the cycle on scripted values. This example runs it on real timings from your CPU, in about
ten seconds and with no model calls. The task is to count the primes below 30,000 faster than trial division without
getting the count wrong.

| file | what |
|---|---|
| `impls.py` | three implementations: `baseline` (trial division), `sieve`, and `early_exit`, which is faster and wrong |
| `bench.py` | the evaluation: checks the answer (exit 1 if wrong), then prints the median of 5 timings as `{"value": ms}` |
| `walkthrough.sh` | the whole cycle below, in a new temporary folder |

```bash
bash examples/python-speedup/walkthrough.sh
```

## The steps it runs

Each step is one command you can type yourself in a folder holding `bench.py` and `impls.py`. `e:…` and `c:…` are
the ids the previous commands print.

```bash
# 1. the project: your metric, its direction, and the smallest change that is not noise
benchbook init --project speedup --goal "Count primes faster" --metric ms --direction min --epsilon 1

# 2. the baseline, three seeds by two agents (the seed shuffles the input; each is a separate measurement)
benchbook --agent w1 exp run --config '{"impl": "baseline"}' --seed 0 --code-ref baseline -- python3 bench.py baseline
benchbook --agent w2 exp run --config '{"impl": "baseline"}' --seed 1 --code-ref baseline -- python3 bench.py baseline
benchbook --agent w2 exp run --config '{"impl": "baseline"}' --seed 2 --code-ref baseline -- python3 bench.py baseline

# 3. two candidates; early_exit fails its correctness check, so it is recorded as failed and never counts
benchbook --agent w1 exp run --config '{"impl": "sieve"}' --seed 0 --code-ref sieve -- python3 bench.py sieve
benchbook --agent w1 exp run --config '{"impl": "early_exit"}' --seed 0 --code-ref early_exit -- python3 bench.py early_exit

# 4. a claim on the sieve's first run, marked supported
benchbook --agent w1 claim add observation "The sieve counts primes faster than trial division" --supports e:…
benchbook decide c:… supported --oracle metric --rationale "first run" --evidence e:… --as human

# 5. other agents rerun it with new seeds
benchbook --agent w2 exp run --config '{"impl": "sieve"}' --seed 1 --code-ref sieve -- python3 bench.py sieve
benchbook --agent w3 exp run --config '{"impl": "sieve"}' --seed 2 --code-ref sieve -- python3 bench.py sieve

# 6. verified by rerun: both the mean of the three sieve runs and the mean of the other agents' runs must be
#    lower than the baseline runs' mean by more than epsilon; otherwise the command says by how much it missed
benchbook decide c:… verified --oracle rerun --rationale "three seeds" --evidence e:…,e:…,e:… \
    --baseline e:…,e:…,e:… --as human

# 7. the summary and a file to share
benchbook status
benchbook report --output speedup-report.md
```

The timings are your machine's, so the decision is not fixed in advance. On a typical laptop the sieve is more than
ten times faster and is verified. On a machine where it is not, the decision is refused with the means it compared,
and the claim stays supported.

## Making it yours

- **The evaluation command.** Replace `python3 bench.py <impl>` with your own command. benchbook needs two things
  from it: a non-zero exit when the result is wrong, and a last line `{"value": <metric>}`. "key: number" lines also
  work ([sdk](../../docs/sdk.md#check-run-and-record-in-one-command)).
- **The metric, its direction and epsilon** are set by `init` (`--metric`, `--direction`, `--epsilon`).
  `benchbook settings set` changes the rerun rule's minimum seeds and authors (`rerun_min_seeds`,
  `rerun_min_authors`).
- **The configuration** is whatever JSON describes a candidate (`--config`). Runs with the same configuration,
  `--code-ref` and seed are duplicates and are refused. Add a key such as `"split": "dev"` and
  `init --partition-key split` to keep dev and holdout results apart.
- **Agents.** Here the agents are names on the command line. In a swarm, each subagent passes its own `--agent`,
  and the lead decides. Claude Code's plugin and the MCP tools do the same
  ([claude-code](../../docs/claude-code.md), [autoresearch](../../docs/autoresearch.md)).
- **Coding agents** that report `DONE <sha>` are verified by re-running your tests instead ([code](../../docs/code.md)).
