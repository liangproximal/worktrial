# perf-bench

23 performance optimization labs from [dendibakh/perf-ninja](https://github.com/dendibakh/perf-ninja), packaged as [Harbor](https://www.harborframework.com/) tasks so you can benchmark coding agents against them on a reproducible x86 sandbox.

Each task gives the agent a CMake project with a benchmark (`./build/lab`) and a correctness check (`./build/validate`). Inside the container, a frozen reference binary built from the same sources lives at `/opt/lab_ref`. The reward is `ref_time / agent_time` — raw speedup, uncapped. Correctness gates first: any `validate` failure zeroes the reward.

## Running

```bash
# Run all 23 tasks against an agent on Modal.
harbor run -e modal -p tasks/ -a terminus-2 \
  -m openrouter/anthropic/claude-opus-4.6 \
  -k 3 -n 100 --job-name my-sweep

# Just one task, interactive shell to try by hand:
harbor task start-env -p tasks/perf-ninja-function-inlining-1 -e modal
```

Inside the container:
```bash
cd /app/lab
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j
./build/validate
./build/lab      --benchmark_repetitions=3 --benchmark_report_aggregates_only=true
/opt/lab_ref     --benchmark_repetitions=3 --benchmark_report_aggregates_only=true
```

## Layout

```
tasks/                       23 Harbor task directories
  perf-ninja-<lab-name>/
    environment/             Dockerfile + labs/ sources + bin_args.env
    solution/optimized/      oracle answer (the golden diff)
    tests/                   test.sh + test_outputs.py
    task.toml                harbor task manifest
    instruction.md           what the agent is told

scripts/
  port_perf_ninja_lab.sh     port a new lab from perf-ninja into a task
  smoke_test_port.sh         docker build + oracle + bench sanity check
  task_template/             test.sh and test_outputs.py used at port time
```

## Porting a new lab

```bash
git clone https://github.com/dendibakh/perf-ninja /tmp/perf-ninja
cd /tmp/perf-ninja && git fetch origin main golden
PERF_NINJA=/tmp/perf-ninja scripts/port_perf_ninja_lab.sh core_bound vectorization_1
```

The script copies the lab from `main`, the solution diff from `golden`, patches a few compiler/cmake things so it builds cleanly under both clang and gcc on an x86-64-v3 baseline, and writes a complete Harbor task directory.

## Quirks baked in

- **`-march=x86-64-v3`, not `-march=native`.** Modal's build sandbox can be beefier than the run sandbox; `native` picked up AVX512 at build time and SIGILL'd at run time. v3 (AVX2 baseline) runs on every Modal machine.
- **Clang forced everywhere.** Some upstream labs use `__builtin_unpredictable` which is clang-only, and golden solutions assume clang codegen.
- **Deterministic seeds.** `std::random_device` in `init.cpp` / `validate.cpp` is rewritten to a fixed seed so the reference and agent binaries see identical inputs.
- **CLI args baked at port time.** Some labs (e.g., `mem_order_violation_1`) need positional args passed to `validate` and `lab`. The port script extracts `VALIDATE_ARGS` / `LAB_ARGS` from the lab's `CMakeLists.txt` and writes them to `bin_args.env`; the verifier loads and passes them at benchmark time.

## Results

A pre-rendered dashboard from a recent sweep lives at [`results/results.html`](results/results.html) — open it in a browser for a sortable leaderboard, a per-task heatmap (click a cell to jump to that model's code), and trial-level details with the full solution source.

Methodology notes for the bundled snapshot:
- 8 models × 23 tasks × up to 8 attempts (3 from `sweep-v2`, 5 from `sweep-v3`), run on Modal with pinned CPUs.
- `qwen3-8b` dropped (couldn't complete enough trials to be comparable).
- To equalize sample size, each remaining model is capped at its first 63 valid trials.
- Infrastructure failures (`reward==0 AND steps==0`, i.e. sandbox never booted) are dropped.
- Rewards and resource metrics are reported raw — no winsorization or clipping. One `dep-chains-2` trial registered a 59M× speedup because the compiler folded the work loop to ~0 ns; one `gpt-5.4` `mem-alignment-1` trial burned $694 on 1,483 steps. Both are visible in the dashboard. The right fix for the former is task hardening (`DoNotOptimize` / data-dependency chains), not post-hoc clipping; the right fix for the latter is a per-trial step or cost budget in the agent harness. Both tracked as open items.

To regenerate from your own sweep output:

```bash
python3 generate_results.py jobs/ results.html
```

The script expects `jobs/sweep-v2-*` or `jobs/sweep-v3-*` subdirectories, each with per-trial `result.json` files (Harbor's default layout).

## Attribution

The lab sources and golden solutions are upstream from [dendibakh/perf-ninja](https://github.com/dendibakh/perf-ninja) (MIT). This repo is just the glue that wraps each lab as a Harbor task.
