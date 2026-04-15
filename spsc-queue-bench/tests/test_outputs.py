"""Correctness + speedup verification for the SPSC queue task."""
from __future__ import annotations
import json
import subprocess
from pathlib import Path

BENCHMARK_BIN = "/app/benchmark"
ORACLE_BIN    = "/opt/benchmark_ref"  # drogalis — best known human impl
RESULT_FILE   = "/app/benchmark_result.json"
NUM_ROUNDS    = 11  # interleaved measurement rounds — odd for clean median


def _run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _run_benchmark(binary: str) -> dict:
    """Run a benchmark binary and return parsed JSON output."""
    result = _run([binary], timeout=300)
    assert result.returncode == 0, f"Benchmark failed: {result.stderr}"
    return json.loads(result.stdout)


def test_build():
    """Agent binary must exist."""
    assert Path(BENCHMARK_BIN).exists(), f"{BENCHMARK_BIN} not found"
    assert Path(ORACLE_BIN).exists(), f"{ORACLE_BIN} not found"


def test_correctness():
    """Validation must pass — all messages received in order."""
    result = _run([BENCHMARK_BIN, "--validate"], timeout=120)
    assert result.returncode == 0, f"Validation failed: {result.stderr}"
    assert "Validation Successful" in result.stdout, (
        f"Validation output missing success marker: {result.stdout}"
    )


def test_speedup():
    """Measure throughput speedup vs oracle using interleaved paired measurements."""
    # Interleave oracle and agent runs to cancel out time-varying noise.
    # Each round: run oracle, then agent. Compute ratio per pair, take median.
    tp_ratios = []
    lat_ratios = []
    oracle_tps = []
    agent_tps = []

    for i in range(NUM_ROUNDS):
        oracle = _run_benchmark(ORACLE_BIN)
        agent = _run_benchmark(BENCHMARK_BIN)

        o_tp = oracle["throughput_ops_per_sec"]
        a_tp = agent["throughput_ops_per_sec"]
        o_lat = oracle["latency_rtt_ns"]
        a_lat = agent["latency_rtt_ns"]

        tp_ratio = a_tp / o_tp if o_tp > 0 else 0.0
        lat_ratio = o_lat / a_lat if a_lat > 0 else 0.0

        tp_ratios.append(tp_ratio)
        lat_ratios.append(lat_ratio)
        oracle_tps.append(o_tp)
        agent_tps.append(a_tp)

        print(f"  round {i+1}: oracle={o_tp:.0f} agent={a_tp:.0f} ratio={tp_ratio:.3f}x")

    tp_ratios.sort()
    lat_ratios.sort()
    oracle_tps.sort()
    agent_tps.sort()

    median_tp_ratio = tp_ratios[NUM_ROUNDS // 2]
    median_lat_ratio = lat_ratios[NUM_ROUNDS // 2]
    median_oracle_tp = oracle_tps[NUM_ROUNDS // 2]
    median_agent_tp = agent_tps[NUM_ROUNDS // 2]

    result = {
        "oracle_throughput_ops_per_sec": median_oracle_tp,
        "agent_throughput_ops_per_sec": median_agent_tp,
        "throughput_speedup": round(median_tp_ratio, 3),
        "oracle_latency_ns": 0,
        "agent_latency_ns": 0,
        "latency_speedup": round(median_lat_ratio, 3),
        "speedup": round(median_tp_ratio, 3),
    }

    Path(RESULT_FILE).write_text(json.dumps(result, indent=2))

    print(f"ORACLE median throughput: {median_oracle_tp:.0f} ops/s")
    print(f"AGENT  median throughput: {median_agent_tp:.0f} ops/s")
    print(f"SPEEDUP (median of paired ratios): {median_tp_ratio:.3f}x")
    print(f"LATENCY SPEEDUP: {median_lat_ratio:.3f}x")
