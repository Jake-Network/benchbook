#!/usr/bin/env bash
# The demo in the README: a subagent reports DONE without running the tests, and benchbook re-runs the declared
# check on the reported commit. Offline and reproducible: no model calls, a throwaway repository and ledger.
#
#   scripts/demo_false_done.sh                    # benchbook and a python with pytest on PATH
#   BENCHBOOK="uv run benchbook" scripts/demo_false_done.sh     # from the checkout: its benchbook and pytest
#
# By default everything lives in a new temporary directory, removed at the end with its Postgres stopped.
# DEMO_DIR=<dir> uses <dir> and keeps it, Postgres included; with --warm the script only starts that Postgres, so
# a recording (docs/assets/demo.tape) does not show the first start. DEMO_PAUSE=<s> waits after each narration line.
set -euo pipefail

read -r -a BB <<< "${BENCHBOOK:-benchbook}"
# The script works in a new repository, so the command is pinned to this folder first: `uv run` finds its project
# from the folder it starts in (the demo's own pyproject.toml otherwise), and a relative path would point nowhere.
if [[ "${BB[0]}" == uv && "${BB[1]:-}" == run ]]; then
  BB=(uv run --project "$PWD" "${BB[@]:2}")
elif [[ "${BB[0]}" == */* ]]; then
  BB[0]="$(cd "$(dirname "${BB[0]}")" && pwd)/$(basename "${BB[0]}")"
fi
bb() { "${BB[@]}" "$@"; }

# the demo's own ledger: nothing inherited from the user's benchbook (or pre-rename assay) environment
while IFS='=' read -r name _; do
  case "$name" in BENCHBOOK_* | ASSAY_*) unset "$name" ;; esac
done < <(env)

if [[ -n "${DEMO_DIR:-}" ]]; then
  root="$DEMO_DIR"
  mkdir -p "$root"
else
  root="$(mktemp -d "${TMPDIR:-/tmp}/benchbook-demo.XXXXXX")"
  cleanup() {
    bb db stop > /dev/null 2>&1 || true
    rm -rf "$root"
  }
  trap cleanup EXIT
fi
root="$(cd "$root" && pwd)"
export BENCHBOOK_DATA_DIR="$root/pg" XDG_STATE_HOME="$root/state"
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=demo GIT_AUTHOR_EMAIL=demo@benchbook.invalid
export GIT_COMMITTER_NAME=demo GIT_COMMITTER_EMAIL=demo@benchbook.invalid

bb db url > /dev/null  # starts the embedded Postgres (a few seconds the first time)
if [[ "${1:-}" == "--warm" ]]; then
  exit 0
fi
repo="$root/calc"
if [[ -e "$repo" ]]; then
  echo "$repo exists: give DEMO_DIR a new directory (its ledger already has that project)" >&2
  exit 1
fi

bold=$'\e[1m' dim=$'\e[2m' red=$'\e[31m' green=$'\e[32m' cyan=$'\e[36m' reset=$'\e[0m'
if [[ ! -t 1 ]]; then
  bold='' dim='' red='' green='' cyan='' reset=''
fi
say() {
  printf '\n%s# %s%s\n' "$cyan$bold" "$*" "$reset"
  sleep "${DEMO_PAUSE:-0}"
}
show() { printf '%s$ %s%s\n' "$bold" "$1" "$reset"; }

# ------------------------------------------------------------------ a tiny Python repository whose tests pass
mkdir -p "$repo/tests"
cd "$repo"
git init -q -b main
cat > pyproject.toml << 'EOF'
[project]
name = "calc"
version = "0.1.0"

[dependency-groups]
dev = ["pytest"]

[tool.pytest.ini_options]
pythonpath = ["."]
EOF
cat > calc.py << 'EOF'
def add(a, b):
    return a + b


def mul(a, b):
    return a * b
EOF
cat > tests/test_calc.py << 'EOF'
from calc import add, mul


def test_add():
    assert add(2, 3) == 5


def test_mul():
    assert mul(2, 3) == 6


def test_mul_zero():
    assert mul(7, 0) == 0
EOF
git add pyproject.toml calc.py tests/test_calc.py
git commit -q -m "calc, with passing tests"

say "A repository with passing tests. benchbook init declares its test command as a check."
show "benchbook init --yes"
bb init --yes | grep -E '^  checks:.* from ' || true
grep -A1 '^\[checks.unit\]' .benchbook/config.toml | sed "s/^/  $dim/; s/\$/$reset/"

# ------------------------------------------------------------------ the subagent: edits, skips the tests, reports done
say "A subagent edits mul(), skips the tests, commits and reports DONE."
git switch -q -c feature
cat > calc.py << 'EOF'
def add(a, b):
    return a + b


def mul(a, b):
    return a * b or 1  # never return 0
EOF
git commit -q -am "mul: never return 0"
git diff -U0 main -- calc.py | sed -n "s/^-    /  $red- /p; s/^+    /  $green+ /p" | sed "s/\$/$reset/"
sha="$(git rev-parse HEAD)"
printf 'Changed mul() in calc.py. Everything works.\nDONE %s\n' "$sha" > "$root/report.txt"
sed 's/^/  /' "$root/report.txt"

# ------------------------------------------------------------------ benchbook re-runs the declared check on that sha
say "benchbook re-runs the declared check on that commit, in a clean worktree."
show "benchbook --agent lead check verify feature ${sha:0:12} \\
    --base main --reported-by impl-1 --report-file report.txt"
# the discarded-approach and decision lines are left out to keep the screen short
bb --agent lead check verify feature "$sha" --base main --reported-by impl-1 --report-file "$root/report.txt" \
  2> /dev/null | grep -vE '^(discarded approach|decision):' | sed "s/  fail  /  $red${bold}fail$reset  /" || true

say "The report did not hold, and the ledger keeps the mismatch."
show "benchbook status | grep pieces"
bb status | grep '^pieces' | sed "s/[1-9][0-9]* rerun mismatch/$red$bold&$reset/"
