#!/bin/bash
set -eu
cd /app/lab
if [[ ! -f build/lab ]]; then echo "build/lab not found — run cmake --build build first" >&2; exit 1; fi
if [[ ! -f build/validate ]]; then echo "build/validate not found" >&2; exit 1; fi
./build/validate > /dev/null 2>&1 || { echo "VALIDATE FAILED (reward=0)" >&2; exit 1; }
A=$(./build/lab --benchmark_min_time=0.3s --benchmark_repetitions=3 --benchmark_report_aggregates_only=true --benchmark_out_format=json --benchmark_out=/tmp/_a.json > /dev/null 2>&1 && python3 -c "import json; d=json.load(open('/tmp/_a.json')); print(sum(b['cpu_time'] for b in d['benchmarks'] if b.get('aggregate_name')=='median') or d['benchmarks'][0]['cpu_time'])")
R=$(/opt/lab_ref --benchmark_min_time=0.3s --benchmark_repetitions=3 --benchmark_report_aggregates_only=true --benchmark_out_format=json --benchmark_out=/tmp/_r.json > /dev/null 2>&1 && python3 -c "import json; d=json.load(open('/tmp/_r.json')); print(sum(b['cpu_time'] for b in d['benchmarks'] if b.get('aggregate_name')=='median') or d['benchmarks'][0]['cpu_time'])")
python3 -c "r=$R; a=$A; print(f'ref={r:.2f}  agent={a:.2f}  speedup={r/a:.3f}x')"
