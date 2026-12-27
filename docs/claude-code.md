# Claude Code

## What happens in a session

| when | what benchbook does |
|---|---|
| a session starts, resumes or is compacted | gives the brief for what this branch changed (at most 1,500 tokens): verified pieces and how they were checked, re-runs nobody decided, "reported done, not re-run", discarded approaches, open findings, occupied paths. It is also written to `.benchbook/STATE.md` |
| right before compaction | asks the summary to keep the record ids and statuses verbatim |
| a subagent reports `DONE <sha>` | re-runs the declared checks on that commit in a clean worktree, in the background, as `rerun@<host>` (an orchestrator, so a pass decides `verified`) |
| the next prompt, Bash call or agent result | delivers the outcome once: `benchbook: media-upload a1b2c3d: re-run passed (2 checks, 14.2s), tests not weakened, checked: re-run (c:7f3a91c2)` |
| the lead runs `git merge` on a reported commit | waits up to 30 s for that commit's re-run and denies the merge once unless it passed cleanly (the merge gate) |
| an agent runs a declared check in Bash | records the run against the piece and the commit |
| an agent marks a task completed on a piece's branch (`piece start`) | keeps it open until every declared check has a passing run at HEAD, and says which command to run |
| recording breaks (a dead report, hook failures) | starts the brief with `benchbook: recording stopped: ...` and the fix |

The brief at session start and after compaction is experimental ([results](results.md)). The re-run of a reported
commit and the weakened-test guard do not depend on it.

Hooks never write to stderr and always exit 0, except the completion gate, which exits 2 with a message on stderr to
keep a task open. Outside a benchbook project they leave without touching the database. A `benchbook-worker` final
report of over 600 characters that cites a record the run wrote is sent back once to be rewritten as one sentence and
every id; the long one is kept as a note tagged `sent-back`.

## Install

```bash
uv tool install benchbook
benchbook install --no-cli          # the marketplace and the hook plugin; --mcp adds benchbook-mcp
```

`benchbook install [--harness claude-code|codex|cursor|gemini] [--mcp] [--no-cli] [--dry-run]` installs the CLI at its
own version under the interpreter it runs on, adds the `Jake-Network/benchbook` marketplace and installs the hook
plugin `benchbook@benchbook`. `--mcp` adds `benchbook-mcp@benchbook` and `--dry-run` prints the steps. Without a
`claude` command it prints the plugin steps for you to run. For `codex`, `cursor` and `gemini` it merges that
harness's manifest into the user-level file instead ([harnesses](harnesses.md)).

`benchbook uninstall` removes the installed plugins (also the pre-rename `assay@assay`), each in its scope, benchbook's
entries in the Codex, Cursor and Gemini CLI manifests, the state directory (spool, logs, notes), and this checkout's
`.benchbook/` when git tracks nothing there. A plugin installed for another checkout or in the project scope is only
named. `--purge` also removes the embedded database once its server has stopped.

The hooks and the MCP server are separate plugins so the hook plugin costs no tokens per turn.

### PATH and the data directory

Claude Code starts `benchbook mcp` and `benchbook hook` from its own PATH. If `command -v benchbook` finds nothing in
a new terminal, run `uv tool update-shell` once, open a new terminal and restart Claude Code. Until then every hook
is skipped, which `benchbook doctor` reports as `hook cli`.

On macOS the embedded database lives in `~/Library/Application Support/benchbook/pg`. To keep it elsewhere set
`BENCHBOOK_DATA_DIR`, and set it in Claude Code's `settings.json` `env` too: the CLI, MCP server and hook must see the
same value.

### Updating

Claude Code keeps an installed plugin version until you update it. After pulling a new benchbook, update the plugin as
well and restart Claude Code:

```bash
claude plugin marketplace update benchbook && claude plugin update benchbook@benchbook
```

Bump `version` in `integrations/claude-code/.claude-plugin/plugin.json` whenever a file under
`integrations/claude-code/` changes; an install of the same version does not pick the change up.

### From a checkout

```bash
uv tool install --from /path/to/benchbook benchbook
claude plugin marketplace add /path/to/benchbook
claude plugin install benchbook@benchbook             # hooks only
claude plugin install benchbook-mcp@benchbook         # optional: MCP server, worker subagent, lead skill
```

For development, `claude --plugin-dir integrations/claude-code --plugin-dir integrations/claude-code-mcp` loads both
without installing.

### Install by hand (no plugin)

```bash
cp integrations/claude-code/manual/.mcp.json .mcp.json
mkdir -p .claude/agents .claude/skills
cp integrations/claude-code/manual/agents/benchbook-worker.md .claude/agents/
cp -r integrations/claude-code-mcp/skills/benchbook integrations/claude-code-mcp/skills/benchbook-lead .claude/skills/
```

Merge `integrations/claude-code/manual/settings.hooks.json` into `.claude/settings.json`. The skill is then
`/benchbook-lead`. The manual worker file is separate because the tool names differ
(`mcp__plugin_benchbook-mcp_benchbook__*` vs `mcp__benchbook__*`).

## Doctor

Run `benchbook doctor` in the project directory. It checks the build, Python (3.11 or newer), the database and schema,
the project config, then what Claude Code needs. Each failing check prints the command that fixes it:

| check | fails when |
|---|---|
| `checks pin` | `.benchbook/config.toml` no longer matches the project's newest pin, so `check verify` runs the old declarations ([pins](code-verify.md#checks-pinned-in-the-ledger)) |
| `benchbook on PATH` | `benchbook` is not on the PATH Claude Code inherits |
| `claude code plugin` | `benchbook@benchbook` is not installed or not enabled (a manual install with `.mcp.json` passes) |
| `plugin hooks` | a plugin enabled in this checkout is older than the hooks this build needs |
| `assay command` | a plugin, hook or MCP server still calls `assay` ([below](#installs-from-before-the-rename-assay)) |
| `hook cli` | the plugin's script found no `benchbook` on PATH and skipped hooks |
| `BENCHBOOK_DATABASE_URL`, `BENCHBOOK_DATA_DIR`, `BENCHBOOK_PROJECT` | the shell value selects a different database or project than the `env` in Claude Code's settings |
| `hook failures` | `hook.log` has failures from the last 24 hours, or the spool holds reports in `dead/` or queued for over 5 minutes |
| `harness hook input` | another harness's hook sent input benchbook cannot read ([harnesses](harnesses.md#doctor)) |

Without `~/.claude` the Claude Code checks are skipped. An install from before the rename adds lines that pass and
name the command that moves each ([below](#installs-from-before-the-rename-assay)).

## The plugins

The hook plugin (`integrations/claude-code/`, `benchbook@benchbook`) runs every hook as
`"${CLAUDE_PLUGIN_ROOT}/bin/benchbook-hook" EVENT`, which runs `benchbook hook EVENT` from PATH; without benchbook it
notes one line in `${CLAUDE_PLUGIN_DATA}/missing-cli` and exits 0.

| event (matcher) | `benchbook hook ...` | timeout |
|---|---|---|
| SessionStart | `session-start` | 10 s |
| PreCompact | `pre-compact` | 10 s |
| UserPromptSubmit | `notes` | 5 s |
| PreToolUse (Bash, `if: "Bash(git merge *)"` and `if: "Bash(git cherry-pick *)"`) | `bash-start`, the merge gate | 45 s |
| PreToolUse (`Agent\|Task`) | `agent-start` | 5 s |
| PostToolUse and PostToolUseFailure (Bash) | `bash-result` | 5 s |
| PostToolUse (`Agent\|Task`) | `agent-result` | 5 s |
| PostToolUse (`SubagentHandback`) | `subagent-handback` | 5 s |
| PostToolUse (`^(?!(Bash\|Agent\|Task)$)`) | `notes` | 5 s |
| SubagentStop (every subagent) | `subagent-stop`, then `agent-result` | 5 s each |
| TaskCompleted | `task-completed`, the completion gate | 30 s |

The MCP plugin (`integrations/claude-code-mcp/`, `benchbook-mcp@benchbook`) contains:

| file | what |
|---|---|
| `.mcp.json` | the `benchbook` MCP server (`benchbook mcp`, stdio) |
| `agents/benchbook-worker.md` | worker subagent: worker tools only (no `benchbook_decide`, `benchbook_create_tasks`, `benchbook_cancel_task`) |
| `skills/benchbook/SKILL.md` | rules for any agent using the ledger |
| `skills/benchbook-lead/SKILL.md` | the lead loop, `/benchbook-mcp:benchbook-lead <goal>` |

## The loop

1. `benchbook init` (or the lead does it): goal, metric, direction. `lead` is the orchestrator, `human` is you.
2. The lead creates 4-8 tasks with `spec.config_space` and tags.
3. It launches K `benchbook-worker` subagents with a two-sentence prompt: their agent name and "take a task".
4. Workers: `benchbook_next_task` -> `benchbook_brief` -> for each evaluation one Bash command,
   `benchbook --agent worker-<n> exp run --config '<json>' --seed <n> -- <command>`, which checks the ledger, runs
   the command and records the result ([its output](sdk.md#check-run-and-record-in-one-command)) -> claims with
   evidence -> `benchbook_complete_task`; final message a short summary + ids. Without a shell they call
   `benchbook_check_tried` before and `benchbook_record_experiment` after each evaluation instead.
5. The lead reads `benchbook_status` and `benchbook_brief` (and `benchbook_sql`), decides claims, plans the next round.

You can decide as the human from a terminal: `benchbook decide c:1a2b3c4d verified --oracle human --rationale "..." --evidence e:...,e:... --as human`.

The MCP server starts before a project exists; after `benchbook init` its next ledger call opens the new project.

## The result-capture hook

When a `benchbook-worker` subagent stops, `benchbook hook subagent-stop` reads its final message (or its
`SubagentHandback`). A report that cites no experiment or claim the run itself wrote is captured as a `note` claim
tagged `auto-captured`.

`BENCHBOOK_HOOK_AGENTS` (comma separated, default `benchbook-worker`, with or without a plugin prefix) decides which
subagents are captured; `*` captures every one. To capture your own worker types too, set
`BENCHBOOK_HOOK_AGENTS=benchbook-worker,implementer` in your shell and in the `env` of Claude Code's `settings.json`.
Out-of-scope findings in reports (`[report] agents`, `[report] out_of_scope_heading`) are in docs/code-findings.md.

The hook writes the report to a local spool and exits 0; a detached processor writes it to the database. Reports it
cannot record move to the spool's `dead/` folder. After an outage or a fix, `benchbook hook replay` retries pending and dead reports in the
foreground. `~/.local/state/benchbook/hook.log` has the capture and retry status, and the code brief opens with a
recording warning and the replay command while reports are dead or overdue (docs/code-brief.md, "The brief").

## Declared checks: the Bash hook and the completion gate

In a project with `[checks]` in `.benchbook/config.toml` (the code pack, docs/code.md) these hooks record the
implementers' check runs, hold the lead's merge of a reported commit until its re-run, and hold a piece's task open
until its HEAD passes. None needs the agent to type a benchbook command.

### `benchbook hook bash-start` (PreToolUse on Bash, `git merge` and `git cherry-pick` only): the merge gate

When the lead (not a subagent) merges or cherry-picks a commit that a report queued a re-run for in this session, the
hook waits up to 30 s for that re-run's verdict. A clean verdict (`re-run passed`, `tests not weakened`) lets the
command run and is given to the lead as `additionalContext`; any other verdict, or none within 30 s, denies the call
once with the verdict as the reason. Running the same command again goes through. A range (`a..b`) is not held.

The reason ends with what the lead can run:

| verdict | the hold message |
|---|---|
| none within 30 s | wait for the line; if none comes, `benchbook --agent lead check verify <piece> <sha> --reported-by <reporter>`, which re-runs and decides |
| `re-run failed` (also `then passed on a retry`, docs/code.md) | if a failure is not the piece's, `benchbook --agent lead decide e:<failed run> invalidated --oracle <environment\|human> --rationale "..."` and then that `check verify`; otherwise the implementer fixes it, or a person decides |
| `tests weakened ... needs review` | a person decides (`benchbook decide <claim> verified\|refuted --oracle human --as human --evidence <attempt ids> --rationale "..."`) |
| `the claim is retracted` or `refuted` | the implementer fixes it and reports a new commit |

### `benchbook hook bash-result` (PostToolUse and PostToolUseFailure on Bash)

For the lead the hook first delivers the session's pending notes. Then it compares the command with each declared
check, reading config.toml and nothing else:

- Both are split into words the way the shell would, so quoting does not matter. Leading `VAR=value` assignments are
  dropped. One leading `cd DIR &&` is allowed.
- The remaining words must be equal: extra arguments (`-k upload`, `-x`) are a different command.
- A redirection the run adds may only send stdout or stderr to a file or to each other (`> out.txt`, `2>&1`), so
  `uv run pytest -q > out.txt 2>&1` is the check. Any other added redirection makes the run `unrecordable`.
- The check must run from the repository root.

A `direct` match is recorded as an attempt with `via = "bash-hook"`; `benchbook check run NAME` records itself. A
check inside a pipeline or list (`check | tail`), in the background, without an exit code, piece or commit, or a raw
pass of a `junit = true` check is `unrecordable`: observed in `observed.jsonl` (docs/code-brief.md, "Record
coverage"), not recorded. The agent then gets a one-time hint with the command that records it:
`set -o pipefail; benchbook --agent NAME check run <check> 2>&1 | tail -20`.

A failed attempt gets a failure signature from the error text (docs/code-verify.md, "Failure signatures"); the output
is never stored. A command that is not a declared check leaves nothing behind.

### `benchbook hook task-completed` (TaskCompleted)

`TaskCompleted` fires when an agent marks a task completed, and exit code 2 keeps it open. The hook finds the piece
(`BENCHBOOK_PIECE`, else the branch when `piece start` made it a live piece) and asks the ledger whether every declared
check has a passing attempt for that piece at HEAD from a clean checkout. Runs from `check run`, the Bash hook and
`check verify` all count. When one is missing it exits 2 with, for example:

```
benchbook: piece media has no passing run at HEAD 1a2b3c4d5e6f of: unit (not run), lint (its run failed).
Run this from /path/to/checkout, then mark the task completed again:
  benchbook check run unit --piece media && benchbook check run lint --piece media
```

It lets the task close (a `task-completed: allowed: ...` line in `hook.log`) when there is no piece to check, such as
the base branch or a branch with no live piece, and when benchbook itself fails, so a broken benchbook never holds
every task open. Every task completion in a
piece's checkout is gated, the agent's own to-do items included; one passing run of each check at HEAD opens all of
them until the next commit.

### Under a token

With `BENCHBOOK_TOKEN` the hooks work the same, and the processor records as the token's agent. Each token has its own
spool: replay an entry under the token it was queued with. After `benchbook agent add NAME --rotate`,
`benchbook hook replay` under the new token adopts the old token's entries. Tokens:
[docs/multi-machine.md](multi-machine.md#per-agent-tokens).

## The boundary hooks

The same startup brief and pending notes are available on Codex, Cursor, Gemini CLI, OpenCode V2 and Pi
([harnesses](harnesses.md)). `benchbook statusline` prints a one-line summary of verified pieces and open findings.

| hook | event | what it prints |
|---|---|---|
| `benchbook hook session-start` | SessionStart (every source) | the brief for this branch (`brief --here`) as `additionalContext`; nothing when it is empty |
| `benchbook hook pre-compact` | PreCompact | one paragraph of at most 1,000 characters, "Keep these ids and statuses verbatim in the summary: ...", on stdout |
| `benchbook hook notes` | UserPromptSubmit; PostToolUse of every tool but Bash, Agent and Task | re-run outcomes queued for this session, once, to the lead only |
| `benchbook hook agent-start` | PreToolUse (Agent or Task) | nothing; queues the start of a [planned piece](code-plan.md)'s subagent. `agent-result` queues its launch and its end, `notes` its resume (SendMessage). A subagent that ends before its transcript is written, while a planned piece's call is open, is queued when that call returns, at the lead's next prompt, or by `session-start` when its session is gone. `notes` also queues at a prompt that a call was never answered. Each of these is of the project and the ledger's writer it began under; a session that went on in another leaves it alone |
| `benchbook hook agent-result` | PostToolUse (Agent or Task), SubagentStop | queues a re-run when a report names its commit and piece, and says so once |

- **STATE.md.** Each brief is also written to `.benchbook/STATE.md` for harnesses without hooks and for people.
- **Time limit and fallback.** The ledger has 5 seconds to answer. When it cannot, SessionStart supplies the last
  STATE.md for the same project and database.

## Boundary hooks: what Claude Code does

The hooks rely on the inputs and outputs below. "documented" is from the hook reference
(code.claude.com/docs/en/hooks, read 2026-11-22); `scripts/qa_boundary_hooks.sh` (MANUAL_QA.md, scenario 5) checks
them on a real session, and "observed" holds what it saw with the Claude Code version. The fixtures in
`tests/fixtures/hooks/` are its inputs with ids, paths and text replaced, except `post_tool_use_agent.json`, the
documented example.

| question | documented | observed (Claude Code version) |
|---|---|---|
| SessionStart `source` values | `startup`, `resume`, `clear`, `compact`, `fork` | `startup`, `resume`, `compact` (2.1.330) |
| SessionStart `additionalContext` reaches the model, also after compaction | yes | yes (2.1.330) |
| PreCompact input | `trigger` (`manual`/`auto`), `custom_instructions` | as documented, plus `prompt_id` (2.1.330) |
| PreCompact stdout | instructions for the compaction summary, cut at 10,000 characters | followed. Compaction also ends with a SubagentStop whose `agent_type` is `""` (2.1.330) |
| PostToolUse on the Agent tool | `tool_name` `Agent`; `tool_response.status` `completed` or `async_launched` | `Agent`; a background report comes as SubagentStop, then a UserPromptSubmit `<task-notification>`; a foreground one as SubagentStop, then PostToolUse, `completed` or `async_launched` (2.1.332) |
| UserPromptSubmit when a background subagent reports | fires | once per finished agent (2.1.330) |
| PostToolUse (Bash) `additionalContext` reaches the model | yes | yes (2.1.330) |
| Both plugins load from repeated `--plugin-dir` | not documented | yes (2.1.330) |
| TaskCompleted on a feature branch | the hook decides | allowed without a live piece; held after `piece start`, and the model quoted the message (2.1.330) |
| A subagent's `DONE <sha>` | not documented | the claim `verified` by `rerun@<host>`, delivered once (2.1.330) |
| MCP tool prefix of the `benchbook-mcp` plugin | `mcp__plugin_<plugin>_<server>__` | `mcp__plugin_benchbook-mcp_benchbook__`; the server connects during the first turn (2.1.330) |
| A subagent's hook inputs (scenario 6) | not documented | the lead's `session_id` and an `agent_id` (2.1.332) |
| PreToolUse with `if: "Bash(git merge *)"` (the merge gate, scenario 7) | `if` filters by permission-rule syntax; a deny's reason is shown to Claude | ran only for `git merge`; the deny reason and the allow's `additionalContext` reached the model (2.1.332). `git cherry-pick` not observed yet |

## Installs from before the rename (assay)

benchbook installs no `assay` command, so the `assay@assay` plugin, `assay hook` entries and an `assay mcp` server from
before the rename do not start. `benchbook doctor` fails as `assay command` for each it finds and prints the fix.

**The plugin.** doctor prints these steps with the folder and the scope filled in. For the project scope:

```bash
cd /path/to/checkout
claude plugin marketplace add Jake-Network/benchbook --scope project
claude plugin install benchbook@benchbook --scope project && claude plugin install benchbook-mcp@benchbook --scope project
claude plugin uninstall assay@assay --scope project   # only after both installs succeeded
```

Then restart Claude Code, and run `uv tool uninstall assay` if `uv tool list` has the old build: it would make a
second, empty `assay` schema that benchbook refuses to open.

**An MCP server.** In the file doctor names, rename the server and its command from `assay` to `benchbook`.

`ASSAY_*` variables, `.assay/` and the old data and state directories are still read. To move to the new names:

```bash
git mv .assay .benchbook                         # in each repository (plain mv when the folder is not committed)
benchbook db stop && mkdir -p ~/.local/share/benchbook && mv ~/.local/share/assay/pg ~/.local/share/benchbook/pg
mv ~/.local/state/assay ~/.local/state/benchbook   # with no Claude Code session running
```

On macOS `benchbook doctor` prints the data directory command. Rename `ASSAY_*` to `BENCHBOOK_*` in your shell profile
and in Claude Code's `settings.json` together.

## Other MCP clients (Codex, ...)

See `integrations/agents-md/AGENTS.md`: the same rules, runtime-neutral, and an MCP config example. The hooks also
come as manifests for Codex, Cursor and Gemini CLI and as extensions for OpenCode and Pi ([harnesses](harnesses.md)).
