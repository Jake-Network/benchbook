#!/usr/bin/env bash
# The verification cycle on your machine, with real timings: measure a baseline, try two candidates, drop the one that
# gives a wrong answer, have other agents rerun the fast one, decide, and write a report. It works in a new temporary
# folder (nothing is written next to this script) and keeps the ledger project afterwards for `benchbook serve`.
#
#   bash examples/python-speedup/walkthrough.sh
#
# BB is the benchbook command (default: benchbook); PROJECT the ledger project (default: python-speedup-<random>).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BB="${BB:-benchbook}"
PROJECT="${PROJECT:-python-speedup-$RANDOM}"
WORK="$(mktemp -d)"
cp "$HERE/bench.py" "$HERE/impls.py" "$WORK/"
cd "$WORK"
export GIT_CEILING_DIRECTORIES="$WORK"   # a temp folder inside a checkout is still its own project

last_id() { python3 -c 'import json,sys; print(json.loads(sys.stdin.read().strip().splitlines()[-1])["id"])'; }
run() {  # run AGENT CONFIG SEED IMPL -> prints the run id
    $BB --json --agent "$1" exp run --config "$2" --seed "$3" --code-ref "$4" -- python3 bench.py "$4" | last_id
}

echo "== 1. a project: the metric is ms, lower is better, and a change under 1 ms is noise (yours go here)"
$BB init --project "$PROJECT" --goal "Count primes faster without a wrong answer" --metric ms --direction min \
    --epsilon 1

echo "== 2. the baseline, three seeds by two agents"
B0=$(run w1 '{"impl": "baseline"}' 0 baseline)
B1=$(run w2 '{"impl": "baseline"}' 1 baseline)
B2=$(run w2 '{"impl": "baseline"}' 2 baseline)

echo "== 3. two candidates, one run each"
S0=$(run w1 '{"impl": "sieve"}' 0 sieve)
if $BB --agent w1 exp run --config '{"impl": "early_exit"}' --seed 0 --code-ref early_exit -- python3 bench.py early_exit; then
    echo "early_exit should have failed its correctness check" >&2
    exit 1
fi
echo "   early_exit gave a wrong answer: recorded as a failed run, never a best value"

echo "== 4. w1 claims the sieve is faster; the lead marks it supported by its first run"
CLAIM=$($BB --json --agent w1 claim add observation "The sieve counts primes faster than trial division" \
        --supports "$S0" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
$BB decide "$CLAIM" supported --oracle metric --rationale "first run faster than the baseline" --evidence "$S0" --as human

echo "== 5. other agents rerun the sieve with new seeds"
S1=$(run w2 '{"impl": "sieve"}' 1 sieve)
S2=$(run w3 '{"impl": "sieve"}' 2 sieve)

echo "== 6. verified by rerun against the baseline's runs (refused if the reruns do not beat them by epsilon)"
if ! $BB decide "$CLAIM" verified --oracle rerun --rationale "three seeds, two agents" \
        --evidence "$S0,$S1,$S2" --baseline "$B0,$B1,$B2" --as human; then
    echo "   not verified on this machine: the refusal above says by how much; the claim stays supported"
fi

echo "== 7. the summary and a report"
$BB status
$BB report --output "$WORK/speedup-report.md"
echo "report: $WORK/speedup-report.md   viewer: $BB serve --project $PROJECT"
