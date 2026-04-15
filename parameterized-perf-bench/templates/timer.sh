#!/bin/bash
# Timer utility — shows elapsed and remaining time.
# First invocation starts the clock. Executable but NOT writable by the agent.
set -eu

BUDGET_SEC="${TIMER_BUDGET_SEC:-600}"
STAMP="/tmp/.timer_start"

if [[ ! -f "$STAMP" ]]; then
    date +%s > "$STAMP"
fi

start=$(cat "$STAMP")
now=$(date +%s)
elapsed=$((now - start))
remaining=$((BUDGET_SEC - elapsed))

if [[ $remaining -lt 0 ]]; then
    remaining=0
fi

elapsed_m=$((elapsed / 60))
elapsed_s=$((elapsed % 60))
remaining_m=$((remaining / 60))
remaining_s=$((remaining % 60))

printf "elapsed=%d:%02d  remaining=%d:%02d  budget=%ds\n" \
    "$elapsed_m" "$elapsed_s" "$remaining_m" "$remaining_s" "$BUDGET_SEC"

if [[ $remaining -le 60 ]]; then
    echo "WARNING: less than 1 minute remaining — wrap up now"
fi
if [[ $remaining -eq 0 ]]; then
    echo "TIME IS UP"
fi
