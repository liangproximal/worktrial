# spsc-queue-bench

A Harbor evaluation task that asks an LLM coding agent to write a single-producer /
single-consumer (SPSC) lock-free queue in C++ and benchmarks it against the
[Drogalis SPSC-Queue](https://github.com/drogalis/SPSC-Queue) oracle.

**Reward** = throughput speedup vs Drogalis (median of 11 paired rounds), uncapped.
Correctness is a hard gate: validation must exit zero or reward is 0.

## Layout

- `environment/` — Dockerfile, `bench.cpp`, `reference_queue.h`, `score.sh`. Oracle
  binary is built with `-O3 -std=c++20 -march=native` (unstripped) and shipped as
  `/opt/benchmark_ref` (`chmod 111`) via a multi-stage build so the source never
  lands in the final image.
- `tests/` — `test.sh`, `test_outputs.py`, plus `pristine/` copies of `bench.cpp`
  and `reference_queue.h` that are restored before every build (tamper-proof: the
  Harbor verifier uploads `/tests/` *after* the agent session ends).
- `solution/optimized/` — known-good agent solutions captured during evaluation.
- `instruction.md` — agent-facing prompt.
- `generate_results.py` — dashboard generator (`results.html`).

## Running a trial

```bash
AWS_PROFILE=proximal harbor/.venv/bin/harbor run \
  -p spsc-queue --agent terminus-2 --env ec2 \
  --ek region=us-west-2 --ek instance_type=m6i.2xlarge \
  --ek threads_per_core=1 --ek core_count=4 \
  --ek isolcpus=true --ek benchmark_mode=true
```

Use the local repo's `harbor/.venv/bin/harbor` rather than `~/.local/bin/harbor` —
the latter typically lacks the `modal` extra.

## Why EC2 tuned

SPSC throughput is dominated by inter-core cache-line round-trip time, which on
shared-host providers (Modal, Daytona) is destroyed by hypervisor vCPU reshuffling.
On Modal the same binary measured 22M–63M ops/s across 11 rounds; on EC2
`m6i.2xlarge` with `isolcpus`/SMT-off the oracle holds 45–58M ops/s.

The benchmark requires `pthread_setaffinity_np` to succeed and `sched_getcpu()` to
return the requested core; either failure aborts FATAL. Producer/consumer pin to
cores 2/3 (compatible with `isolcpus=1-3`).

## Trustworthy results (n=1 each, EC2 native)

| Model           | Speedup vs Drogalis |
|-----------------|--------------------:|
| claude-opus-4.6 | 5.842× |
| glm-5.1         | 5.302× |
| deepseek-r1     | 0.895× |
| gpt-5.4         | 0.806× |
| qwen3-8b        | 0.209× |

Drogalis is *not* an unbeatable baseline. Once both sides compile with
`-march=native`, top agents (opus-4.6, glm-5.1) clear it by ~5× using huge-page
mmap + cache-line-grouped state, masked-index storage, and `__builtin_ia32_pause`
spin hints — techniques the upstream Drogalis library doesn't apply.

## Dashboard

```bash
python3 generate_results.py
open results.html
```

The dashboard filters trials older than `NATIVE_CUTOFF` (defined in
`generate_results.py`, currently `2026-04-12__19-47` — the EC2 `-march=native` oracle
cutover) so pre-fix Modal noise and handicapped-oracle runs don't pollute the leaderboard.

## Known caveats

- Bare-metal (`*.metal`) untested due to AWS quota; expected to push the jitter floor
  below the current ~90 µs.
- Three trials in the latest sweep errored model-side (grok ChannelOpenError, qwen27b
  / gemini ClientError) and need reruns.
- `n=1` per model is not enough to call winners between opus and glm; replication
  pending.
