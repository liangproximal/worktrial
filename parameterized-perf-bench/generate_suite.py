#!/usr/bin/env python3
"""Batch-generate a suite of Harbor performance tasks from preset configs."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CONFIGS_DIR = SCRIPT_DIR / "configs"


def main():
    parser = argparse.ArgumentParser(description="Generate a suite of performance tasks")
    parser.add_argument("--output-dir", required=True,
                        help="Root directory for generated tasks")
    parser.add_argument("--configs", nargs="*",
                        help="Config files to use (default: all in configs/)")
    parser.add_argument("--seeds", type=int, nargs="*", default=[42, 137, 256],
                        help="Seeds to use for each config (default: 42 137 256)")
    args = parser.parse_args()

    output_root = Path(args.output_dir)
    output_root.mkdir(parents=True, exist_ok=True)

    if args.configs:
        config_files = [Path(c) for c in args.configs]
    else:
        config_files = sorted(CONFIGS_DIR.glob("*.json"))

    if not config_files:
        print("No config files found!", file=sys.stderr)
        sys.exit(1)

    generated = []
    for config_path in config_files:
        with open(config_path) as f:
            configs = json.load(f)

        # A config file can contain a single config or a list
        if isinstance(configs, dict):
            configs = [configs]

        for config in configs:
            family = config["family"]
            params = config.get("params", {})
            label = config.get("name", config.get("label", family))

            for seed in args.seeds:
                task_name = f"{label}-seed{seed}"
                task_dir = output_root / task_name

                cmd = [
                    sys.executable, str(SCRIPT_DIR / "generate_task.py"),
                    "--config", json.dumps({"family": family, "params": params, "seed": seed}),
                    "--output", str(task_dir),
                ]
                print(f"Generating {task_name}...")
                result = subprocess.run(cmd, capture_output=True, text=True)
                if result.returncode != 0:
                    print(f"  FAILED: {result.stderr}", file=sys.stderr)
                else:
                    generated.append(task_name)
                    print(f"  OK: {task_dir}")

    print(f"\nGenerated {len(generated)} tasks.")


if __name__ == "__main__":
    main()
