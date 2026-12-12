#!/usr/bin/env bash
# The verification cycle on your machine, with real timings: measure a baseline, try two candidates, drop the one that
# gives a wrong answer, have other agents rerun the fast one, decide, and write a report. It works in a new temporary
# folder. The report stays there after the private database is stopped and removed.
#
#   bash examples/python-speedup/walkthrough.sh
#
# Pass the CLI as arguments to run a particular build, e.g. uvx --python 3.13 --from "$WHEEL" benchbook.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
if [[ $# -eq 0 ]]; then set -- benchbook; fi
CLI=("$@")
bb() { "${CLI[@]}" "$@"; }

# Keep the example out of the caller's project, database and checkout, even with TMPDIR inside a repo.
while IFS= read -r name; do
    case "$name" in BENCHBOOK_*|ASSAY_*|PG*|GIT_*) unset "$name" ;; esac
done < <(compgen -e)
ROOT="$(mktemp -d)"
ROOT="$(cd "$ROOT" && pwd -P)"
WORK="$ROOT/example"
mkdir "$WORK"
cp "$HERE/bench.py" "$HERE/impls.py" "$WORK/"
cd "$WORK"
export GIT_CEILING_DIRECTORIES="$ROOT" XDG_STATE_HOME="$ROOT/state"
# Short socket path even with a long TMPDIR. Only remove the cluster after a confirmed stop.
DB="$(mktemp -d /tmp/benchbook-speedup.XXXXXXXX)"
export BENCHBOOK_DATA_DIR="$DB/pg"
cleanup() {
    bb db stop >/dev/null || return 1
    python3 -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "$DB"
}
trap cleanup EXIT

last_id() { python3 -c 'import json,sys; print(json.loads(sys.stdin.read().strip().splitlines()[-1])["id"])'; }
run() {  # run AGENT CONFIG SEED IMPL -> prints the run id
    bb --json --agent "$1" exp run --config "$2" --seed "$3" --code-ref "$4" -- python3 bench.py "$4" | last_id
}

echo "== 1. a project: the metric is ms, lower is better, and a change under 1 ms is noise (yours go here)"
bb init --project python-speedup --goal "Count primes faster without a wrong answer" --metric ms --direction min \
    --epsilon 1

echo "== 2. the baseline, three seeds by two agents"
B0=$(run w1 '{"impl": "baseline"}' 0 baseline)
B1=$(run w2 '{"impl": "baseline"}' 1 baseline)
B2=$(run w2 '{"impl": "baseline"}' 2 baseline)

echo "== 3. two candidates, one run each"
S0=$(run w1 '{"impl": "sieve"}' 0 sieve)
rc=0
failed=$(bb --json --agent w1 exp run --config '{"impl": "early_exit"}' --seed 0 --code-ref early_exit -- python3 bench.py early_exit) || rc=$?
echo "$failed"
if [[ $rc != 1 || "$failed" != *"wrong answer: early_exit counted"* ]]; then
    echo "early_exit should have failed its correctness check" >&2
    exit 1
fi
python3 -c 'import json,sys; r=json.loads(sys.stdin.read().splitlines()[-1]); sys.exit(not (r.get("id") and r["run_status"]=="error"))' <<<"$failed"
echo "   early_exit gave a wrong answer: recorded as a failed run, never a best value"

echo "== 4. w1 claims the sieve is faster; the lead marks it supported by its first run"
CLAIM=$(bb --json --agent w1 claim add observation "The sieve counts primes faster than trial division" \
        --supports "$S0" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
bb decide "$CLAIM" supported --oracle metric --rationale "first run faster than the baseline" --evidence "$S0" --as human

echo "== 5. other agents rerun the sieve with new seeds"
S1=$(run w2 '{"impl": "sieve"}' 1 sieve)
S2=$(run w3 '{"impl": "sieve"}' 2 sieve)

echo "== 6. verified by rerun against the baseline's runs (refused if the reruns do not beat them by epsilon)"
rc=0
verdict=$(bb decide "$CLAIM" verified --oracle rerun --rationale "three seeds, three agents" \
        --evidence "$S0,$S1,$S2" --baseline "$B0,$B1,$B2" --as human 2>&1) || rc=$?
echo "$verdict"
if [[ $rc != 0 ]]; then
    [[ $rc == 1 && "$verdict" == *"verified needs the reruns to beat the baseline"* ]] || exit "$rc"
    echo "   not verified on this machine: the refusal above says by how much; the claim stays supported"
fi

echo "== 7. the summary and a report"
bb status
bb report --output "$WORK/speedup-report.md"
echo "report: $WORK/speedup-report.md"
