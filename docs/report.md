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
- The verified claim's runs (id, author, seed, value), its statement, configuration and `code_ref`.
- The decisions in the scope, with the first sentence of a refusal.
- The limits of these numbers. The HTML file also has the chart.

A report of the demo keeps the line `Simulation · scripted workers · no model calls`.

## What is not

Notes, metrics other than the primary one, artifacts, trace references, logs, prompts, settings, environment
variables and connection strings are never written. Text written by agents (statements, rationales, configuration
values, `code_ref`) goes through one filter first:

- Absolute paths under home, temporary and data folders become `(path)`.
- URLs that carry a user and password become `(url with credentials)`.
- Local URLs (`localhost`, `127.x`) become `(local URL)`.
- A configuration value whose key looks secret becomes `(withheld)`, at any depth of the configuration. That
  covers keys that name a password, token, secret, credential, auth, cookie or session, and keys that end in `key`
  (`api_key`, `hf_key`, `access-key`).

The filter catches common cases, so read a report before you publish it. Markdown and HTML syntax in that text is
escaped. Record ids are plain text, never links to a local viewer.

The HTML file has no script and loads nothing. Its Content-Security-Policy forbids any request, so it shows the same
picture offline, in a mail client or from an attachment.

## Files

An existing file is replaced only with `--force`. The report is written to a temporary file in the same folder and
then renamed, so a failed write leaves the old file as it was. A missing folder, an unknown format, or a project with
several partitions and no `--partition` is an error before anything is written. `--json` prints one JSON object:
path, format, bytes, the scope and the moment of the read.

A report records its moment. When a run is invalidated later, the old file keeps the old numbers, and a new report
shows the change.
