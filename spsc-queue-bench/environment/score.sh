#!/bin/bash
set -eu
cd /app

if [[ ! -f benchmark ]]; then
  echo "benchmark binary not found — compile first:" >&2
  echo "  clang++ -O3 -std=c++20 -march=native -o ./benchmark benchmark.cpp -lpthread" >&2
  exit 1
fi

# Validate first
./benchmark --validate > /dev/null 2>&1 || { echo "VALIDATE FAILED (reward=0)" >&2; exit 1; }

# Run agent benchmark
AGENT_JSON=$(./benchmark)
AGENT_TP=$(echo "$AGENT_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['throughput_ops_per_sec'])")
AGENT_LAT=$(echo "$AGENT_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['latency_rtt_ns'])")

# Run oracle (drogalis) benchmark
REF_JSON=$(/opt/benchmark_ref)
REF_TP=$(echo "$REF_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['throughput_ops_per_sec'])")
REF_LAT=$(echo "$REF_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['latency_rtt_ns'])")

# Compute speedup vs oracle
python3 -c "
ref_tp=$REF_TP; agent_tp=$AGENT_TP
ref_lat=$REF_LAT; agent_lat=$AGENT_LAT
tp_speedup = agent_tp / ref_tp
lat_speedup = ref_lat / agent_lat
print(f'oracle_throughput={ref_tp:.0f} ops/s  agent_throughput={agent_tp:.0f} ops/s  speedup={tp_speedup:.3f}x')
print(f'oracle_latency={ref_lat:.1f} ns  agent_latency={agent_lat:.1f} ns  lat_speedup={lat_speedup:.3f}x')
"
