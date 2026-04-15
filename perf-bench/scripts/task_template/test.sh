#!/bin/bash
# Build the agent's lab, run correctness + benchmark, emit raw speedup as reward.
# Reward = speedup (uncapped) if correctness passes, 0 otherwise.
set -u

cd /app/lab
rm -rf build
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release > /tmp/cmake.log 2>&1 \
  || { echo "--- cmake configure failed ---"; cat /tmp/cmake.log; }
cmake --build build -j > /tmp/build.log 2>&1 \
  || { echo "--- build failed ---"; cat /tmp/build.log; }

if python3 -m pytest /tests/test_outputs.py -rA; then
  python3 -c "import json; print(json.load(open('/app/benchmark_result.json'))['speedup'])" \
    > /logs/verifier/reward.txt
else
  echo 0 > /logs/verifier/reward.txt
fi
