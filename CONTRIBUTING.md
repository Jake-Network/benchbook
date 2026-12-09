# Contributing to benchbook

Thanks for looking. Issues and pull requests are both welcome; for anything larger than a fix, open an issue first so
we can agree on the shape before you write it.

## Set up

```bash
git clone https://github.com/Jake-Network/benchbook && cd benchbook
uv sync --all-groups --python 3.13    # Python 3.11+ works; 3.13 is what CI and the release use
```

No Docker or Postgres install is needed: tests start a throwaway embedded Postgres per test process.

## Check your change

```bash
uv run pytest -q tests/test_<area>.py                    # the tests of what you touched
uv run pytest -q -n auto -k "not within_50ms"           # the whole suite in parallel (a few minutes)
uv run pytest -q tests/test_hooks.py -k within_50ms     # hook timing tests, alone (other workers slow them)
uv run ruff check src tests bench examples scripts
uv run mypy src/benchbook
```

CI runs the same commands on Linux and macOS.

## Things that are easy to get wrong

- **Hooks run inside other people's sessions.** They never write to stderr, always exit 0 (except the completion
  gate, which exits 2 on purpose), and do nothing outside a benchbook project. `hook bash-result` must return within
  50 ms for a command that is not a declared check, imports included, so keep heavy imports off that path.
- **Schema changes** are a new Alembic revision in `src/benchbook/db/alembic/versions/` that runs one plain SQL file
  in `src/benchbook/db/alembic/sql/`. Migrations are forward-only; do not edit one that is already on main.
- **Old names** (`ASSAY_*`, `.assay`, `assay_*` MCP tools) are still read on purpose so data from before the rename
  keeps working. Do not remove them.
- `README.md` and `README.ko.md` change together. `docs/` describes current behaviour in the present tense.

## Pull requests

- One logical change per commit, and a small pull request; stack a series rather than growing one large PR.
- A behaviour change adds one line to `CHANGELOG.md` under `## Unreleased`.
- A changed rule or default updates its entry in `DECISIONS.md` (which says why things are the way they are).
- Numbers about benchbook's effect come from `docs/results.md` and `bench/results/`; please do not add a number
  without its source and conditions.

## Reporting a false DONE

If benchbook caught a subagent's `DONE` that did not hold, or missed one it should have caught, we would like to
hear about it: open an issue with the "Field report" template. These reports decide what gets built next.
