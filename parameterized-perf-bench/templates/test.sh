#!/bin/bash
# Build the agent's solution, run correctness + benchmark, emit speedup as reward.
set -u

cd /app

# Save agent's source files as artifacts (downloaded by harbor after trial)
mkdir -p /logs/artifacts
for f in /app/solution.cpp /app/solution.h; do
  [[ -f "$f" ]] && cp "$f" /logs/artifacts/
done

# Rebuild pristine workload object from source (tamper protection)
bash /tests/pristine/build_workload.sh 2>/dev/null || true
cp /tests/pristine/workload.o /opt/workload.o 2>/dev/null || true

# Rebuild: link agent's solution.cpp against pristine workload object
clang++ -O3 -std=c++17 -march=x86-64 -o ./workload /opt/workload.o solution.cpp -lpthread \
  > /tmp/build.log 2>&1 \
  || { echo "--- build failed ---"; cat /tmp/build.log; }

if python3 -m pytest /tests/test_outputs.py -rA; then
  python3 -c "import json; d=json.load(open('/app/benchmark_result.json')); print(d['speedup'])" \
    > /logs/verifier/reward.txt
else
  echo 0 > /logs/verifier/reward.txt
fi
