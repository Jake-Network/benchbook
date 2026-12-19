# Coding work: out-of-scope findings

Part of [the code pack](code.md).

## Out-of-scope findings

An implementer often notices problems outside its piece: a bug in a neighbouring module, a flaky test, a missing
index. With one line in `.benchbook/config.toml` the result-capture hook keeps them as claims the lead can decide
on later, instead of leaving them in a report nobody reads again:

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

The same ones the hook already captures (docs/claude-code.md): the final message of a subagent whose type is in
`BENCHBOOK_HOOK_AGENTS`, or the report it handed back with `SubagentHandback` (then the closing text is not read
again). Findings are recorded only in a project created with `--pack code` and only while the heading is set. The
heading is read when the hook fires and kept with the queued report, so `benchbook hook replay` looks for the
section the run had. The hook's background processor parses the section and writes the claims; the hook process
only queues the report and exits. A report that cites its own records gets its findings recorded too (the note is
what such a report skips).

`[report] agents` widens the reports read for findings without making them workers: a list of subagent types
(with or without a plugin prefix), or `["*"]` for every subagent. While `BENCHBOOK_HOOK_AGENTS` is unset, the
final report of a listed subagent is queued for its findings only: no `[auto-captured]` note is written for it.
`BENCHBOOK_HOOK_AGENTS`, when set, still decides alone. `benchbook init --pack code` writes the `[report]` table
above when config.toml has none yet.

### Which reports are recorded

The project is the one of the folder the session started in, and a session can delegate work that is not about that
folder's repository. So a report's findings are recorded only when the report is about the project's repository,
the one holding the config.toml the project came from (a session started in a separate repository nested in it, such
as `vendor/book` without a config.toml of its own, records in the outer project and is checked against the outer
repository):

- the run has a piece (the `piece:` tag under "What is recorded"), or
- the subagent's own transcript (Claude Code's `agent_transcript_path`) shows a successful Edit or Write of a file
  of the repository outside `.git` ([harnesses](harnesses.md#claude-code-where-a-subagent-worked)); any file counts
  here, a bare name too, since an edit names the file it changed, or
- a finding names a file of the repository that is a regular file when the report is processed: an absolute path
  (any file, `/src/shop/pyproject.toml` too), or a relative path with a directory part (`src/x.py`, not `calc.py`)
  read from the working tree the session is in or from the session's folder. A folder (`docs/`) does not count,
  since almost every repository has one, nor does a bare name (`README.md`, `index.html`), which can be another
  repository's file.

A file is the repository's when, symlinks resolved, the nearest working tree holding it has the repository's git
common dir: the main checkout and its linked worktrees do, wherever they are; a repository nested in it (a
submodule, a separate clone under `vendor/`), a folder a symlink leads out to and a new repository made where a
worktree used to be do not. This is read from the `.git` files, without running git.

Otherwise no claim is written and hook.log gets one line:

```
subagent-stop: out-of-scope findings: not captured: report names no piece or file of /src/shop (project shop, agent_type implementer, session 9b1f3c2e-sess, 2 items)
```

Outside a git repository (a config.toml with no `.git` above it) only a piece counts, and the line says
`no git repository at <folder>`. The hook takes the repository when it queues the report, with the project, so a
replay after the configuration changed checks against the repository the project was chosen from; the files are
looked at as they are when the report is processed. A report queued by a release before 0.1.2 carries neither:
the check is skipped only when `BENCHBOOK_PROJECT` at the replay names its project, and file evidence counts only
when the folder's config.toml still names its project (otherwise the line says `no config.toml of project <p>`). A recorded finding still gets a
`file:` tag for a path the repository does not have, since it may name a file to create. `benchbook finding add` is
not checked.

**Other work from the same folder.** Start that session with `BENCHBOOK_PROJECT=<its project> claude`. When the
variable names another project than config.toml, the hook records the session's findings in that project and skips
the check above, since the folder says nothing about the work. The project must exist and use the code pack
(`benchbook init --project <name>` in the other work's folder); otherwise the hook fails on an unknown project or
records no findings. Only the project changes: `[report]`, `[checks]`, `[guard]` and `[verify]` still come from the
folder's config.toml, so that session's completion gate and check runs follow this repository's settings and are
recorded in the other project. Read its brief with the same variable or from its own folder. Starting the session in
the other work's own folder avoids all of this.

### What counts as a finding

- **The section**: a markdown heading of any level, or a line that is bold as a whole (`**Out of scope**`,
  `**Out of scope:**`), whose text equals the configured heading after NFKC normalisation, case folding,
  whitespace collapsing and dropping a trailing colon. A heading section ends at the next heading of the same or a
  higher level (deeper headings inside it are group labels); a bold-line section ends at the next heading of any
  level or the next bold line. A thematic break (`---`) ends either, and so do the lines that close a completion
  report, `approach: <name>`, `piece: <slug>` and `DONE <sha>`, when they are not indented deeper than the section's items (the hook
  reads the commit and the piece to re-run by the same rule), so a report that writes them right under its last
  item does not add them to that item; indented under an item, such a line is part of that item. Every such section
  in the report is read.
- **One line**: outside a section, a line `<heading>: <text>` (also as a list item, with the heading in bold, or
  with a full-width colon) is one finding whose text is what follows the colon. `Out of scope: none` is nothing.
- **The items**: each top-level list item (`-`, `*`, `+`, `1.`, `1)`; a `[ ]` checkbox is dropped) is one finding.
  Its first paragraph, wrapped lines included, is the finding's text. Nested items and indented paragraphs are its
  details. Paragraphs between the items, and lines in fenced code blocks, are never findings. An item whose text is
  empty or only says there is nothing (`none`, `n/a`, `없음`, `해당 없음`, ...) is not a finding, nor is a label
  followed by nothing (`CSS와 shell 요청: 없습니다.`, `src/a.py:12: none`): the text after the last colon (`:` or
  `：`) only says there is nothing and the label holds no sentence end. `없음: 테스트가 깨진다` is a finding. At most 100 per
  report.
- **Paths**: a token of ASCII letters, digits and `_ . - /` counts as a file path when it has a `/` and either sits
  in backticks, ends in `/` or ends in an extension (`src/app/x.py`, `src/app/modules/media/`); without a `/` only
  when it ends in a common source or config extension (`hooks.py`, `config.toml`, but not `os.path` or
  `hooks.process`). A `:12`, `:12:5` or `#L12` suffix and a leading `./` are dropped. A path is tagged as the
  file it names in the repository (below, "Which reports are recorded"), relative to the working tree holding it,
  symlinks resolved: an absolute path in a linked worktree, also one under `.claude/worktrees/`, is tagged from that
  worktree, and `alias/app.py` through a symlink to `src/` is `src/app.py`. A relative path is read from the
  working tree the session is in, else from the session's folder, whichever has it as a file of the repository
  (`handlers/auth.py` from `services/api` is `services/api/handlers/auth.py`); one that names nothing there keeps
  the tag it was written with. An absolute path outside the repository gets no tag. A path with `..` never counts. Paths come
  from the item's own text, or from its details when the text names none.

### What is recorded

One claim per distinct finding:

```
kind       observation
statement  the item's text (whitespace collapsed; cut at 500 characters)
tags       out-of-scope
           piece:<piece>     when the run recorded attempts (exp run / exp record) of exactly one piece; else
                             the piece the report's commit names (DONE <sha> or commit: <sha>, then its
                             Benchbook-Piece trailer, a piece: line or the one branch at it), the piece the
                             automatic re-run of the same report verifies
           mod:<name>        each mod:<name> the item's text writes itself (never inferred from a path)
           file:<path>       each path the finding names, repository-relative, up to 10
payload    {"text", "details", "file", "piece", "heading",
            "source": {"session_id", "event", "agent_id", "agent_type", "tool_name"}}
author     hook (the agent of BENCHBOOK_TOKEN when the hook runs under a token)
```

`payload.source` says which subagent reported the finding, also when the author is a token's agent.
`payload.file` is the first path, the one the dedup key uses. The report itself is stored once as a source
(`uri` `subagent-report:sha256:<sha256 of the report text>`, title naming the subagent type, agent and session) and
linked `supports` to every finding it names. The report text itself stays in the auto-captured note.

**One finding, one claim.** The dedup key is
`sha256("benchbook:out-of-scope\0" + file + "\0" + normalised text)`, where file is the first path ("" for none) and
the text is normalised by dropping backticks and `**`, then as every claim statement is (NFKC, lower case,
whitespace collapsed, punctuation at both ends dropped). It is stored as the claim's `statement_hash`, so it never
changes between releases. It does not include the author: when a second report, from any subagent or token, names
the same finding, its report source is linked `supports` to the existing claim instead of creating another, and
`n_support` in `v_claim_status` counts the reports that named it. The same item twice in one report is one finding,
and a retried report finds its source, claims and links again. So the number of out-of-scope claims equals the
number of distinct items across the reports.

### Deciding

The ledger's existing statuses carry the decision; there is no status of its own for findings. Both decisions are
for an orchestrator or a human (`--as human` in local mode; under a token, the lead's own token and no `--as`), need
an oracle and a rationale of at most 1000 characters, and no evidence (only `verified` requires that).

```bash
# accepted: supported, with the follow-up issue linked as a source
benchbook finding accept c:1a2b3c4d --issue https://github.com/org/repo/issues/12 --oracle human --as human

# rejected: refuted (final in the claim state graph)
benchbook decide c:1a2b3c4d refuted --oracle human --rationale "intended: uploads retry forever by design" --as human
```

`benchbook finding add "..." [--file PATH] [--piece P]` records a finding the lead found itself (or one a worker
gave in a message) as a one-item "Out of scope" report, with the same key and dedup as a report's, and a
`finding noted by <agent>` source.

`benchbook finding accept` exists because no other command links a follow-up issue: it adds the issue URL as a source
(title "follow-up issue"), links it `cites` to the finding, and decides `supported` with that source as the
decision's evidence and the rationale `accepted, follow-up <url>` unless `--rationale` says otherwise. It refuses a
claim without the `out-of-scope` tag and a finding that is already decided, before anything is written. An agent
lead deciding on its own judgement passes `--oracle llm_judge`.

### Reading open findings

A finding is open while nobody has decided it: status `proposed` (or `inconclusive`, which decides nothing).
Accepted and rejected findings drop out. The open findings of one module, by the module's tag or by its path
prefix, in one `benchbook sql` statement:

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
