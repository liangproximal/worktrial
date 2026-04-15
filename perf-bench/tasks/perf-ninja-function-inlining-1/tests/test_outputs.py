"""Correctness + speedup verification for a perf-ninja-style lab task.

Runs in the same pinned container as the agent, so cpuset/PMU caps apply to
both baseline and agent measurements.
"""
from __future__ import annotations

import json
import shlex
import subprocess
from pathlib import Path

LAB_BIN = "/app/lab/build/lab"
VALIDATE_BIN = "/app/lab/build/validate"
REFERENCE_BIN = "/opt/lab_ref"
RESULT_FILE = "/app/benchmark_result.json"
BIN_ARGS_ENV = "/app/bin_args.env"


def _load_bin_args() -> tuple[list[str], list[str]]:
    """Read VALIDATE_ARGS / LAB_ARGS baked by the port script (if present)."""
    validate_args: list[str] = []
    lab_args: list[str] = []
    p = Path(BIN_ARGS_ENV)
    if not p.exists():
        return validate_args, lab_args
    for line in p.read_text().splitlines():
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        val = val.strip()
        if not val:
            continue
        toks = shlex.split(val)
        if key == "VALIDATE_ARGS":
            validate_args = toks
        elif key == "LAB_ARGS":
            lab_args = toks
    return validate_args, lab_args


def _run_benchmark(binary: str, out_path: str, lab_args: list[str]) -> float:
    """Run a google-benchmark binary with repetitions and return the median cpu_time."""
    cmd = [
        binary,
        *lab_args,
        "--benchmark_min_time=1s",
        "--benchmark_repetitions=3",
        "--benchmark_report_aggregates_only=true",
        "--benchmark_out_format=json",
        f"--benchmark_out={out_path}",
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    data = json.loads(Path(out_path).read_text())
    benchmarks = data.get("benchmarks", [])
    assert benchmarks, f"benchmark output empty: {data}"
    for b in benchmarks:
        if b.get("aggregate_name") == "median":
            return float(b["cpu_time"])
    return float(benchmarks[0]["cpu_time"])


def test_build_artifacts_exist() -> None:
    assert Path(LAB_BIN).exists(), f"{LAB_BIN} missing — build probably failed"
    assert Path(VALIDATE_BIN).exists(), f"{VALIDATE_BIN} missing — build probably failed"
    assert Path(REFERENCE_BIN).exists(), f"{REFERENCE_BIN} missing — Dockerfile did not bake the reference"


def test_correctness() -> None:
    validate_args, _ = _load_bin_args()
    result = subprocess.run([VALIDATE_BIN, *validate_args], capture_output=True, text=True)
    assert result.returncode == 0, (
        f"validate exited {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "Successful" in result.stdout, (
        f"validate did not print success marker:\n{result.stdout}"
    )


def test_speedup_measured() -> None:
    """Measure speedup and persist it. Not a gate — raw speedup is the reward."""
    _, lab_args = _load_bin_args()
    ref_time = _run_benchmark(REFERENCE_BIN, "/tmp/ref.json", lab_args)
    agent_time = _run_benchmark(LAB_BIN, "/tmp/agent.json", lab_args)
    assert agent_time > 0, "agent binary reported zero cpu_time"
    speedup = ref_time / agent_time
    payload = {
        "reference_cpu_time": ref_time,
        "agent_cpu_time": agent_time,
        "speedup": speedup,
    }
    Path(RESULT_FILE).write_text(json.dumps(payload, indent=2))
    print(f"REFERENCE: {ref_time:.6f}")
    print(f"AGENT:     {agent_time:.6f}")
    print(f"SPEEDUP:   {speedup:.6f}x")
