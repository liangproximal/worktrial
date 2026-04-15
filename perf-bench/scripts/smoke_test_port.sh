#!/bin/bash
# Run the oracle flow on a ported perf-ninja task inside docker:
#   build image -> apply oracle -> rebuild -> validate -> bench -> speedup.
# Usage: smoke_test_port.sh <task_dir>
set -u
TASK_DIR="$1"
TASK_NAME=$(basename "$TASK_DIR")
TAG="smoke-$TASK_NAME:v1"

docker build -t "$TAG" "$TASK_DIR/environment" > /tmp/smoke-build.log 2>&1
if [[ $? -ne 0 ]]; then
  echo "[$TASK_NAME] BUILD_FAIL"
  tail -10 /tmp/smoke-build.log
  exit 2
fi

docker run --rm -v "$TASK_DIR/solution:/solution:ro" "$TAG" bash -c '
set -u
bash /solution/solve.sh > /tmp/solve.log 2>&1 || { echo SOLVE_FAIL; cat /tmp/solve.log; exit 10; }
REAL=$(readlink -f /app/lab)
cd "$REAL"
rm -rf build
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release > /tmp/cmake.log 2>&1 || { echo CMAKE_FAIL; tail -15 /tmp/cmake.log; exit 11; }
cmake --build build -j > /tmp/build.log 2>&1 || { echo BUILD_FAIL; tail -15 /tmp/build.log; exit 12; }
./build/validate > /tmp/val.log 2>&1
if [[ $? -ne 0 ]]; then echo VALIDATE_FAIL; cat /tmp/val.log; exit 13; fi
./build/lab --benchmark_min_time=0.3s --benchmark_repetitions=3 --benchmark_report_aggregates_only=true --benchmark_out_format=json --benchmark_out=/tmp/a.json > /dev/null 2>&1 || { echo BENCH_A_FAIL; exit 14; }
/opt/lab_ref --benchmark_min_time=0.3s --benchmark_repetitions=3 --benchmark_report_aggregates_only=true --benchmark_out_format=json --benchmark_out=/tmp/r.json > /dev/null 2>&1 || { echo BENCH_R_FAIL; exit 15; }
python3 <<PY
import json
def med(p):
    d = json.load(open(p))
    vals = [b["cpu_time"] for b in d["benchmarks"] if b.get("aggregate_name") == "median"]
    return sum(vals) if vals else d["benchmarks"][0]["cpu_time"]
ref = med("/tmp/r.json")
agent = med("/tmp/a.json")
print(f"ref={ref:.2f} agent={agent:.2f} speedup={ref/agent:.3f}x")
PY
' 2>&1
RC=$?
if [[ $RC -eq 0 ]]; then echo "[$TASK_NAME] OK"; else echo "[$TASK_NAME] FAIL rc=$RC"; fi
exit $RC
