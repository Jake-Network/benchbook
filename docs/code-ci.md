# Coding work: CI evidence and the PR summary

Part of [the code pack](code.md).

## CI evidence and the PR summary

The GitHub Action in [integrations/github-action](../integrations/github-action/README.md) runs `check verify` for
each piece a pull request completes, on a machine the implementer does not control, and keeps one comment on the pull
request that says which completions an independent re-run confirmed. The logic is in three commands, which run
anywhere:

```bash
benchbook pr pieces --base BASE [--head HEAD] [--claims] [--whole-as NAME]   # piece<TAB>commit[<TAB>reporter<TAB>claim]
benchbook pr summary --base BASE [--head HEAD] [--run-url URL] [--whole-as NAME]   # the markdown, starting with the marker
benchbook pr comment --repo OWNER/NAME --pr N --body-file F [--author LOGIN] [--update-only]
```

**Pieces.** A commit names the piece it completes with the trailer `Benchbook-Piece: <piece>` (one commit may carry
several). For each piece named in `BASE..HEAD`, the piece's commit is the last commit carrying its trailer.
`--claims` adds the reporter ([Who the implementer is](code.md#who-the-implementer-is)) and the id of the completion
claim for that piece at that commit (`-` for none).

**The action's run**, per piece: `check verify <piece> <commit> --no-decide` with the run's URL as trace ref, and
`--claim` when a claim exists. Without a claim the piece shows as *not reported*: CI never reports a completion on
someone's behalf. The job fails when a re-run failed a check. A rebased pull request has new commit ids, so its pieces
need reporting again.

**Without a ledger** (no `database-url`) the action uses a ledger for the workflow run only, with
`--whole-as pr-<number>`, so the head is re-run as one piece reported by the pull request's author. The checks still
come only from the config committed at the merge-base ([Set up](code.md#set-up)); the action's README, "Without a
ledger", says what this can show.

**The summary**, per piece: the state, the runs of its commit, the number of discarded approaches, the open
out-of-scope findings tagged with the piece, and whether tests changed. The states, checked in this order:

| state | when |
| --- | --- |
| **verified** | the claim is `verified`; or no run of the commit failed or weakened tests, and a passing run by an agent other than the implementer satisfies the pack's re-run rule (shown with the claim's status: CI records, a lead decides). |
| **re-run disagrees** | the claim is `refuted` or `inconclusive`, or a finished run of the commit failed a check. |
| **claimed only** | a claim exists and none of the above. |
| **not reported** | the ledger has no completion claim for the piece at that commit. |

Names and paths are escaped so nothing renders as HTML, a link or a mention.

**The comment.** `pr comment` updates the first comment whose body starts with `<!-- benchbook-summary -->` (by
`--author`, when given) and deletes further marked comments by that author; with none it creates one, unless
`--update-only`. A marked comment by someone else is never taken.

**Identity.** Who the action's records are by and when it may decide: the action's README, "Who the re-runs are by".
