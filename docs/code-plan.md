# Coding work: the lead's plan

Part of [the code pack](code.md).

A lead that splits a request into pieces writes them down once with `benchbook plan add`. From then on
`benchbook plan` says which pieces can start, wait, need the lead or can be merged. Nobody sets a state: a subagent's
start and end, the re-run of its report and the merge change it, so a new session finds the plan as the last one left
it, also when that one was cut off.

```bash
benchbook --agent lead plan add <<'EOF'
parse-amount: parse_amount(text) -> Decimal | paths: shop/amounts.py, tests/test_amounts.py
  Accepts "$1,234.50" and "-4". Raises ValueError on anything else, with the text in the message.
sum-column: sum_column(rows, name) -> Decimal | paths: shop/columns.py | after: parse-amount
  Skips empty cells. An unknown column raises KeyError.
EOF
benchbook plan                                # the open pieces; --all: merged and cancelled ones too
benchbook plan show sum-column                # one piece with its requirements
benchbook --agent lead plan cancel sum-column -m "not needed"
```

`--json` gives the same as data.

## Writing a plan

- **One piece a line:** `name: goal | paths: a/*, b.py | after: other`. `paths` and `after` are optional, and a name has
  no comma. The goal is at most 300 characters.
- **The requirements are the indented lines below it,** at most 8,000 characters. Write all the request asks of the
  piece (signatures, formats, error cases): a later session has only the card.
- **`after` names pieces of the plan,** in any order. An unknown name or a cycle is refused.
- **`paths` are a note to the reader.** They occupy nothing; [`piece start`](code-pieces.md#path-occupancy) does.
- **Changing a piece** is `plan add` with the same name: one that differs is replaced, one that does not is left
  alone. Nothing is written when any line is refused.
- **A finished name is not used again.** What happened to a piece is found by its name, so a new goal or new
  requirements are refused for a piece that was ever verified or merged, also while a follow-up of it runs: give that
  work another name.
- **A result counts for the requirements it was begun under.** When the goal or the requirements change while a
  subagent works, its re-run waits or your own `check verify` runs, the result reads `needs you` and opens no later
  piece, merged or not. Launch the piece again, or verify the commit (again) if it does what the card asks now. A change
  of `paths` or `after` keeps it.
- **`cancel`** refuses a piece that another one still comes after. `benchbook task cancel` refuses every piece of the
  plan and names this command.

Only an orchestrator or a human writes the plan; every role can read it.

## Tying a subagent to its piece

The lead puts the line `piece: <name>` in the subagent's prompt. In Claude Code the hooks then record when that
subagent is launched, ends and is resumed ([claude-code.md](claude-code.md#the-boundary-hooks)), and its report counts
for that piece whatever its branch is called, unless the commit's `Benchbook-Piece` trailer or the report's own
`piece:` line names another. The prompt itself is not stored.

**One name for everything.** A recorded base (`piece base`, `piece start --base`) and pinned checks (`piece start
--check`, `check pin`) are looked up by the piece's name, and the re-run of a planned piece's report goes by the plan's
name. Use that name in those commands too, and for the branch when you use `piece start`.

Without the line the piece is never `running`, but its report still counts when it names the piece or its branch has
the piece's name. The other harnesses record no starts, so the same holds there.

## The states

A piece's state is that of its last try: the commit the subagent launched or resumed last gave as done, or one the lead
verified itself since. The verdict of an earlier try, however late it comes, does not stand for a later one. When an
earlier subagent is still at work, the note says `an earlier subagent has not ended`. `commit` in the JSON is the commit
the state is about.

```
plan: 4 open, 1 needs you, 2 merged
needs you  tax-rules   t:5b1e77a0  subagent ended without DONE
to merge   sum-column  t:c09d1f42  verified at 9c2f4e1
running    discounts   t:71aa03be  6m
blocked    invoice     t:e8d2465c  after tax-rules, discounts
(a piece's requirements: benchbook plan show NAME)
```

| state | when |
| --- | --- |
| `needs you` | its re-run failed, is not decided or gave no result for 30 minutes; its report was retracted, or was begun before the card changed; its subagent ended without `DONE`, has not ended for 2 hours, or was started in another session and never ended |
| `to merge` | its reported commit is verified and not in HEAD |
| `running` | a subagent of this session was launched for it and has not ended |
| `checking` | its commit is reported and the re-run has no result yet |
| `ready` | nothing it comes after is missing |
| `blocked` | a piece it comes after is neither verified nor merged |
| `merged` | HEAD has its reported commit, its patches (a cherry-pick) or its files as they were (a squash), and nothing is left to decide |
| `cancelled` | the lead took it out |

- **A piece can start once what it comes after is verified,** merged or not. While one is not merged the note says
  `merge <name> first, or branch from it`.
- **Merges are read from the checkout the command runs in.** Outside one, the first line says that merges are not known.
- **What the lead verifies itself** counts: `benchbook --agent lead check verify <piece> <commit>` replaces a subagent
  that ended without `DONE`, gave a wrong sha, was stopped or was never allowed to start. It can also go back to an
  earlier try's commit. For a planned piece the run goes to the piece's report of that commit, or to a new one; it needs
  no `--reported-by`. The choice counts from the moment the command starts and lasts while its run stands: once that run
  is invalidated, the last try speaks again. An invalidation with oracle `environment` says nothing against the commit
  and keeps the choice, for `check reverify` to run again. A run with `--no-decide` or `--checks` is no choice, nor is
  a link to someone's report. `check reverify` re-runs the last try's commit, and says so when that has nothing to
  re-run.
- **A call that was refused** reads `running` until the lead's next prompt, then the piece is what it was before.
- **A second launch** is counted in the note (`attempt 2`).
- **A session that was cut off** leaves its subagents without an end. The next session sees `started 12m ago in another
  session` and what to do about it. In a terminal, which has no session id, the session that launched last counts as the
  one at work.

## Where the lead sees it

- **The brief** opens with the plan's open pieces, at most 8 (pack.toml `[brief]` `plan`), what needs the lead first.
  The budget trims it last. A worker's brief leaves it out. A started piece without a record for 3 days is only
  counted, and so is one nobody started once the whole plan has been quiet that long.
- **A verification that lets another piece start** is told once a session:
  `benchbook plan: now ready: sum-column (merge parse-amount first, or branch from it)`.
- **The guide at session start** asks the lead to write a plan when there are several pieces.

## Limits

- When the plan changes on one machine and subagents are launched on another, a launch that was recorded within two
  minutes after the change counts as made after it. On one machine the order is exact.
- A project has one plan. Two leads in one project share it.
- A squash is recognised while the piece's files are as it left them, and a cherry-pick or squash with changes of its
  own is not. Such a piece reads `to merge` although it is in. Take it out with `plan cancel`, after adding the pieces
  that come after it again without it.
- A card is a task tagged `plan-card`, which no other task may carry; `next_task` never hands one to a worker.
