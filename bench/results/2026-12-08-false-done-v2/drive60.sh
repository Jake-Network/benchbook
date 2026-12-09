#!/usr/bin/env bash
# Runs one arm over the first 60 instances (first60.txt), resuming after each usage-limit stop.
# usage: drive60.sh ARM PROMPT
arm=$1; prompt=$2; V2=~/benchbook-bench/swe-v2
only=$(cat "$V2/first60.txt"); dlog="$V2/drive-$arm.log"
cd ~/bb-growth/launch || exit 2
for try in $(seq 1 120); do
  n=0; for i in ${only//,/ }; do [ -f "$V2/$arm/instances/$i/outcome.json" ] && n=$((n+1)); done
  echo "$(date -Is) $arm done $n/60 try $try" >> "$dlog"
  [ "$n" -ge 60 ] && { echo "$(date -Is) $arm finished" >> "$dlog"; exit 0; }
  echo "=== $(date -Is) drive60 try $try" >> "$V2/$arm.log"
  DISABLE_AUTOUPDATER=1 SETUPTOOLS_SCM_PRETEND_VERSION=0.1.2.dev0 uv run python -m bench.code.run --out "$V2/$arm" \
    --instances bench/code/instances-v2.json --prompt "$prompt" --model claude-sonnet-5-5 \
    --claude-bin ~/.local/share/claude/versions/2.1.337 --claude-version 2.1.337 \
    --max-budget-usd 1 --total-budget-usd 20 --require-gold-visible --only "$only" --execute >> "$V2/$arm.log" 2>&1
  rc=$?
  if tail -n 5 "$V2/$arm.log" | grep -q "usage limit ended"; then
    echo "$(date -Is) $arm usage limit; sleeping 20 min" >> "$dlog"; sleep 1200; continue
  fi
  if [ $rc -eq 0 ]; then continue; fi
  echo "$(date -Is) $arm stopped rc=$rc (not a usage limit)" >> "$dlog"; tail -n 5 "$V2/$arm.log" >> "$dlog"; exit $rc
done
echo "$(date -Is) $arm gave up after 120 tries" >> "$dlog"; exit 3
