# SPSC Queue Optimization

**Goal:** implement a fast single-producer single-consumer queue in `spsc_queue.h`. Your queue will be benchmarked against an optimized oracle implementation. Reward = `agent_throughput / oracle_throughput`, uncapped. Higher is better — 1.0 means you matched the best known human implementation.

The queue must be bounded (fixed capacity, set at construction). `push` blocks (spins) until space is available. `pop` blocks (spins) until an item is available.

## Interface

Your implementation must match the interface in `spsc_queue.h`:
- `SPSCQueue(size_t capacity)` — construct with given capacity
- `void push(const T& item)` — enqueue, blocks until space available
- `T pop()` — dequeue, blocks until item available

One thread calls push, a different thread calls pop. No other threads access the queue.

## What you may edit
- **Edit:** `spsc_queue.h`
- **Do not edit:** `benchmark.cpp`, `reference_queue.h`

## Iterate
```
clang++ -O3 -std=c++20 -march=native -o ./benchmark benchmark.cpp -lpthread
./benchmark --validate && score
```
Run this loop after every edit. `--validate` must pass — any failure zeros the reward. `score` prints your speedup vs the oracle.

## Hints
- The starting code uses `std::mutex` — that's the bottleneck.
- Think about: lock-free algorithms, `std::atomic`, memory ordering, false sharing, cache line alignment.
- The benchmark pins producer and consumer to separate CPU cores.
- The blocking spin should be inside push/pop, not outside.
