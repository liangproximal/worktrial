#!/bin/bash
set -eu
cd /app

# Check timer — refuse to run if time is up
BUDGET_SEC="${TIMER_BUDGET_SEC:-600}"
STAMP="/tmp/.timer_start"
if [[ -f "$STAMP" ]]; then
  start=$(cat "$STAMP")
  now=$(date +%s)
  remaining=$((BUDGET_SEC - (now - start)))
  if [[ $remaining -le 0 ]]; then
    echo "TIME IS UP — score is disabled. Submit your solution now." >&2
    exit 1
  fi
fi

if [[ ! -f ./workload ]]; then
  echo "workload binary not found — compile first:" >&2
  echo "  clang++ -O3 -std=c++17 -o ./workload /opt/workload.o solution.cpp -lpthread" >&2
  exit 1
fi

if [[ ! -f /opt/workload_ref ]]; then
  echo "reference binary not found at /opt/workload_ref" >&2
  exit 1
fi

# Correctness gate
./workload --validate > /dev/null 2>&1 || { echo "VALIDATE FAILED (reward=0)" >&2; exit 1; }

# Time agent (separate binary — no shared state with reference)
AGENT_OUT=$(./workload)
AGENT_SCORE=$(echo "$AGENT_OUT" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('agent_score', d.get('agent_ns')))")

# Time reference (separate binary — isolated from agent's global overrides)
REF_OUT=$(/opt/workload_ref)
REF_SCORE=$(echo "$REF_OUT" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('agent_score', d.get('agent_ns')))")

# Compute speedup (ref_score / agent_score — lower agent score = higher speedup)
python3 -c "
ref=$REF_SCORE; agent=$AGENT_SCORE
print(f'ref_score={ref:.2f}  agent_score={agent:.2f}  speedup={ref/agent:.3f}x')
"

# Show timer so the agent always sees remaining time
timer 2>/dev/null || true
