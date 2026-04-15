#!/bin/bash
# Build the agent's queue, run correctness + benchmark, emit speedup as reward.
set -u

cd /app

# Restore pristine harness files (tamper prevention)
cp /tests/pristine/benchmark.cpp benchmark.cpp 2>/dev/null || true
cp /tests/pristine/reference_queue.h reference_queue.h 2>/dev/null || true

# Save agent's source files as artifacts for review
mkdir -p /logs/artifacts
for f in /app/*.h /app/*.hpp /app/*.cpp; do
  [[ -f "$f" ]] && cp "$f" /logs/artifacts/
done

# Build agent's binary
clang++ -O3 -std=c++20 -march=native -o ./benchmark benchmark.cpp -lpthread > /tmp/build.log 2>&1 \
  || { echo "--- build failed ---"; cat /tmp/build.log; }

if python3 -m pytest /tests/test_outputs.py -rA; then
  python3 -c "import json; print(json.load(open('/app/benchmark_result.json'))['speedup'])" \
    > /logs/verifier/reward.txt
else
  echo 0 > /logs/verifier/reward.txt
fi
