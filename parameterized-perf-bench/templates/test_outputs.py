"""Correctness + speedup verification for parameterized performance tasks.

Agent and reference are timed in separate binaries to prevent the agent's
global state (custom allocators, mmap, etc.) from affecting reference timing.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

WORKLOAD_BIN = "/app/workload"
REFERENCE_BIN = "/opt/workload_ref"
RESULT_FILE = "/app/benchmark_result.json"


def test_build_artifact_exists() -> None:
    assert Path(WORKLOAD_BIN).exists(), f"{WORKLOAD_BIN} missing — build probably failed"
    assert Path(REFERENCE_BIN).exists(), f"{REFERENCE_BIN} missing — Dockerfile did not bake the reference"


def test_correctness() -> None:
    result = subprocess.run([WORKLOAD_BIN, "--validate"], capture_output=True, text=True)
    assert result.returncode == 0, (
        f"validate exited {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "Validation passed" in result.stdout, (
        f"validate did not print success marker:\n{result.stdout}"
    )


def _run_benchmark(binary: str) -> float:
    """Run a benchmark binary and return the score (lower is better)."""
    result = subprocess.run([binary], capture_output=True, text=True)
    assert result.returncode == 0, (
        f"{binary} exited {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    data = json.loads(result.stdout.strip())
    # Support both new (agent_score) and legacy (agent_ns) field names
    score = data.get("agent_score", data.get("agent_ns"))
    assert score is not None, f"{binary} output missing agent_score/agent_ns"
    assert score > 0, f"{binary} reported zero score"
    return score


def test_speedup_measured() -> None:
    """Measure speedup using separate binaries and persist it."""
    agent_score = _run_benchmark(WORKLOAD_BIN)
    ref_score = _run_benchmark(REFERENCE_BIN)

    speedup = ref_score / agent_score
    Path(RESULT_FILE).write_text(json.dumps({
        "reference_score": ref_score,
        "agent_score": agent_score,
        "speedup": speedup,
    }, indent=2))
    print(f"REFERENCE: {ref_score:.2f}")
    print(f"AGENT:     {agent_score:.2f}")
    print(f"SPEEDUP:   {speedup:.6f}x")
