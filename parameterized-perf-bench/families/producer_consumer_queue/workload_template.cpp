#include "solution.h"
#include <thread>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <cassert>
#include <random>
#include <atomic>
#include <iostream>
#include <string>
#include <vector>
#include <algorithm>
#include <numeric>

constexpr size_t N_PRODUCERS = {{N_PRODUCERS}};
constexpr size_t N_CONSUMERS = {{N_CONSUMERS}};
constexpr size_t MESSAGE_SIZE = {{MESSAGE_SIZE}};
constexpr size_t BURST_SIZE = {{BURST_SIZE}};
constexpr size_t TOTAL_MESSAGES = {{TOTAL_MESSAGES}};
constexpr uint64_t SEED = {{SEED}};

template <typename T>
static void do_not_optimize(const T& val) {
    asm volatile("" : : "r,m"(val) : "memory");
}

static Message make_message(uint64_t id, std::mt19937_64& rng) {
    Message m;
    m.id = id;
    m.payload.resize(MESSAGE_SIZE);
    for (size_t i = 0; i < MESSAGE_SIZE; i++) {
        m.payload[i] = static_cast<char>(rng() & 0xFF);
    }
    return m;
}

// Reference implementation for validation (mutex + queue, inline)
struct RefQueue {
    std::queue<Message> queue_;
    std::mutex mutex_;
    std::condition_variable cv_;
    std::atomic<bool> closed_{false};

    bool push(Message msg) {
        { std::lock_guard<std::mutex> lock(mutex_);
          if (closed_.load()) return false;
          queue_.push(std::move(msg)); }
        cv_.notify_one();
        return true;
    }
    bool pop(Message& out) {
        std::unique_lock<std::mutex> lock(mutex_);
        cv_.wait(lock, [this]{ return !queue_.empty() || closed_.load(); });
        if (queue_.empty()) return false;
        out = std::move(queue_.front());
        queue_.pop();
        return true;
    }
    void close() {
        closed_.store(true);
        cv_.notify_all();
    }
};

template <typename Queue>
static double run_benchmark(Queue& q) {
    std::atomic<uint64_t> consumed_checksum{0};
    size_t msgs_per_producer = TOTAL_MESSAGES / N_PRODUCERS;

    auto start = std::chrono::high_resolution_clock::now();

    // Launch producers
    std::vector<std::thread> producers;
    for (size_t p = 0; p < N_PRODUCERS; p++) {
        producers.emplace_back([&q, p, msgs_per_producer]() {
            std::mt19937_64 rng(SEED + p + 1);
            size_t sent = 0;
            while (sent < msgs_per_producer) {
                size_t burst = std::min(BURST_SIZE, msgs_per_producer - sent);
                for (size_t i = 0; i < burst; i++) {
                    auto msg = make_message(p * msgs_per_producer + sent + i, rng);
                    q.push(std::move(msg));
                    sent++;
                }
            }
        });
    }

    // Launch consumers
    std::vector<std::thread> consumers;
    for (size_t c = 0; c < N_CONSUMERS; c++) {
        consumers.emplace_back([&q, &consumed_checksum]() {
            Message msg;
            while (q.pop(msg)) {
                uint64_t cs = msg.id;
                for (size_t i = 0; i < msg.payload.size(); i += 8) {
                    cs ^= *reinterpret_cast<const uint64_t*>(&msg.payload[i]);
                }
                consumed_checksum.fetch_add(cs, std::memory_order_relaxed);
                do_not_optimize(cs);
            }
        });
    }

    for (auto& t : producers) t.join();
    q.close();
    for (auto& t : consumers) t.join();

    auto end = std::chrono::high_resolution_clock::now();
    do_not_optimize(consumed_checksum.load());
    return std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count();
}

int main(int argc, char** argv) {
    bool validate_mode = (argc > 1 && std::string(argv[1]) == "--validate");

    if (validate_mode) {
        // For validation: run both queues, check all messages are consumed
        // We check that total messages consumed matches total sent
        MessageQueue agent_q;
        std::atomic<size_t> agent_count{0};

        size_t msgs_per_producer = TOTAL_MESSAGES / N_PRODUCERS;
        size_t actual_total = msgs_per_producer * N_PRODUCERS;

        std::vector<std::thread> producers;
        for (size_t p = 0; p < N_PRODUCERS; p++) {
            producers.emplace_back([&agent_q, p, msgs_per_producer]() {
                std::mt19937_64 rng(SEED + p + 1);
                for (size_t i = 0; i < msgs_per_producer; i++) {
                    auto msg = make_message(p * msgs_per_producer + i, rng);
                    agent_q.push(std::move(msg));
                }
            });
        }

        std::vector<std::thread> consumers;
        for (size_t c = 0; c < N_CONSUMERS; c++) {
            consumers.emplace_back([&agent_q, &agent_count]() {
                Message msg;
                while (agent_q.pop(msg)) {
                    agent_count.fetch_add(1, std::memory_order_relaxed);
                }
            });
        }

        for (auto& t : producers) t.join();
        agent_q.close();
        for (auto& t : consumers) t.join();

        if (agent_count.load() != actual_total) {
            fprintf(stderr, "Message count mismatch: expected %zu, got %zu\n",
                    actual_total, agent_count.load());
            return 1;
        }
        printf("Validation passed\n");
        return 0;
    }

    // Benchmark — only time the agent.
    // Reference timing comes from /opt/workload_ref (separate binary).
    constexpr int RUNS = 3;
    double best_agent = 1e18;

    for (int r = 0; r < RUNS; r++) {
        MessageQueue q;
        double ns = run_benchmark(q);
        if (ns < best_agent) best_agent = ns;
    }

    printf("{\"agent_ns\": %.2f}\n", best_agent);
    return 0;
}
