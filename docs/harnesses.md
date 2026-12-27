# Hooks across coding harnesses

The [Claude Code plugin](claude-code.md) shares its boundary brief, pending notes and check recorder with other
harnesses. `benchbook install --harness codex|cursor|gemini` merges a harness's manifest into its user-level file;
to install in one project instead, follow [Codex](../integrations/codex/README.md),
[Cursor](../integrations/cursor/README.md) or [Gemini CLI](../integrations/gemini/README.md).
[OpenCode](../integrations/opencode/README.md) and [Pi](../integrations/pi/README.md) use native project extensions.

## At a glance

| harness | install | brief at session start | notes after tools | check runs recorded |
|---|---|---|---|---|
| Claude Code | `benchbook install` | SessionStart, also after compaction | UserPromptSubmit, PostToolUse | Bash |
| Codex | `benchbook install --harness codex` | SessionStart, also after compaction | PostToolUse | Bash, when the output carries the exit code |
| Cursor | `benchbook install --harness cursor` | sessionStart | postToolUse, postToolUseFailure | Shell |
| Gemini CLI | `benchbook install --harness gemini` | SessionStart | AfterTool | `run_shell_command` |
| OpenCode V2 | copy [index.ts](../integrations/opencode/README.md) | first model request | next model request | `shell` |
| Pi | copy [benchbook.ts](../integrations/pi/README.md) | before the first agent turn | tool results | `bash` |

The automatic re-run after a report is Claude Code only. Elsewhere, `benchbook check verify` does the same.

Shell checks go through the same match, spool and attempt paths as on Claude Code. An unknown exit code is observed
as `unrecordable`. The output passes through memory to compute a failure signature; the ledger and spool store only
the signature and check metadata.

For a harness without compatible hooks, add this line to the project's `AGENTS.md`:

> Read `.benchbook/STATE.md` at session start when the file exists.

**Sources.** Each field benchbook reads is quoted from the harness's documentation (read on 2026-11-21 unless a
section says otherwise): codex_hooks.md, cursor_hooks.md and gemini_hooks_ref.md are the hook references,
codex_context.rs and gemini_shell.ts Codex and Gemini CLI source files. Each section links the official page.

## How the hook learns its harness

The manifest's command carries it: `benchbook hook bash-result --harness codex` (also `--harness=codex`). Without
the option the hook reads Claude Code's input. An unknown name is a line in `hook.log`; the hook still exits 0. The
hook does not guess the harness from the input: Codex and Claude Code both name the shell tool `Bash`.

## Claude Code: where a subagent worked

To decide whether a report's out-of-scope findings belong to the session's repository
([code-findings](code-findings.md#which-reports-are-recorded)), the processor reads the subagent's transcript
(`agent_transcript_path`) for its successful `Edit` and `Write` calls and their `file_path`. Claude Code hooks
reference (https://code.claude.com/docs/en/hooks, read on 2026-12-07), "PreToolUse input": "For the file tools
`Write`, `Edit`, and `Read`, `tool_input.file_path` is always absolute". A Windows path (backslash separators)
counts for nothing. `NotebookEdit` is not read: the reference does not name its path field. A failed call
(`is_error`) is not counted.

## Claude Code: REPL mode transcripts

The capture hook reads a subagent's transcript for the receipts of its own writes (ids an `exp run`, `exp record`
or MCP `propose_claim`/`record_experiment` returned), so a report citing them is not captured again as a note.
Claude Code does not document the transcript format; the shape below is what Claude Code 2.1.345 wrote, kept as
`tests/fixtures/transcripts/repl_worker_a.jsonl` and `repl_worker_b.jsonl`.

In REPL mode each tool call is a pair of rows marked `"isVirtual": true`: an assistant `tool_use` whose id starts
with `repl_`, and a user row with its `tool_result`. A successful call's `content` is empty and its output is in the
row's `toolUseResult` (a JSON string for an MCP tool, an object with `stdout` for Bash). The hook reads `content` when it is not empty, otherwise `toolUseResult` (`hooks/citations.py`,
`_result_text`), and takes the last receipt-shaped line. A Bash line counts as a benchbook write only when it is the
one benchbook command, optionally after one `cd DIR &&` and before one `2>&1`; a pipe, `;` or other redirect could
change the output, so such a line is not read.

## Claude Code: whose report it is

The automatic re-run reads when the reporting agent's run started from its transcript
([code-verify](code-verify.md#a-done-at-a-commit-the-report-did-not-make)), so it needs the agent's id. SubagentStop
sends `agent_id`. The lead's PostToolUse for an `Agent` call does not document one, so benchbook reads the
undocumented `tool_response.agentId` because Claude Code 2.1.330 sent it (`post_tool_use_agent_async.json`, equal
to the `agent_id` in `subagent_stop_background.json`). The transcript is then
`<transcript_path without .jsonl>/subagents/agent-<agentId>.jsonl`. Without the id, a PostToolUse and a SubagentStop of the same type and text count as one report.

## Claude Code: when a planned piece's subagent starts

A foreground `Agent` call has its PostToolUse only when the subagent has ended, so `benchbook hook agent-start` reads the
call from PreToolUse. Claude Code hooks reference (https://code.claude.com/docs/en/hooks, read on 2026-12-27): PreToolUse
receives "`tool_name`, `tool_input`, and `tool_use_id`", and the `Agent` tool's input has `prompt`. PostToolUse has the
same `tool_use_id`, which pairs the two (2.1.358, `pre_tool_use_agent.json`). SubagentStart has the subagent's id but
neither its prompt nor the call, so it is not used.

## Claude Code: a long worker report

Claude Code hooks reference (https://code.claude.com/docs/en/hooks, read on 2026-12-01): SubagentStop receives
`stop_hook_active`; "Returning `decision: "block"` with a `reason` keeps the subagent running and delivers `reason`
to the subagent as its next instruction".

For a `benchbook-worker` report of over 600 characters besides its record ids that cites a record of its own run,
and only when `stop_hook_active` is false, the hook spools the report as a note and prints
`{"decision": "block", "reason": ...}`; the rewrite comes from the next SubagentStop. With `--harness` it never
answers this way. A report delivered through the `SubagentHandback` tool is not shortened: the hook captures it from
`PostToolUse` on `SubagentHandback`, since `last_assistant_message` then "is not the delivered report".

## Codex CLI

[Codex hooks reference](https://learn.chatgpt.com/docs/hooks)

**Manifest.** codex_hooks.md: "User | `$CODEX_HOME/hooks.json`" and "Trusted project | `.codex/hooks.json`";
"`timeout` is in seconds". Codex asks you to review and trust each hook before it runs.

**Boundary context.** `SessionStart` covers startup, resume, clear, fork and compaction ("`SessionStart` hooks that
match `source: "compact"` run before the next model request"). The hook returns
`hookSpecificOutput.additionalContext`; `PostToolUse` takes the same shape for pending notes and the
unrecorded-check hint.

**Shell result.** Shell commands and `exec_command` "Match as `Bash`"; "PostToolUse" "also runs after commands
that exit with a non-zero status". Fields read: `tool_name`, `tool_use_id`, `tool_input.command`, `tool_response`
("model-facing output"), `session_id`, `cwd`.

- Exit code: not a documented field. benchbook reads it from a `tool_response` string that starts with the header
  codex_context.rs builds (`Chunk ID:`, `Wall time: ... seconds`, `Process exited with code {exit_code}`, ...)
  before `Output:`. Output without that header (`exec_command` sends the output alone) or without `Process exited
  with code` is observed as `unrecordable`. Expect most Codex check runs to be observed and not recorded, and use
  `benchbook check run NAME` there.
- Duration, agent type and version: not in the input.

**Subagent report.** "SubagentStop": `agent_id`, "`agent_type` | `string` | Subagent type or profile",
"`last_assistant_message` | `string \| null` | Latest subagent assistant message, if available"; "Exit `0` with
no output is treated as success". The hook prints nothing. "the transcript format isn't a stable interface for hooks",
so benchbook does not read it and captures every report as a note.

**Completion gate: not wired.** No task-completed event is documented; whether a SubagentStop or Stop
`decision: "block"` can hold a piece open is to be confirmed.

## Cursor

[Cursor hooks reference](https://cursor.com/docs/hooks)

**Manifest.** cursor_hooks.md: "project level (`<project>/.cursor/hooks.json`) or in your home directory
(`~/.cursor/hooks.json`)", with `"version": 1`; `timeout` in seconds; `matcher` a regex, values include `Shell`.

**Boundary context.** `sessionStart.additional_context` is "Additional context to add to the conversation's initial
system context". Without `cwd` the hook takes the first workspace root. `postToolUse` and `postToolUseFailure`
accept `additional_context` for pending notes and the unrecorded-check hint. sessionStart "runs as fire-and-forget",
so a slow brief may miss the first model request.

**Shell result.** "postToolUse" example `"tool_output": "{\"exitCode\":0,\"stdout\":\"All tests passed\"}"`,
"`duration` | number | Execution time in milliseconds". "postToolUseFailure": "`failure_type` | ... `"error"`,
`"timeout"`, or `"permission_denied"`", plus `is_interrupt`.

- Exit code: `exitCode` in the parsed `tool_output`; the last output line from its `stdout`.
- Both events are wired, since which one a non-zero exit fires is not documented. On `postToolUseFailure`,
  `timeout` is recorded as a timeout; `error`, `permission_denied` and an interrupt are `unrecordable`.
- Working directory: `cwd`, else `tool_input.working_directory`, else `workspace_roots[0]`.
- Session: `conversation_id` ("Stable ID of the conversation across many turns"). Version: `cursor_version`, kept
  on each observation for doctor.
- The hook prints `{}`, since `failClosed` counts "no output" as a hook failure.

**Subagent report.** "subagentStop": "`subagent_type` | string | Type of subagent", "`summary` | string | Output
summary from the subagent". The summary is the report and the subagent type the agent type `BENCHBOOK_HOOK_AGENTS`
filters on; `workspace_roots` supplies the checkout. The transcript format is not read, so every report is captured
as a note.

**Completion gate: not wired.** No task-completed event is documented. Whether subagentStop's
`followup_message` can hold a piece open is to be confirmed.

## Gemini CLI

[Gemini CLI hooks reference](https://geminicli.com/docs/hooks/reference/)

**Manifest.** gemini_hooks_ref.md: "Hooks are defined in `settings.json` within the `hooks` object"; "`0`:
Success. `stdout` is parsed as JSON" (the hook prints `{}`).

**Boundary context.** `SessionStart` (startup, resume or clear) accepts `hookSpecificOutput.additionalContext`;
`AfterTool` accepts the same field for pending notes and the unrecorded-check hint. `PreCompress` "cannot block or
modify the compression process", so it is not used.

**Shell result.** "You can match any built-in tool (for example, `read_file`, `run_shell_command`)". "`AfterTool`":
"`tool_input`: (`object`) The original arguments", "`tool_response`: (`object`) The result containing
`llmContent`, `returnDisplay`, and optional `error`". Base input: `session_id`, `cwd`.

- Exit code: gemini_shell.ts builds `llmContent` as `Output: ...` followed by `Exit Code: N` only when non-zero.
  benchbook reads `Exit Code: N` as a failure with N, its absence (and no `Error:` or `Signal:` line) as exit 0, and
  a timeout message as a timeout; anything else, or text that does not start with `Output: `, is `unrecordable`.
- Working directory: `cwd`, joined with `tool_input.dir_path` when given.
- Tool call id, duration, version: not documented.

**Subagent report: not wired.** Worker reports are not captured.

## OpenCode V2

[Server plugin reference](https://opencode.ai/docs/build/plugins/server/), [Session.Info schema](https://opencode.ai/docs/api),
[tool hooks](https://github.com/anomalyco/opencode/blob/dev/packages/plugin/src/promise/tool.ts),
[shell tool](https://github.com/anomalyco/opencode/blob/dev/packages/core/src/tool/plugin/shell.ts)

**Boundary context.** The server plugin uses `ctx.session.hook("context")`, which "runs for the agent loop,
including tool-driven continuations". It adds the brief to `event.system` on the first model request and keeps that
snapshot for the session and checkout. Pending notes drain on the next context hook; the unrecorded-check hint is
queued as a note. The checkout is the session's `location.directory` and optional `subpath`.

**Shell result.** The `execute.after` hook gives `tool`, `sessionID`, `id`, `agent`, `input` and a `result` or
an error; the bridge adds its checkout as `cwd`. The shell tool takes `command` and optional `workdir`;
`result.output.exitCode` is "The exit code once the command has exited: 0 means success", and
`result.output.output` is the combined output. A null exit code (background or signalled) is unrecordable.

## Pi

[Pi extension reference](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md),
[bash tool](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/tools/bash.ts)

**Boundary context.** `session_start` is "Fired when a session is started, loaded, or reloaded." The extension uses
`ctx.cwd` and `ctx.sessionManager.getSessionId()` and returns the brief as a custom message from the first
`before_agent_start`. On `tool_result` it appends pending notes, and the unrecorded-check hint, to `content` and
keeps `structuredContent`.

**Shell result.** Pi gives `toolName`, `toolCallId`, `input`, `isError` and `structuredContent`. `bash` takes
`command` and emits `structuredContent.exit_code` and `structuredContent.output` on a process exit. A result
without a structured exit code is unrecordable.

## Doctor

`benchbook doctor` adds a `harness hook input` line once a non-Claude hook has observed a declared check run in the
last 24 hours. It fails when some of those inputs were not shaped as the documentation and the stored fixtures say
(the parsers in `src/benchbook/hooks/harnesses.py` define each shape). The line names the harness version that sent
them next to the fixtures' version; only Cursor's input carries one (`cursor_version`, fixtures of 1.7.2), the
others say "no version in its input". A Codex output without its exit code is the documented shape and does not count.

## Fixtures

`tests/fixtures/hooks/<harness>/` holds each harness's input for the run the Claude Code fixtures
(`post_tool_use_bash.json`, `post_tool_use_failure_bash.json`) describe, so `tests/test_harness_hooks.py` checks
that each yields the same attempt. Each fixture is built from the example input and field tables of the sections
quoted above; fields benchbook does not read keep the documentation's example values or a placeholder.

When a harness changes its hook input, add a fixture of the new shape next to the old one, teach its parser in
`src/benchbook/hooks/harnesses.py`, and update `FIXTURE_VERSIONS` when the new fixture carries a version.
