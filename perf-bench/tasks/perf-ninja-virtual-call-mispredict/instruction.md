# perf-ninja: virtual_call_mispredict

**Goal:** edit `solution.cpp` (and `solution.h` if needed) inside `/app/lab/` to make the benchmark run faster than the frozen reference at `/opt/lab_ref`. Reward = `ref_time / agent_time`, uncapped. Higher is better.

See `/app/lab/README.md` for context on what this lab is about.

## What you may edit
- **Edit:** `solution.cpp`, `solution.h`
- **Do not edit:** `bench.cpp`, `validate.cpp`

## Iterate
```
cd /app/lab
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j
./build/validate && score
```
Run this loop after every edit. `validate` must exit zero — any failure zeros the reward. `score` prints the speedup vs the reference.
