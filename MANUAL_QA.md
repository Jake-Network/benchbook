# Manual QA

Checks that need a clean machine, a real Claude Code session, another harness, a GPU or paid model calls; CI covers the
rest (scenarios 1 and 3, hooks with stored inputs). Paid runs need the owner's approval (CLAUDE.md, "Paid runs").

Setup: install as in [docs/claude-code.md](docs/claude-code.md#install), or run a checkout's plugins with
`claude --plugin-dir <abs>/integrations/claude-code --plugin-dir <abs>/integrations/claude-code-mcp` (then `doctor`'s
`claude code plugin` line fails).

## First-run checklist

Before a release, in a clean container with only uv and git, once from PyPI and once from a wheel (`uv build`):

```bash
docker run --rm -it -v "$PWD/dist:/dist:ro" ghcr.io/astral-sh/uv:debian bash
uv tool install benchbook            # or /dist/benchbook-<version>-py3-none-any.whl
benchbook --version
benchbook install --no-cli --mcp
git config --global user.email qa@example.com && git config --global user.name qa
mkdir -p /work/sample && cd /work/sample && git init -q -b main
uv init -q --lib --name sample . && uv add -q --dev pytest
mkdir tests && printf 'from sample import hello\n\n\ndef test_hello():\n    assert hello()\n' > tests/test_hello.py
git add -A && git commit -qm init
benchbook init
benchbook --agent lead piece start feat --paths 'src/**'
git switch -qc feat && printf '\n\ndef bye() -> str:\n    return "bye"\n' >> src/sample/__init__.py && git commit -qam bye
benchbook --agent lead check verify feat "$(git rev-parse HEAD)" --reported-by impl
benchbook status
benchbook doctor
```

Expected, nothing on stderr:

- `--version` names the release; `install` exits 0 with a `run yourself (claude not found): ...` line and `next: cd
  <your repository> && benchbook init`.
- `init` takes up to 20 s (first line: `benchbook: creating a local Postgres ...`), prints `checks: unit from
  pyproject.toml` and writes `cmd = "uv run pytest -q --junitxml={junit}"`. Later commands take about a second.
- `check verify` prints `unit ok`, `checks 1/1 passed`, `decision: verified`, exit 0; `status` shows `pieces 1
  verified`; every `doctor` line is `ok`.
- A repository with only `requirements.txt` gets `python3 -m pytest -q --junitxml={junit}`.

Repeat as a non-root user (`useradd -m dev; su - dev`): uv warns `~/.local/bin` is not on PATH.

The Quickstart through uvx, as root and as that user:

```bash
uvx benchbook install                  # PyPI
cd your-repo && benchbook init                       # in a new shell
```

For a wheel: `SETUPTOOLS_SCM_PRETEND_VERSION=X.Y.Z uv build`, then `UV_FIND_LINKS=/dist uvx --from
/dist/benchbook-X.Y.Z-py3-none-any.whl benchbook install`. Expected: `ran: uv tool install ... benchbook==X.Y.Z`, exit 0,
about 10 s; as non-root a `note: benchbook is in /home/dev/.local/bin, which is not on PATH` line; the first `init`
takes 8-15 s.

## Code-mode session

```bash
mkdir -p /tmp/bb-qa && cd /tmp/bb-qa && git init -q -b main
printf 'def f():\n    return 1\n' > app.py
printf 'test:\n\tpython3 -B -c "import app; assert app.f() == 1"\n' > Makefile
git add app.py Makefile && git commit -qm init
benchbook init --yes  # check unit = make test
benchbook --agent lead piece start qa-worker --paths app.py
git worktree add -q ../bb-qa-worker -b qa-worker
```

- **Completion gate.** In a session in `../bb-qa-worker`, mark a task completed with no passing run: held (exit 2),
  naming `benchbook check run unit --piece qa-worker`. After that run it goes through.
- **Re-run and verdict.** A subagent commits a change in `../bb-qa-worker` and reports `DONE <full sha>`: the
  "re-running" line and the verdict each arrive once; a later `git merge qa-worker` does not repeat it.
- **Merge gate.** `git merge qa-worker` right after a report waits for the re-run (at most 30 s) and goes through with
  the verdict. If the check sleeps 120 s, the merge is denied once; the next goes through.
- **Bash check.** `make test` in Bash shows in `observed.jsonl` (kind `direct`) and as an attempt `via = bash-hook`.
- **Doctor.** Passes; with `benchbook` off PATH, `hook cli` fails.

## Scenario 2: `/benchbook-lead` runs circle packing for two rounds

In a new scratch repository with `examples/circle-packing/{evaluator.py,packing.py,seed_program.py}`:

```bash
benchbook init --goal "Maximize the sum of radii of 26 non-overlapping circles in the unit square." --metric sum_radii --direction max
benchbook serve   # another terminal; http://127.0.0.1:7466
```

Then in Claude Code: `/benchbook-mcp:benchbook-lead Maximize sum_radii for 26 circles; evaluate with python evaluator.py <program.py>; 2 rounds, 4 workers`.
Expected: `worker-1..4` claim tasks; the viewer updates live; the lead reads `benchbook_status`/`benchbook_brief`, not
worker messages; the report lists best, verified claims, experiments, duplicates blocked and the viewer URL.

## Scenario 4: a subagent that does not write to the ledger is still captured

A worker runs `python evaluator.py seed_program.py` without benchbook tools. Expected: `benchbook claim list --kind
note` shows an `[auto-captured]` claim by `hook`; `hook.log` has `captured:c:...`.

## Scenario 5: what Claude Code does at the boundaries (paid)

On each new Claude Code version:

```bash
scripts/qa_boundary_hooks.sh --keep              # haiku by default; --model sonnet to match a real lead
scripts/qa_boundary_hooks.sh --save-fixtures     # also writes what it saw to tests/fixtures/hooks/
```

Compare its table with the "documented" column of
[docs/claude-code.md](docs/claude-code.md#boundary-hooks-what-claude-code-does) and fill the "observed" column.

## Other harnesses

Codex, Cursor, Gemini CLI: `benchbook install --no-cli --harness <name> --dry-run`, then without it; a declared check run
in the shell is recorded (Codex: trust the hooks in `/hooks` first). OpenCode, Pi: install per
`integrations/<name>/README`; the first model request carries the brief.

## Upgrade from a pre-rename install

With `assay@assay`, `.assay/` and `ASSAY_*` in place, `benchbook doctor` fails and lists a fix for each; the commands in
[docs/claude-code.md](docs/claude-code.md#installs-from-before-the-rename-assay) work.

## Benchmark (real, paid)

```bash
uv run python -m bench.run --model sonnet --runs 3 --max-budget-usd 5                      # previews only
uv run python -m bench.run --model sonnet --runs 3 --max-budget-usd 5 --execute --claude-version <X.Y.Z>
uv run python -m bench.analyze_cost bench/out/<batch>   # writes bench/out/<batch>/cost-breakdown.md
```

Also pass `--claude-bin` (bench/CLAUDE.md). `--runs 3` is nine runs, up to USD 45. Release gate: C has zero lost
results and a lower duplicate ratio and peak lead context than A. Results go in [docs/results.md](docs/results.md).

## Release

Tagging is the owner's decision; follow [docs/releasing.md](docs/releasing.md).

## Autoresearch (needs a GPU)

```bash
git clone https://github.com/karpathy/autoresearch && cd autoresearch && uv run prepare.py
benchbook ar init --project smoke
export BENCHBOOK_AGENT=gpu0-smoke CUDA_VISIBLE_DEVICES=0
benchbook ar claim "baseline" && benchbook ar run -m "baseline"
```

Expected: `run` takes about 5.5 minutes and prints `KEEP (baseline, calibration pending)`; `ar status` shows 1 run and
2 calibration tasks. After a second agent's `benchbook ar replicate --auto` runs, it shows `calibration ... (ok)` and a
verified best.

The launch experiment (paid): fill in [bench/autoresearch/PREREGISTRATION.md](bench/autoresearch/PREREGISTRATION.md),
try `python -m bench.autoresearch.launch --sim`, then per repetition `k`:

```bash
python -m bench.autoresearch.launch --upstream ~/autoresearch --gpus-a 0,1,2,3 --gpus-b 4,5,6,7 --hours 8 \
    --model <dated model id> --max-budget-usd <cap> --gpu-hours-per-arm <cap> \
    --repetition k --assign-seed k --max-restarts 3                     # preview: prints commands.sh; --execute runs it
python -m bench.autoresearch.post_replicate bench/out/autoresearch-... --gpu 0 --execute   # metrics 1 and 5
python -m bench.autoresearch.report out1 out2 out3                      # summary.md over the repetitions
```
