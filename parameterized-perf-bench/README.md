# parameterized-perf-bench

A KernelBench-style parameterized C++ optimization benchmark for LLM coding agents,
built on Harbor. Three task families — `kv_store`, `sort`, `producer_consumer_queue`
— share a workload and vary the optimization metric (avg / p99 / worst-case /
weighted), so the same problem statement steers different optimal data structures.

**Reward** = `ref_time / agent_time`, uncapped. Correctness is a hard gate.

## Anti-overfitting design

The workload is pre-compiled to `/opt/workload.o` inside the task image. Agents
link against it but cannot read or modify the source — they must infer the workload
from `instruction.md`. This makes the optimization problem structurally honest
rather than relying on adversarial review of agent diffs.

## Layout

- `families/` — task templates (kv_store, sort, producer_consumer_queue) and shared
  C++ helpers.
- `templates/` — Dockerfile / instruction.md / test.sh templates rendered per task.
- `configs/` — generator configs (e.g. `kv-diverse.json` produces 12 KV tasks varying
  workload skew × metric).
- `generate_suite.py` / `generate_task.py` — task generator. Zipf sampling uses
  Hörmann–Derflinger rejection-inversion (Hörmann & Derflinger, *ACM TOMS* 22(2),
  1996) for O(1) init/sample, avoiding the verifier-timeout-inducing 1M-pow init
  of naïve CDF construction.
- `dashboard.py` — Task × Model matrix dashboard (median-of-k, crown winners,
  ULTIMATE geomean row, click-to-view solution + LLM summary).
- `summarize_solutions.py` — caches one-line claude-haiku summaries of agent C++
  solutions, keyed by SHA1 of the dashboard's concatenated code.
- `summaries_cache.json` — 338 cached summaries.
- `dashboard.html`, `dashboard-5min.html`, `dashboard-1hr.html` — rendered snapshots
  of the latest sweeps.

## Generating tasks

```bash
python3 generate_suite.py --configs configs/kv-diverse.json --seeds 42
```

This produces 12 KV diverse tasks (read-heavy avg/p99, hotkey avg/p99, churn avg/max,
rangescan, sequential, insert-heavy, realtime, weighted read/write).

## Running a sweep

Sweep configs live as JSON files. Concurrency should be set to total trial count
(Modal will queue what it can't immediately schedule):

```bash
harbor/.venv/bin/harbor run -c sweep-config.json
```

`TIMER_BUDGET_SEC` is a *visible countdown* the agent sees via `/usr/local/bin/timer`
— it is not a hard kill. The hard cutoff is Harbor's `agent_timeout`.

## Dashboards

```bash
python3 dashboard.py --jobs-dir ../jobs --output dashboard.html
python3 dashboard.py --jobs-dir ../jobs --output dashboard-5min.html \
    --job-filter sweep-kv-5min-k7
python3 dashboard.py --jobs-dir ../jobs --output dashboard-1hr.html \
    --job-filter sweep-kv-1hr-k3
```

Cell value is **median-of-k** speedup. Row winner gets a 👑 + yellow outline.
ULTIMATE row is geomean of per-task medians per model. Click any cell for the
solution code + LLM summary; click the task name (📋) for the rendered
`task.toml` + `instruction.md`.

To regenerate summaries (requires `OPENROUTER_API_KEY` in `.env`):

```bash
python3 summarize_solutions.py
```

## Models swept

`anthropic/claude-opus-4.6`, `openai/gpt-5.4`, `google/gemini-3.1-pro-preview`,
`x-ai/grok-4.20`, `deepseek/deepseek-r1`, `z-ai/glm-5.1`, `qwen/qwen3.5-27b`,
`qwen/qwen3-8b` (all via OpenRouter).

## Latest sweep sizes

- `sweep-kv-5min-k7` — 5-min budget, k=7 attempts → 707 trials.
- `sweep-kv-1hr-k3` — 1-hr budget, k=3 attempts → 324 trials.

## Disk hygiene

Long-running agent loops (notably grok / qwen8b) generate huge `debug.json` files
under `jobs/`. To reclaim space without losing trial history:

```bash
find jobs -type f -name "debug.json" -delete
```

(One run of this recovered 110G during development.)

## Known caveats

- `kv-churn-max-seed42` (verifier timeout) and `kv-sequential-avg-seed42` (Modal
  RemoteError) are known-failing tasks awaiting investigation.
- ~65 errors per model in the 5-min sweep were not decomposed by cause; they're a
  mix of LiteLLM rate limits, Modal sandbox creation throttling (5/sec), and agent
  setup failures.
- Cost not aggregated per sweep yet; per-trial `cost_usd` is in the dashboard.
