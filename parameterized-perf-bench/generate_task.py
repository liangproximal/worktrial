#!/usr/bin/env python3
"""Generate a Harbor-format performance optimization task from a parameterized spec."""

import argparse
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
FAMILIES_DIR = SCRIPT_DIR / "families"
TEMPLATES_DIR = SCRIPT_DIR / "templates"


def render_template(text: str, replacements: dict[str, str]) -> str:
    """Simple {{KEY}} replacement."""
    for key, value in replacements.items():
        text = text.replace(f"{{{{{key}}}}}", str(value))
    return text


def parse_key_dist(dist_str: str) -> str:
    """Parse key distribution string and return C++ code for next_key()."""
    if dist_str == "uniform":
        return """
static uint64_t next_key(std::mt19937_64& rng) {
    return rng() % KEY_SPACE;
}
"""
    elif dist_str == "sequential":
        return """
static std::atomic<uint64_t> seq_counter_{0};
static uint64_t next_key(std::mt19937_64& /*rng*/) {
    return seq_counter_.fetch_add(1) % KEY_SPACE;
}
"""
    elif dist_str.startswith("zipf("):
        alpha = float(dist_str[5:-1])
        # Rejection-inversion sampling (Hörmann & Derflinger 1996): O(1) per sample,
        # O(1) init (5 pow/log calls instead of KEY_SPACE of them). For alpha > 1.
        # Falls back to CDF+binary-search for alpha <= 1 (Hörmann's method assumes >1).
        if alpha > 1.0:
            return f"""
// Zipf distribution with alpha={alpha} — rejection-inversion sampling (O(1) per sample)
// Reference: Hörmann & Derflinger (1996)
constexpr double ZIPF_ALPHA = {alpha};
static double zipf_H_x1m1_;
static double zipf_H_N_;
static double zipf_s_;
static bool zipf_init_done_ = false;

static inline double zipf_H(double x) {{
    return std::exp((1.0 - ZIPF_ALPHA) * std::log(x)) / (1.0 - ZIPF_ALPHA);
}}
static inline double zipf_H_inv(double y) {{
    return std::exp(std::log(y * (1.0 - ZIPF_ALPHA)) / (1.0 - ZIPF_ALPHA));
}}

static void init_zipf() {{
    if (zipf_init_done_) return;
    zipf_H_x1m1_ = zipf_H(1.5) - 1.0;
    zipf_H_N_ = zipf_H(static_cast<double>(KEY_SPACE) + 0.5);
    zipf_s_ = 1.0 - zipf_H_inv(zipf_H(2.5) - std::pow(2.0, -ZIPF_ALPHA));
    zipf_init_done_ = true;
}}

static uint64_t next_key(std::mt19937_64& rng) {{
    init_zipf();
    std::uniform_real_distribution<double> u(0.0, 1.0);
    while (true) {{
        double r = u(rng) * (zipf_H_N_ - zipf_H_x1m1_) + zipf_H_x1m1_;
        double x = zipf_H_inv(r);
        uint64_t k = static_cast<uint64_t>(std::floor(x + 0.5));
        if (k < 1) k = 1;
        if (k > KEY_SPACE) k = KEY_SPACE;
        if (k - x <= zipf_s_ ||
            r >= zipf_H(static_cast<double>(k) + 0.5) - std::pow(static_cast<double>(k), -ZIPF_ALPHA)) {{
            return k - 1;  // 0-indexed
        }}
    }}
}}
"""
        else:
            # alpha <= 1: use CDF + binary search, but with the single-loop optimization
            return f"""
// Zipf distribution with alpha={alpha} (<=1, using CDF + binary search)
// Single-pass CDF construction: KEY_SPACE pow calls instead of 2*KEY_SPACE.
static std::vector<double> zipf_cdf_;
static void init_zipf() {{
    if (!zipf_cdf_.empty()) return;
    zipf_cdf_.resize(KEY_SPACE);
    double running = 0.0;
    for (uint64_t i = 0; i < KEY_SPACE; i++) {{
        running += 1.0 / std::pow(static_cast<double>(i + 1), {alpha});
        zipf_cdf_[i] = running;
    }}
    double inv_total = 1.0 / running;
    for (uint64_t i = 0; i < KEY_SPACE; i++) {{
        zipf_cdf_[i] *= inv_total;
    }}
}}

static uint64_t next_key(std::mt19937_64& rng) {{
    init_zipf();
    std::uniform_real_distribution<double> u(0.0, 1.0);
    double r = u(rng);
    auto it = std::lower_bound(zipf_cdf_.begin(), zipf_cdf_.end(), r);
    return static_cast<uint64_t>(it - zipf_cdf_.begin());
}}
"""
    elif dist_str.startswith("hotspot("):
        inner = dist_str[8:-1]
        parts = inner.split(",")
        frac = float(parts[0].strip())
        hot_pct = float(parts[1].strip())
        return f"""
// Hotspot distribution: {hot_pct*100}% of accesses go to {frac*100}% of keys
static uint64_t next_key(std::mt19937_64& rng) {{
    std::uniform_real_distribution<double> u(0.0, 1.0);
    double r = u(rng);
    uint64_t hot_keys = static_cast<uint64_t>(KEY_SPACE * {frac});
    if (hot_keys == 0) hot_keys = 1;
    if (r < {hot_pct}) {{
        return rng() % hot_keys;
    }} else {{
        return hot_keys + (rng() % (KEY_SPACE - hot_keys));
    }}
}}
"""
    else:
        raise ValueError(f"Unknown key distribution: {dist_str}")


def parse_sort_distribution(dist_str: str, element_type: str) -> str:
    """Return C++ code for generate_data_impl()."""
    if element_type == "uint64":
        make_elem = "static_cast<Element>(rng())"
    elif element_type == "string":
        make_elem = """[&]() -> Element {
            Element s(32, ' ');
            for (auto& c : s) c = 'a' + (rng() % 26);
            return s;
        }()"""
    elif element_type.startswith("struct"):
        make_elem = """[&]() -> Element {
            Element e;
            e.key = rng();
            for (size_t j = 0; j < sizeof(e.payload); j++)
                e.payload[j] = static_cast<char>(rng() & 0xFF);
            return e;
        }()"""
    else:
        raise ValueError(f"Unknown element type: {element_type}")

    if dist_str == "random":
        return f"""
static std::vector<Element> generate_data_impl(std::mt19937_64& rng) {{
    std::vector<Element> data(N);
    for (size_t i = 0; i < N; i++) {{
        data[i] = {make_elem};
    }}
    return data;
}}
"""
    elif dist_str.startswith("nearly_sorted("):
        swap_pct = float(dist_str[14:-1])
        return f"""
static std::vector<Element> generate_data_impl(std::mt19937_64& rng) {{
    std::vector<Element> data(N);
    for (size_t i = 0; i < N; i++) {{
        data[i] = {make_elem};
    }}
    std::sort(data.begin(), data.end());
    // Swap {swap_pct*100}% of adjacent pairs
    size_t swaps = static_cast<size_t>(N * {swap_pct});
    std::uniform_int_distribution<size_t> idx(0, N - 2);
    for (size_t i = 0; i < swaps; i++) {{
        size_t j = idx(rng);
        std::swap(data[j], data[j + 1]);
    }}
    return data;
}}
"""
    elif dist_str == "reversed":
        return f"""
static std::vector<Element> generate_data_impl(std::mt19937_64& rng) {{
    std::vector<Element> data(N);
    for (size_t i = 0; i < N; i++) {{
        data[i] = {make_elem};
    }}
    std::sort(data.begin(), data.end());
    std::reverse(data.begin(), data.end());
    return data;
}}
"""
    elif dist_str.startswith("few_unique("):
        k = int(dist_str[11:-1])
        return f"""
static std::vector<Element> generate_data_impl(std::mt19937_64& rng) {{
    // Generate {k} unique values, then fill array by sampling from them
    std::vector<Element> uniques({k});
    for (size_t i = 0; i < {k}; i++) {{
        uniques[i] = {make_elem};
    }}
    std::vector<Element> data(N);
    std::uniform_int_distribution<size_t> pick(0, {k} - 1);
    for (size_t i = 0; i < N; i++) {{
        data[i] = uniques[pick(rng)];
    }}
    return data;
}}
"""
    else:
        raise ValueError(f"Unknown sort distribution: {dist_str}")


def get_element_type_def(element_type: str, params: dict) -> str:
    """Return C++ type definition for sort elements."""
    if element_type == "uint64":
        return "using Element = uint64_t;"
    elif element_type == "string":
        return "using Element = std::string;"
    elif element_type.startswith("struct"):
        m = re.search(r'bytes\((\d+)\)', element_type)
        payload_size = int(m.group(1)) if m else 64
        return f"""struct Element {{
    uint64_t key;
    char payload[{payload_size}];
    bool operator==(const Element& o) const {{
        return key == o.key && std::memcmp(payload, o.payload, sizeof(payload)) == 0;
    }}
    bool operator<(const Element& o) const {{ return key < o.key; }}
    bool operator>(const Element& o) const {{ return key > o.key; }}
    bool operator<=(const Element& o) const {{ return key <= o.key; }}
    bool operator>=(const Element& o) const {{ return key >= o.key; }}
}};"""
    else:
        raise ValueError(f"Unknown element type: {element_type}")


METRIC_NAMES = {
    "avg_throughput": 0,
    "p99_lookup": 1,
    "p99_insert": 2,
    "p99_all": 3,
    "max_any": 4,
    "weighted_avg": 5,
}

METRIC_DESCRIPTIONS = {
    "avg_throughput": "Your reward is based on **total throughput** — the time to run all operations end-to-end. Minimize total wall-clock time.",
    "p99_lookup": "Your reward is based on **p99 lookup latency** — the 99th percentile time of individual lookup operations. A single slow lookup hurts you. Avoid operations that cause latency spikes (e.g., hash table resizes during reads).",
    "p99_insert": "Your reward is based on **p99 insert latency** — the 99th percentile time of individual insert operations. Amortized O(1) inserts with occasional huge resizes will score poorly. Consider incremental resize strategies.",
    "p99_all": "Your reward is based on **p99 latency across ALL operation types** — the 99th percentile of every individual operation. No single operation type can have tail spikes.",
    "max_any": "Your reward is based on **worst-case latency** — the single slowest operation of any type. This is a hard real-time constraint. Any amortized data structure (hash table resize, vector realloc) will be punished by its worst single operation. Consider bounded worst-case structures.",
    "weighted_avg": None,  # built dynamically
}


def generate_kv_task(params: dict, seed: int, output_dir: Path):
    """Generate a key_value_store task."""
    family_dir = FAMILIES_DIR / "key_value_store"

    insert_ratio = params.get("insert_ratio", 0.3)
    lookup_ratio = params.get("lookup_ratio", 0.6)
    delete_ratio = params.get("delete_ratio", 0.05)
    range_scan_ratio = params.get("range_scan_ratio", 0.05)
    key_dist = params.get("key_dist", "uniform")
    key_space = params.get("key_space", 1000000)
    value_size = params.get("value_size", 64)
    total_ops = params.get("total_ops", 10000000)

    # Metric configuration
    metric = params.get("metric", "avg_throughput")
    metric_mode = METRIC_NAMES.get(metric, 0)
    weights = params.get("weights", {})
    weight_insert = weights.get("insert", 1.0)
    weight_lookup = weights.get("lookup", 1.0)
    weight_delete = weights.get("delete", 1.0)
    weight_range_scan = weights.get("range_scan", 1.0)

    # Read workload template
    wl_template = (family_dir / "workload_template.cpp").read_text()

    # Generate key distribution code
    key_dist_code = parse_key_dist(key_dist)

    # Fill in workload template
    workload_cpp = render_template(wl_template, {
        "INSERT_RATIO": str(insert_ratio),
        "LOOKUP_RATIO": str(lookup_ratio),
        "DELETE_RATIO": str(delete_ratio),
        "RANGE_SCAN_RATIO": str(range_scan_ratio),
        "KEY_SPACE": str(key_space),
        "VALUE_SIZE": str(value_size),
        "TOTAL_OPS": str(total_ops),
        "SEED": str(seed),
        "KEY_DIST_CODE": key_dist_code,
        "METRIC_MODE": str(metric_mode),
        "WEIGHT_INSERT": str(weight_insert),
        "WEIGHT_LOOKUP": str(weight_lookup),
        "WEIGHT_DELETE": str(weight_delete),
        "WEIGHT_RANGE_SCAN": str(weight_range_scan),
    })

    # Build metric description for the agent
    if metric == "weighted_avg":
        parts = []
        if weight_insert != 0: parts.append(f"{weight_insert}x insert")
        if weight_lookup != 0: parts.append(f"{weight_lookup}x lookup")
        if weight_delete != 0: parts.append(f"{weight_delete}x delete")
        if weight_range_scan != 0: parts.append(f"{weight_range_scan}x range_scan")
        metric_desc = f"Your reward is based on a **weighted average latency**: {', '.join(parts)}. Optimize the highest-weighted operations first."
    else:
        metric_desc = METRIC_DESCRIPTIONS.get(metric, METRIC_DESCRIPTIONS["avg_throughput"])

    # Build workload description for instruction.md
    workload_desc = f"""The workload runs many operations with the following mix:
- {insert_ratio*100:.0f}% inserts, {lookup_ratio*100:.0f}% lookups, {delete_ratio*100:.0f}% deletes, {range_scan_ratio*100:.0f}% range scans
- Key distribution: {key_dist}
- Keys are `uint64_t`. The key space is not known at compile time — your solution must work for any range.
- Values are short strings (tens of bytes)

**Optimization objective:**
{metric_desc}"""

    task_name = output_dir.name
    metric_tag = f", metric={metric}" if metric != "avg_throughput" else ""
    description = f"Parameterized key_value_store — {key_dist} distribution, {total_ops} ops{metric_tag}"

    # Generate oracle: flat direct-indexed array (works because keys are bounded)
    # Constants must not conflict with workload.cpp's constexpr definitions,
    # so we use different names prefixed with KV_ORACLE_.
    oracle_h = f"""#pragma once
#include <cstdint>
#include <string>
#include <optional>
#include <vector>
#include <utility>
#include <cstring>

struct KeyValueStore {{
    static constexpr size_t CAPACITY = {key_space};
    static constexpr size_t VSIZE = {value_size};

    std::vector<uint8_t> present_;
    std::vector<char> values_;

    KeyValueStore() : present_(CAPACITY, 0), values_(CAPACITY * VSIZE, 0) {{}}

    void insert(uint64_t key, const std::string& value);
    std::optional<std::string> lookup(uint64_t key) const;
    bool remove(uint64_t key);
    void range_scan(uint64_t lo, uint64_t hi,
                    std::vector<std::pair<uint64_t, std::string>>& out) const;
}};
"""
    oracle_cpp = f"""#include "solution.h"

void KeyValueStore::insert(uint64_t key, const std::string& value) {{
    present_[key] = 1;
    std::memcpy(values_.data() + key * VSIZE, value.data(),
                std::min(value.size(), VSIZE));
}}

std::optional<std::string> KeyValueStore::lookup(uint64_t key) const {{
    if (!present_[key]) return std::nullopt;
    return std::string(values_.data() + key * VSIZE, VSIZE);
}}

bool KeyValueStore::remove(uint64_t key) {{
    if (!present_[key]) return false;
    present_[key] = 0;
    return true;
}}

void KeyValueStore::range_scan(uint64_t lo, uint64_t hi,
                               std::vector<std::pair<uint64_t, std::string>>& out) const {{
    out.clear();
    if (hi >= CAPACITY) hi = CAPACITY - 1;
    for (uint64_t k = lo; k <= hi; ++k) {{
        if (present_[k]) {{
            out.emplace_back(k, std::string(values_.data() + k * VSIZE, VSIZE));
        }}
    }}
}}
"""

    _write_task(output_dir, "key_value_store", task_name, description,
                workload_desc, workload_cpp, family_dir,
                oracle_solution_h=oracle_h, oracle_solution_cpp=oracle_cpp)


def generate_sort_task(params: dict, seed: int, output_dir: Path):
    """Generate a sort task."""
    family_dir = FAMILIES_DIR / "sort"

    n = params.get("n", 1000000)
    element_type = params.get("element_type", "uint64")
    distribution = params.get("distribution", "random")

    # Generate element type definition
    element_type_def = get_element_type_def(element_type, params)

    # Read solution.h template
    sol_h_template = (family_dir / "solution_h_template").read_text()
    solution_h = render_template(sol_h_template, {"ELEMENT_TYPE_DEF": element_type_def})

    # Read workload template
    wl_template = (family_dir / "workload_template.cpp").read_text()
    generate_data_code = parse_sort_distribution(distribution, element_type)

    workload_cpp = render_template(wl_template, {
        "N": str(n),
        "SEED": str(seed),
        "DISTRIBUTION": distribution,
        "GENERATE_DATA_CODE": generate_data_code,
    })

    workload_desc = f"""The workload sorts {n:,} elements.
- Element type: {element_type}
- Distribution: {distribution}

The naive reference uses `std::sort`. Your goal is to beat it."""

    task_name = output_dir.name
    description = f"Parameterized sort — {element_type}, {distribution}, n={n}"

    # Generate oracle for sort (radix sort for uint64, std::sort for others)
    sort_oracle_cpp = None
    if element_type == "uint64":
        sort_oracle_cpp = (family_dir / "oracle.cpp").read_text() if (family_dir / "oracle.cpp").exists() else None

    _write_task(output_dir, "sort", task_name, description,
                workload_desc, workload_cpp, family_dir,
                custom_solution_h=solution_h,
                oracle_solution_cpp=sort_oracle_cpp)


def generate_pcq_task(params: dict, seed: int, output_dir: Path):
    """Generate a producer_consumer_queue task."""
    family_dir = FAMILIES_DIR / "producer_consumer_queue"

    n_producers = params.get("n_producers", 2)
    n_consumers = params.get("n_consumers", 2)
    message_size = params.get("message_size", 64)
    burst_size = params.get("burst_size", 100)
    total_messages = params.get("total_messages", 1000000)

    if message_size < 8:
        message_size = 8  # minimum for checksum code

    # Read workload template
    wl_template = (family_dir / "workload_template.cpp").read_text()

    workload_cpp = render_template(wl_template, {
        "N_PRODUCERS": str(n_producers),
        "N_CONSUMERS": str(n_consumers),
        "MESSAGE_SIZE": str(message_size),
        "BURST_SIZE": str(burst_size),
        "TOTAL_MESSAGES": str(total_messages),
        "SEED": str(seed),
    })

    workload_desc = f"""The workload pushes {total_messages:,} messages through a thread-safe queue.
- {n_producers} producer threads, {n_consumers} consumer threads
- Message size: {message_size} bytes
- Burst size: {burst_size} messages per producer burst
- The naive reference uses `std::queue` + `std::mutex` + `std::condition_variable`."""

    task_name = output_dir.name
    description = f"Parameterized producer_consumer_queue — {n_producers}P/{n_consumers}C, {total_messages} msgs"

    _write_task(output_dir, "producer_consumer_queue", task_name, description,
                workload_desc, workload_cpp, family_dir)


def _write_task(output_dir: Path, family: str, task_name: str,
                description: str, workload_desc: str,
                workload_cpp: str, family_dir: Path,
                custom_solution_h: str | None = None,
                oracle_solution_h: str | None = None,
                oracle_solution_cpp: str | None = None):
    """Write all task files to output_dir."""
    env_dir = output_dir / "environment"
    sol_dir = output_dir / "solution" / "optimized"
    test_dir = output_dir / "tests" / "pristine"

    env_dir.mkdir(parents=True, exist_ok=True)
    sol_dir.mkdir(parents=True, exist_ok=True)
    test_dir.mkdir(parents=True, exist_ok=True)

    # task.toml
    task_toml = render_template(
        (TEMPLATES_DIR / "task.toml.template").read_text(),
        {"task_name": task_name, "description": description}
    )
    (output_dir / "task.toml").write_text(task_toml)

    # instruction.md
    instruction = render_template(
        (TEMPLATES_DIR / "instruction.md.template").read_text(),
        {"family": family, "workload_description": workload_desc}
    )
    (output_dir / "instruction.md").write_text(instruction)

    # environment files
    shutil.copy(TEMPLATES_DIR / "Dockerfile.template", env_dir / "Dockerfile")
    shutil.copy(TEMPLATES_DIR / "score.sh", env_dir / "score.sh")
    shutil.copy(TEMPLATES_DIR / "timer.sh", env_dir / "timer.sh")
    os.chmod(env_dir / "timer.sh", 0o755)

    # solution.h
    if custom_solution_h:
        (env_dir / "solution.h").write_text(custom_solution_h)
    else:
        shutil.copy(family_dir / "solution.h", env_dir / "solution.h")

    # reference.cpp
    shutil.copy(family_dir / "reference.cpp", env_dir / "reference.cpp")

    # solution.cpp = copy of reference.cpp (agent's starting point)
    shutil.copy(family_dir / "reference.cpp", env_dir / "solution.cpp")

    # workload.cpp (generated)
    (env_dir / "workload.cpp").write_text(workload_cpp)

    # tests
    shutil.copy(TEMPLATES_DIR / "test.sh", output_dir / "tests" / "test.sh")
    shutil.copy(TEMPLATES_DIR / "test_outputs.py", output_dir / "tests" / "test_outputs.py")

    # pristine copies (tamper protection)
    # workload.cpp goes to pristine so the verifier can recompile the object file
    (test_dir / "workload.cpp").write_text(workload_cpp)
    shutil.copy(family_dir / "reference.cpp", test_dir / "reference.cpp")
    # Also store a build script for the verifier to rebuild workload.o
    build_pristine = """#!/bin/bash
set -eu
cd /tests/pristine
clang++ -O3 -std=c++17 -march=x86-64 -c workload.cpp -o workload.o
"""
    (test_dir / "build_workload.sh").write_text(build_pristine)
    os.chmod(test_dir / "build_workload.sh", 0o755)

    # solution/solve.sh (oracle)
    solve_sh = """#!/bin/bash
set -euo pipefail
for f in /solution/optimized/*; do
  [[ -e "$f" ]] || continue
  name=$(basename "$f")
  cp "$f" "/app/$name"
  echo "installed $name"
done
echo "Oracle solution installed."
"""
    (output_dir / "solution" / "solve.sh").write_text(solve_sh)
    os.chmod(output_dir / "solution" / "solve.sh", 0o755)

    # Oracle optimized solution
    if oracle_solution_cpp:
        (sol_dir / "solution.cpp").write_text(oracle_solution_cpp)
    elif (family_dir / "oracle.cpp").exists():
        shutil.copy(family_dir / "oracle.cpp", sol_dir / "solution.cpp")

    if oracle_solution_h:
        (sol_dir / "solution.h").write_text(oracle_solution_h)
    elif (family_dir / "oracle_solution.h").exists():
        shutil.copy(family_dir / "oracle_solution.h", sol_dir / "solution.h")

    # Make scripts executable
    os.chmod(env_dir / "score.sh", 0o755)
    os.chmod(output_dir / "tests" / "test.sh", 0o755)

    print(f"Generated task: {output_dir}")


FAMILY_GENERATORS = {
    "key_value_store": generate_kv_task,
    "sort": generate_sort_task,
    "producer_consumer_queue": generate_pcq_task,
}


def main():
    parser = argparse.ArgumentParser(description="Generate a Harbor performance task")
    parser.add_argument("--config", required=True,
                        help="JSON config string or path to JSON file")
    parser.add_argument("--output", required=True,
                        help="Output directory for the generated task")
    args = parser.parse_args()

    # Parse config
    if os.path.isfile(args.config):
        with open(args.config) as f:
            config = json.load(f)
    else:
        config = json.loads(args.config)

    family = config["family"]
    params = config.get("params", {})
    seed = config.get("seed", 42)

    if family not in FAMILY_GENERATORS:
        print(f"Unknown family: {family}. Available: {list(FAMILY_GENERATORS.keys())}",
              file=sys.stderr)
        sys.exit(1)

    output_dir = Path(args.output)
    FAMILY_GENERATORS[family](params, seed, output_dir)


if __name__ == "__main__":
    main()
