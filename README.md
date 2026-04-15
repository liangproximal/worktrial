# proximal-work-trial

Combined deliverable for the Proximal AI work trial: benchmarking frontier LLM
coding agents on systems-level C++ optimization tasks, using the Harbor evaluation
framework.

**📄 Full writeup:** [`WRITEUP.pdf`](WRITEUP.pdf) · source: [`WRITEUP.tex`](WRITEUP.tex)

## Sub-projects

### [`perf-bench/`](perf-bench/)
23 perf-ninja labs ported to Harbor tasks with a hardened, tamper-resistant
evaluation harness and an HTML results dashboard. Reward = uncapped
`ref_time / agent_time`. Final filtered leaderboard (geomean speedup, n=63 valid
trials per model):

| Model | Geomean (×) |
|-------|------------:|
| claude-opus-4.6        | 18.24 |
| glm-5.1                | 16.61 |
| gemini-3.1-pro-preview | 11.95 |
| qwen3.5-27b            |  8.12 |
| deepseek-r1            |  5.42 |
| gpt-5.4                |  4.22 |
| grok-4.20              |  1.49 |

### [`spsc-queue-bench/`](spsc-queue-bench/)
Single-producer / single-consumer lock-free queue task benchmarked against the
Drogalis SPSC-Queue oracle on EC2 tuned (m6i.2xlarge, isolcpus, SMT off,
`-march=native` for both sides). n=1 each:

| Model | vs Drogalis (×) |
|-------|----------------:|
| claude-opus-4.6 | 5.842 |
| glm-5.1         | 5.302 |
| deepseek-r1     | 0.895 |
| gpt-5.4         | 0.806 |
| qwen3-8b        | 0.209 |

### [`parameterized-perf-bench/`](parameterized-perf-bench/)
A KernelBench-style parameterized C++ optimization benchmark with three task
families (`kv_store`, `sort`, `producer_consumer_queue`) and a metric-as-a-
dimension design (avg / p99 / worst-case / weighted). Workload pre-compiled to
`/opt/workload.o` so agents cannot inspect or modify it — anti-overfitting is
structural rather than adversarial. Two completed sweeps: 707-trial 5-min × k=7
and 324-trial 1-hr × k=3 across 8 models on 12 KV diverse tasks.

## Cross-cutting infrastructure

The trial also produced a Harbor `EC2Environment` with kernel-level CPU isolation
(`isolcpus` + SMT off + RHEL 9 BLS handling) for jitter-free benchmarking. That
work lives in a separate fork of upstream Harbor:
[`StuffByLiang/harbor` branch `feat/ec2-environment`](https://github.com/StuffByLiang/harbor/tree/feat/ec2-environment).

Median `max_gap` across a 3B-sample `rdtscp` jitter benchmark (3 trials each):

| Environment | max_gap | mean_gap |
|---|---:|---:|
| EC2 tuned (isolcpus + SMT off) | 267k (~90 µs)   | 46 (~15 ns) |
| Daytona                        | 536k (~180 µs)  | 54 (~18 ns) |
| EC2 plain (no tuning)          | 904k (~300 µs)  | 47 (~16 ns) |
| Modal                          | 10.9M (~3.6 ms) | 51 (~17 ns) |

EC2 tuned is ~40× tighter on worst-case jitter than Modal at comparable mean cost,
which is what made the SPSC results trustworthy at all.

## Methodology

- **Tamper-resistant evaluation.** `tests/test.sh` restores `pristine/` copies of
  bench / validate before each build; Harbor uploads `/tests/` only after the
  agent session ends, so the pristine tree is unreachable.
- **Outlier handling.** None — rewards are reported raw. Known consequence: one
  `dep-chains-2` trial reached 5.9×10⁷× because the work loop folded to ~0 ns
  under `-O3`. Rather than clip post-hoc, the fix is to harden that task with
  `DoNotOptimize` / data-dependency chains (tracked in *Known Open Items*).
  Resource metrics (duration, steps, tokens, cost) are similarly uncapped;
  the $694 GPT-5.4 runaway trial is visible in the dashboard as-is.
- **Statistical fairness.** `qwen3-8b` dropped from perf-bench leaderboard (only 19
  valid trials due to Modal rate-limit casualties); other models capped to 63
  valid trials each.
- **Anti-overfitting** (parameterized-perf-bench): workload pre-compiled to
  `/opt/workload.o`; agents link against it but cannot read or modify the source.

## Behavioral findings

- **GPT-5.4 satisfices.** Averages 6–12 steps per trial vs claude-opus-4.6's ~45;
  consistently stops at first working optimization rather than questioning
  structural assumptions. On `virtual-call-mispredict` GPT stopped at a 4× sort
  fix; opus realized validation only checks the final sum and replaced the entire
  virtual dispatch with arithmetic for 2.65×10⁵×.
- **Modal rate limiter dominates infra failures.** Of 11 grok-4.20 errors, 10 were
  Modal `ResourceExhaustedError` (5/sec sandbox creation cap); only 1 was
  model-side. Of 68 qwen3-8b errors, 60 were the same.
- **Runaway loops are real cost risk.** A single GPT-5.4 `mem-alignment-1` trial
  consumed 1,483 agent steps and $694 with reward 0. Step or $ budgets are an
  obvious next mitigation.

## Notable bugs found and fixed

- Harbor EC2 cross-account keypair drift (now namespaced by AWS account id, with
  auto-recovery on mismatch).
- Harbor EC2 `CreateKeyPair` race for `n_concurrent>1` (now wrapped in
  `filelock.FileLock`).
- `m6i.metal` `CpuOptions` rejection (now skipped for `*.metal` instance types).
- SPSC silent thread-pin failures (`pthread_setaffinity_np` + `sched_getcpu()`
  verification now FATAL; previously masked Modal vCPU reshuffling, producing
  22M–63M ops/s swings on identical binaries).
- Handicapped SPSC oracle (was `-march=x86-64` stripped while agents had no such
  constraint; both sides now `-march=native` unstripped — GLM dropped from a
  misleading 7.86× to a fair 5.30× as a result).
- Modal CPU vendor was wrong in saved notes — fresh `lscpu` capture confirms
  Modal is Intel Ice Lake-SP (family 6, model 106), not AMD EPYC. Daytona is
  AMD EPYC 9354P.

## Prerequisites

- Python 3.10+ (dashboards, generators)
- Docker (task images; oracle binaries built via multi-stage builds)
- A working [Harbor](https://github.com/anthropics/harbor) checkout for running sweeps;
  the EC2 environment used here lives on a fork branch (see *Cross-cutting infrastructure*)
- `AWS_PROFILE` configured for `us-west-2` if reproducing SPSC results on EC2
- `OPENROUTER_API_KEY` in `.env` if regenerating per-solution LLM summaries

Each sub-project's README has its own reproduction commands and per-component caveats.
