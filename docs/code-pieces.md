# Coding work: pieces and path occupancy

Part of [the code pack](code.md).

## Path occupancy

Two pieces that change the same file end in a merge conflict. Before a piece starts, the agent that will work on it
declares the paths it will change; a second piece whose paths overlap a live one's is refused, and the refusal names
the first piece's task id.

```bash
benchbook piece start media-upload --paths 'src/app/modules/media/*' --paths 'tests/media/test_upload.py' \
    [--tags mod:media] [--lease 7200] [--base REF] [--check NAME=CMD]
benchbook --agent lead piece base media-upload REF
benchbook piece list [--tags mod:media] [--all-paths]
benchbook piece done media-upload [--failed] [-m "merged in #42"]
```

Exit codes: 0 done, 1 a user error (a bad glob, no `--paths` on a first start, nothing to release), 2 refused:

```
error: t:3f2a91c0 by impl-a already holds these paths (paths): src/app/modules/media/upload.py and its
src/app/modules/media/* (both match src/app/modules/media/upload.py): piece media-upload
```

**A piece is a task** tagged `intent`, `piece` and `piece:<name>`, held by the agent that ran the command. While it is
live, its branch is gated by the Claude Code completion gate (docs/claude-code.md): a task completed there needs a
passing run of every declared check at HEAD. A branch with no live piece is not gated.

**The base of a stacked piece.** `piece base <piece> <ref>` (or `piece start --base <ref>`) records the commit the
piece branches from, so every guard run of the piece compares against it instead of `[guard] base`. Only an
orchestrator or a human can record it ([Stacked pieces](code-verify.md#stacked-pieces)).

**What a piece occupies.** Globs are read as in `[guard]`, from the repository root, and expanded once at start
against `git ls-files`. A glob that matches no tracked file, or more than 200, is kept as a glob and also covers new
files. To reserve a file you will create, name it in `--paths`. Two pieces overlap when some path could match an
entry of each; when unsure the check refuses. A piece name another agent holds is refused too.

**How long it lasts.** While the lease is live: 7200 seconds by default (`--lease`).

- *Renew:* run `piece start <piece>` again as the same agent. Without `--paths` it keeps the paths; with `--paths` it
  replaces them (checked again). Tags are fixed at the first start. `benchbook task heartbeat <task>` also renews.
  Once a lease has run out, `piece start` starts a new piece through the overlap check.
- *Release:* `piece done <piece>` by the holder marks the task done (`--failed`: failed). A lead running it on another
  agent's piece cancels it, for instance after merging. `check verify` does not release a piece.
- *Expire:* when the lease runs out the paths are free.

**Who holds what.** `piece list` prints each live piece with its holder, time left, tags and paths. The same rows are
in the view `v_inflight`, so a brief can show occupied paths per module:

```
SELECT spec ->> 'piece' AS piece, agent, lease_left_s, spec -> 'paths' AS paths
FROM v_inflight WHERE is_intent AND tags @> ARRAY['mod:media']
```

**Under tokens** (`benchbook_writer` login) the piece is the token's agent's: only that agent can renew it or mark it
done, and a lead's token can cancel it. Workers need `settings.worker_intents` (JSON `true`), which
`init --pack code` sets; otherwise a lead starts the pieces itself
([multi-machine.md](multi-machine.md#what-it-prevents-and-what-it-does-not)). The overlap check runs in the SDK, not in
the database: it prevents accidental collisions between agents that use benchbook, not a writer that bypasses it with
its own SQL.

From the SDK the same check is available to any intent: `create_intent(..., exclusive_paths=["paths"])` and
`update_intent(..., exclusive_paths=["paths"])`.
