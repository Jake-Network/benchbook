# Coding work: out-of-scope findings

Part of [the code pack](code.md).

## Out-of-scope findings

An implementer often notices problems outside its piece: a bug in a neighbouring module, a flaky test, a missing
index. With one line in `.benchbook/config.toml` the result-capture hook keeps them as claims the lead can decide
on later:

```toml
[report]
out_of_scope_heading = "Out of scope"  # or "범위 밖", or any heading text
agents = ["*"]                         # see Which reports are read
```

Ask the implementers to end their final report with that section, one top-level list item per finding:

```markdown
## Out of scope
- `src/app/modules/media/upload.py`: the retry loop ignores the timeout. mod:media
  - reproduced with tests/media/test_upload.py::test_retry
- The auth token refresh races with logout.
```

Nothing else changes for them: no command to run, no id to cite.

### Which reports are read

The ones the hook already captures (docs/claude-code.md): the final message of a subagent whose type is in
`BENCHBOOK_HOOK_AGENTS`, or the report it handed back with `SubagentHandback`. Findings are recorded only in a
project created with `--pack code` and only while the heading is set. The hook's background processor parses the
section and writes the claims.

`[report] agents` widens the reports read for findings without making them workers: a list of subagent types
(with or without a plugin prefix), or `["*"]` for every subagent. A listed subagent's report gets no
`[auto-captured]` note. `BENCHBOOK_HOOK_AGENTS`, when set, still decides alone. `benchbook init --pack code` writes
the `[report]` table above when config.toml has none yet.

### Which reports are recorded

A session can delegate work that is not about its folder's repository, so a report's findings are recorded only when
the report is about the project's repository (the one holding the project's config.toml):

- the run has a piece (the `piece:` tag under "What is recorded"), or
- the subagent's own transcript shows a successful Edit or Write of a file of the repository
  ([harnesses](harnesses.md#claude-code-where-a-subagent-worked)), or
- a finding names an existing file of the repository by an absolute path or by a relative path with a directory part
  (`src/x.py`, not `calc.py`; a folder does not count).

Linked worktrees count as the repository; nested repositories (submodules, clones under `vendor/`) do not.
Otherwise no claim is written and hook.log gets one line:

```
subagent-stop: out-of-scope findings: not captured: report names no piece or file of /src/shop (project shop, agent_type implementer, session 9b1f3c2e-sess, 2 items)
```

Outside a git repository only a piece counts. `benchbook finding add` is not checked.

**Other work from the same folder.** Start that session with `BENCHBOOK_PROJECT=<its project> claude`. The hook then
records the session's findings in that project and skips the check above. The project must exist and use the code
pack (`benchbook init --project <name>` in the other work's folder). Only the project changes: `[report]`,
`[checks]`, `[guard]` and `[verify]` still come from the folder's config.toml. Starting the session in the other
work's own folder is simpler.

### What counts as a finding

- **The section**: a heading of any level, or a line bold as a whole (`**Out of scope:**`), whose text matches the
  configured heading (case, whitespace and a trailing colon ignored). It ends at the next heading of the same or a
  higher level, a `---`, or a closing line of a completion report (`approach:`, `piece:`, `DONE <sha>`) not indented
  under an item. Every such section in the report is read.
- **One line**: outside a section, `<heading>: <text>` is one finding. `Out of scope: none` is nothing.
- **The items**: each top-level list item is one finding; its first paragraph is the text, nested items and indented
  paragraphs are its details. Text between items and fenced code is ignored. An item that only says there is nothing
  (`none`, `n/a`, `없음`, `해당 없음`, `src/a.py:12: none`) is not a finding. At most 100 per report.
- **Paths**: a token with a `/` that sits in backticks, ends in `/` or ends in an extension, or a bare file name with a
  common source or config extension (`hooks.py`). Line suffixes (`:12`, `#L12`) and a leading `./` are dropped;
  a path with `..` never counts. Paths are tagged relative to the repository root, from the item's text, or from its
  details when the text names none.

### What is recorded

One claim per distinct finding:

```
kind       observation
statement  the item's text (whitespace collapsed; cut at 500 characters)
tags       out-of-scope
           piece:<piece>     the piece the run worked on, or the one its DONE commit names
           mod:<name>        each mod:<name> the item's text writes itself (never inferred from a path)
           file:<path>       each path the finding names, repository-relative, up to 10
payload    {"text", "details", "file", "piece", "heading",
            "source": {"session_id", "event", "agent_id", "agent_type", "tool_name"}}
author     hook (the agent of BENCHBOOK_TOKEN when the hook runs under a token)
```

The report is stored once as a source and linked `supports` to every finding it names.

**One finding, one claim.** Findings are deduplicated by their first path and normalised text, whoever reported them.
A second report naming the same finding is linked `supports` to the existing claim, and `n_support` in
`v_claim_status` counts the reports that named it.

### Deciding

The ledger's existing statuses carry the decision. Both decisions are for an orchestrator or a human (`--as human` in
local mode; under a token, the lead's own token), and need an oracle and a rationale of at most 1000 characters.

```bash
# accepted: supported, with the follow-up issue linked as a source
benchbook finding accept c:1a2b3c4d --issue https://github.com/org/repo/issues/12 --oracle human --as human

# rejected: refuted (final in the claim state graph)
benchbook decide c:1a2b3c4d refuted --oracle human --rationale "intended: uploads retry forever by design" --as human
```

`finding accept` links the issue URL as a source and decides `supported`. It refuses a claim without the
`out-of-scope` tag or one already decided. An agent lead deciding on its own judgement passes `--oracle llm_judge`.

`benchbook finding add "..." [--file PATH] [--piece P]` records a finding the lead found itself (or one a worker
gave in a message), with the same dedup as a report's.

### Reading open findings

A finding is open while its status is `proposed` or `inconclusive`. The open findings of one module, by its tag or
its path prefix:

```sql
SELECT id, statement, tags, n_support AS reports, created_at
FROM v_claim_status
WHERE kind = 'observation' AND 'out-of-scope' = ANY(tags)
  AND status IN ('proposed', 'inconclusive')
  AND ('mod:media' = ANY(tags)
       OR EXISTS (SELECT 1 FROM unnest(tags) AS t WHERE t LIKE 'file:src/app/modules/media/%'))
ORDER BY created_at
```

And the counts a summary needs:

```sql
SELECT count(*) FILTER (WHERE status IN ('proposed', 'inconclusive')) AS open,
       count(*) FILTER (WHERE status = 'supported') AS accepted,
       count(*) FILTER (WHERE status = 'refuted') AS rejected
FROM v_claim_status
WHERE kind = 'observation' AND 'out-of-scope' = ANY(tags)
```
