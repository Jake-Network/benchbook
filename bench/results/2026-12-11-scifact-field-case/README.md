# Field record: a SciFact retrieval swarm, best observed against verified

A record of one real use, not a benchmark. The project owner ran it with benchbook 0.1.2 on 2026-12-11. It shows why
the best single score and the verified result of one swarm differ. The figures below were recomputed from the run's
own ledger export (`results/ledger.jsonl`, 608 rows) and its `results/experiments.csv` (132 runs, matched by id).
The public part of that data is `tests/fixtures/scifact_rerun.json`: every successful run with its configuration,
seed, author and score, and the evidence of the four claims the lead decided by rerun. `tests/test_scifact_case.py`
recomputes this page's numbers from it. The transcripts, the code of the swarm, the prompts and the raw export are
not published.

## The run

- **Task:** find the retrieval pipeline with the highest nDCG@10 on BEIR SciFact (5,183 documents). Dev is 300 of
  the 809 train queries (`random.Random(0).sample`), holdout is the 300 test queries.
- **Swarm:** a lead and 14 worker agents in three rounds, on one Mac. Models: dense retrievers `bge-small` and
  `bge-base`, a cross-encoder reranker `gte-reranker-modernbert-base`, and HyDE query rewriting by
  `claude-haiku-5-5`.
- **Ledger:** 132 experiments, 119 on dev and 13 on holdout; 130 succeeded and 2 failed. The project had no
  `partition_key`, so a run's split is its config's `split` key, with dev when the key is missing. That reading was
  checked against the CSV for this data only; it is not a product rule.

## Best observed and verified

| split | BM25 | best observed (one run) | the verified configuration on this split |
|---|---:|---:|---:|
| dev | 0.68003 | 0.83148 (`e:7847bde2`, worker-9, seed 0) | 0.79399, the mean of its 3 seeds |
| holdout | 0.65394 | 0.79886 (`e:5d3090e3`) | 0.76191 (`e:6fa6e8ed`), one evaluation |

The verified claim is `c:21db3622`, "HyDE concat + dense bge-small beats dense alone and BM25", an observation of
the core pack. The lead verified it at 15:16 KST in decision `d:0d5082c3`, by oracle rerun, on 3 dev runs:

- 0.80182 by worker-3 (seed 0, the original), 0.79330 and 0.78685 by worker-6 (seeds 1 and 2);
- mean 0.79399, independent mean 0.790075, against a baseline of 0.76098 (the best earlier result, 0.1.2's default)
  with epsilon 0.002.

The holdout evaluation `e:6fa6e8ed` is not part of that decision's evidence, so 0.76191 is not a verified mean. It
is one evaluation of the verified configuration.

## What this case shows, and what it does not

- **The two numbers are not one ranking.** When the decision was made, the best dev run was 0.82191, a hybrid
  configuration's seed 0. No claim on it reached a verified decision, and on holdout it scored 0.77515, lower than
  the same HyDE first stage with dense `bge-base` alone (0.77904). The best dev run at the end, 0.83148, was recorded at 16:53 KST,
  **after** the decision, in round three. This is not a case of the rule rejecting the top score: the top score was
  never submitted for verification.
- **Replication alone did not guarantee verification.** Three other claims had 4, 4 and 7 dev seeds respectively,
  each with 3 seeds run by workers other than the original author. The 0.1.2 rerun rule refused them against
  the best earlier single score (0.82191 or 0.82695). In the 0.2.0 replay, `c:5df8add0` and `c:4a1d242d`
  pass against the best eligible replicated configuration (0.7990075). For `c:153a3ce0`, no configuration
  had enough seeds before the original run, so the default still falls back to 0.82191 and refuses the claim.
  The lead can also name the comparison with `decide --baseline`. The original verified claim `c:21db3622`
  still passes against 0.76098 (`tests/test_rerun_baseline.py`).
- **Holdout was used to compare configurations.** The lead evaluated 13 configurations on holdout after the rounds.
  The holdout scores helped pick the owner's recommendation, so they are not an untouched test set.
- **What is not claimed.** The scores above the verified mean are not thereby shown to be wrong. This is
  one owner's run, not adoption by another team. It does not measure what benchbook adds to a swarm's result. The
  improvements listed here are the swarm's.

## Reproducing it

The decisions and the summary can be recomputed without the swarm:

```bash
uv run pytest -q tests/test_scifact_case.py tests/test_rerun_baseline.py
uv run pytest -q tests/test_results.py -k scifact
```

Rerunning the swarm itself is not possible from this repository. The pipeline code and the HyDE prompts are not
published. HyDE calls a hosted model, whose outputs and price change, and the retrievers are downloaded from Hugging
Face. The owner's caches of model outputs are not included.
