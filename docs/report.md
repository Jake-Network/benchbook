# Reports

```bash
benchbook report --output results.md                     # Markdown that GitHub renders
benchbook report --output results.html --partition dev   # one HTML file that opens offline
benchbook demo --report demo.html                        # the demo's results, written before its ledger is removed
```

A report is the [results summary](concepts.md#observed-and-verified-results) of one scope, written to a file you can
attach to an issue, a pull request or a message. The format comes from the file name (`.md`, `.html`), or from
`--format markdown|html`. The project is chosen as for every other command (`--project`, `BENCHBOOK_PROJECT` or
`.benchbook/config.toml`).

## What is in it

- When it was generated (the moment of its one read), the benchbook version, the project, the scope, the metric and
  its direction.
- Best observed, best verified improvement (evidence mean, independent mean, spread, the claim and the decision),
  what that decision compared with and its epsilon, and the value the next run is compared with.
- Why the best observed run is not the verified one, as the ledger records it.
- The verified claim's runs (id, author, seed, value), its statement and Git revision when available.
- The decisions in the scope, with the first sentence of a refusal.
- The limits of these numbers. The HTML file also has the chart.

A report of the demo keeps the line `Simulation · scripted workers · no model calls`.

## Public fields and private data

Reports omit the raw experiment configuration, notes, extra metrics, artifacts, trace references, logs, prompts,
settings and environment. Use the run and decision IDs to inspect the original records in your local ledger.
The report includes descriptive text such as project goals, claim statements and short decision explanations.
It escapes Markdown and HTML syntax and masks common paths, local URLs and database URLs in these fields.
Review this text before publishing when the source records may contain private information.

The HTML file has no script and loads nothing. Its Content-Security-Policy forbids any request, so it shows the same
picture offline, in a mail client or from an attachment.

## Files

A new file is private to its owner. An existing regular file is replaced only with `--force` and without adding
permissions. Publication is atomic and a failed write leaves the existing file intact. A missing folder, an unknown format, or a project with
several partitions and no `--partition` is an error before anything is written. `--json` prints one JSON object:
path, format, bytes, the scope and the moment of the read.

A report records its moment. When a run is invalidated later, the old file keeps the old numbers, and a new report
shows the change.
