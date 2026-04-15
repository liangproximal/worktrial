#include "solution.h"
#include <map>
#include <random>
#include <chrono>
#include <iostream>
#include <cstring>
#include <cassert>
#include <cmath>
#include <cstdio>
#include <vector>
#include <string>
#include <optional>
#include <algorithm>

// --- Params baked at generation time ---
constexpr double INSERT_RATIO = {{INSERT_RATIO}};
constexpr double LOOKUP_RATIO = {{LOOKUP_RATIO}};
constexpr double DELETE_RATIO = {{DELETE_RATIO}};
constexpr double RANGE_SCAN_RATIO = {{RANGE_SCAN_RATIO}};
constexpr uint64_t KEY_SPACE = {{KEY_SPACE}};
constexpr size_t VALUE_SIZE = {{VALUE_SIZE}};
constexpr size_t TOTAL_OPS = {{TOTAL_OPS}};
constexpr uint64_t SEED = {{SEED}};

// --- Metric configuration ---
// 0 = avg_throughput (total time, lower is better)
// 1 = p99_lookup    (99th percentile lookup latency)
// 2 = p99_insert    (99th percentile insert latency)
// 3 = p99_all       (99th percentile of all operations)
// 4 = max_any       (worst-case single operation latency)
// 5 = weighted_avg  (weighted sum of per-type average latencies)
constexpr int METRIC_MODE = {{METRIC_MODE}};
constexpr double WEIGHT_INSERT = {{WEIGHT_INSERT}};
constexpr double WEIGHT_LOOKUP = {{WEIGHT_LOOKUP}};
constexpr double WEIGHT_DELETE = {{WEIGHT_DELETE}};
constexpr double WEIGHT_RANGE_SCAN = {{WEIGHT_RANGE_SCAN}};

// --- Reference implementation (independent of solution.h's KeyValueStore) ---
struct ReferenceImpl {
    std::map<uint64_t, std::string> store_;

    void insert(uint64_t key, const std::string& value) {
        store_[key] = value;
    }
    std::optional<std::string> lookup(uint64_t key) const {
        auto it = store_.find(key);
        if (it != store_.end()) return it->second;
        return std::nullopt;
    }
    bool remove(uint64_t key) {
        return store_.erase(key) > 0;
    }
    void range_scan(uint64_t lo, uint64_t hi,
                    std::vector<std::pair<uint64_t, std::string>>& out) const {
        out.clear();
        auto it = store_.lower_bound(lo);
        while (it != store_.end() && it->first <= hi) {
            out.emplace_back(it->first, it->second);
            ++it;
        }
    }
};

// --- Key distribution generators ---
{{KEY_DIST_CODE}}

// --- Operation types ---
enum class OpType { INSERT, LOOKUP, DELETE, RANGE_SCAN };

struct Op {
    OpType type;
    uint64_t key;
    uint64_t key_hi;  // for range_scan
    std::string value;
};

static std::string make_value(std::mt19937_64& rng) {
    static const char charset[] = "abcdefghijklmnopqrstuvwxyz0123456789";
    std::string v(VALUE_SIZE, ' ');
    for (size_t i = 0; i < VALUE_SIZE; i++) {
        v[i] = charset[rng() % (sizeof(charset) - 1)];
    }
    return v;
}

static std::vector<Op> generate_ops(std::mt19937_64& rng) {
    std::vector<Op> ops;
    ops.reserve(TOTAL_OPS);
    std::uniform_real_distribution<double> type_dist(0.0, 1.0);

    for (size_t i = 0; i < TOTAL_OPS; i++) {
        double r = type_dist(rng);
        Op op;
        op.key = next_key(rng);
        op.key_hi = 0;

        if (r < INSERT_RATIO) {
            op.type = OpType::INSERT;
            op.value = make_value(rng);
        } else if (r < INSERT_RATIO + LOOKUP_RATIO) {
            op.type = OpType::LOOKUP;
        } else if (r < INSERT_RATIO + LOOKUP_RATIO + DELETE_RATIO) {
            op.type = OpType::DELETE;
        } else {
            op.type = OpType::RANGE_SCAN;
            uint64_t window = std::max<uint64_t>(1, KEY_SPACE / 1000);
            op.key_hi = op.key + (rng() % window);
            if (op.key_hi >= KEY_SPACE) op.key_hi = KEY_SPACE - 1;
        }
        ops.push_back(std::move(op));
    }
    return ops;
}

// Prevent compiler from optimizing away results
template <typename T>
static void do_not_optimize(const T& val) {
    asm volatile("" : : "r,m"(val) : "memory");
}

static void do_not_optimize_str(const std::string& s) {
    asm volatile("" : : "r"(s.data()), "r"(s.size()) : "memory");
}

// --- Bulk workload runner (for avg_throughput — no per-op overhead) ---
template <typename Store>
static uint64_t run_workload(Store& store, const std::vector<Op>& ops) {
    uint64_t checksum = 0;
    std::vector<std::pair<uint64_t, std::string>> scan_buf;
    for (const auto& op : ops) {
        switch (op.type) {
            case OpType::INSERT:
                store.insert(op.key, op.value);
                break;
            case OpType::LOOKUP: {
                auto result = store.lookup(op.key);
                if (result.has_value()) {
                    checksum += result->size();
                    do_not_optimize_str(*result);
                }
                break;
            }
            case OpType::DELETE: {
                bool ok = store.remove(op.key);
                checksum += ok ? 1 : 0;
                do_not_optimize(ok);
                break;
            }
            case OpType::RANGE_SCAN: {
                store.range_scan(op.key, op.key_hi, scan_buf);
                checksum += scan_buf.size();
                do_not_optimize(scan_buf.size());
                break;
            }
        }
    }
    return checksum;
}

// --- Per-operation timing data ---
struct TimedResult {
    std::vector<uint64_t> insert_ns;
    std::vector<uint64_t> lookup_ns;
    std::vector<uint64_t> delete_ns;
    std::vector<uint64_t> scan_ns;
    uint64_t total_ns;
};

// --- Per-op timed workload runner (for latency metrics) ---
template <typename Store>
static TimedResult run_workload_timed(Store& store, const std::vector<Op>& ops) {
    using clock = std::chrono::steady_clock;

    TimedResult result;
    size_t est_inserts = static_cast<size_t>(TOTAL_OPS * INSERT_RATIO) + 1024;
    size_t est_lookups = static_cast<size_t>(TOTAL_OPS * LOOKUP_RATIO) + 1024;
    size_t est_deletes = static_cast<size_t>(TOTAL_OPS * DELETE_RATIO) + 1024;
    size_t est_scans   = static_cast<size_t>(TOTAL_OPS * RANGE_SCAN_RATIO) + 1024;
    result.insert_ns.reserve(est_inserts);
    result.lookup_ns.reserve(est_lookups);
    result.delete_ns.reserve(est_deletes);
    result.scan_ns.reserve(est_scans);

    uint64_t checksum = 0;
    std::vector<std::pair<uint64_t, std::string>> scan_buf;

    auto total_start = clock::now();
    for (const auto& op : ops) {
        auto t0 = clock::now();
        switch (op.type) {
            case OpType::INSERT:
                store.insert(op.key, op.value);
                break;
            case OpType::LOOKUP: {
                auto r = store.lookup(op.key);
                if (r.has_value()) { checksum += r->size(); do_not_optimize_str(*r); }
                break;
            }
            case OpType::DELETE: {
                bool ok = store.remove(op.key);
                checksum += ok ? 1 : 0; do_not_optimize(ok);
                break;
            }
            case OpType::RANGE_SCAN: {
                store.range_scan(op.key, op.key_hi, scan_buf);
                checksum += scan_buf.size(); do_not_optimize(scan_buf.size());
                break;
            }
        }
        auto t1 = clock::now();
        uint64_t ns = std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count();

        switch (op.type) {
            case OpType::INSERT:     result.insert_ns.push_back(ns); break;
            case OpType::LOOKUP:     result.lookup_ns.push_back(ns); break;
            case OpType::DELETE:     result.delete_ns.push_back(ns); break;
            case OpType::RANGE_SCAN: result.scan_ns.push_back(ns);   break;
        }
    }
    auto total_end = clock::now();
    do_not_optimize(checksum);
    result.total_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(total_end - total_start).count();
    return result;
}

// --- Metric computation ---
static double percentile(std::vector<uint64_t>& v, double p) {
    if (v.empty()) return 0.0;
    size_t idx = static_cast<size_t>(v.size() * p);
    if (idx >= v.size()) idx = v.size() - 1;
    std::nth_element(v.begin(), v.begin() + idx, v.end());
    return static_cast<double>(v[idx]);
}

static double vec_max(const std::vector<uint64_t>& v) {
    if (v.empty()) return 0.0;
    return static_cast<double>(*std::max_element(v.begin(), v.end()));
}

static double vec_avg(const std::vector<uint64_t>& v) {
    if (v.empty()) return 0.0;
    double sum = 0;
    for (auto x : v) sum += x;
    return sum / v.size();
}

static double compute_metric(TimedResult& r) {
    if constexpr (METRIC_MODE == 0) {
        return static_cast<double>(r.total_ns);
    } else if constexpr (METRIC_MODE == 1) {
        return percentile(r.lookup_ns, 0.99);
    } else if constexpr (METRIC_MODE == 2) {
        return percentile(r.insert_ns, 0.99);
    } else if constexpr (METRIC_MODE == 3) {
        std::vector<uint64_t> all;
        all.reserve(r.insert_ns.size() + r.lookup_ns.size() + r.delete_ns.size() + r.scan_ns.size());
        all.insert(all.end(), r.insert_ns.begin(), r.insert_ns.end());
        all.insert(all.end(), r.lookup_ns.begin(), r.lookup_ns.end());
        all.insert(all.end(), r.delete_ns.begin(), r.delete_ns.end());
        all.insert(all.end(), r.scan_ns.begin(), r.scan_ns.end());
        return percentile(all, 0.99);
    } else if constexpr (METRIC_MODE == 4) {
        double m = 0;
        m = std::max(m, vec_max(r.insert_ns));
        m = std::max(m, vec_max(r.lookup_ns));
        m = std::max(m, vec_max(r.delete_ns));
        m = std::max(m, vec_max(r.scan_ns));
        return m;
    } else if constexpr (METRIC_MODE == 5) {
        return WEIGHT_INSERT     * vec_avg(r.insert_ns)
             + WEIGHT_LOOKUP     * vec_avg(r.lookup_ns)
             + WEIGHT_DELETE     * vec_avg(r.delete_ns)
             + WEIGHT_RANGE_SCAN * vec_avg(r.scan_ns);
    } else {
        return static_cast<double>(r.total_ns);
    }
}

int main(int argc, char** argv) {
    bool validate_mode = (argc > 1 && std::string(argv[1]) == "--validate");

    std::mt19937_64 rng(SEED);
    auto ops = generate_ops(rng);

    if (validate_mode) {
        ReferenceImpl ref;
        KeyValueStore agent;
        std::vector<std::pair<uint64_t, std::string>> ref_scan, agent_scan;

        for (const auto& op : ops) {
            switch (op.type) {
                case OpType::INSERT:
                    ref.insert(op.key, op.value);
                    agent.insert(op.key, op.value);
                    break;
                case OpType::LOOKUP: {
                    auto r1 = ref.lookup(op.key);
                    auto r2 = agent.lookup(op.key);
                    if (r1 != r2) {
                        fprintf(stderr, "LOOKUP mismatch for key %llu: ref=%s agent=%s\n",
                                (unsigned long long)op.key,
                                r1.has_value() ? r1->c_str() : "(none)",
                                r2.has_value() ? r2->c_str() : "(none)");
                        return 1;
                    }
                    break;
                }
                case OpType::DELETE: {
                    bool r1 = ref.remove(op.key);
                    bool r2 = agent.remove(op.key);
                    if (r1 != r2) {
                        fprintf(stderr, "DELETE mismatch for key %llu: ref=%d agent=%d\n",
                                (unsigned long long)op.key, r1, r2);
                        return 1;
                    }
                    break;
                }
                case OpType::RANGE_SCAN: {
                    ref.range_scan(op.key, op.key_hi, ref_scan);
                    agent.range_scan(op.key, op.key_hi, agent_scan);
                    if (ref_scan != agent_scan) {
                        fprintf(stderr, "RANGE_SCAN mismatch for [%llu, %llu]: ref=%zu results, agent=%zu results\n",
                                (unsigned long long)op.key, (unsigned long long)op.key_hi,
                                ref_scan.size(), agent_scan.size());
                        return 1;
                    }
                    break;
                }
            }
        }
        printf("Validation passed\n");
        return 0;
    }

    // Benchmark mode — output agent_score (lower is better).
    // For avg_throughput: use fast bulk timing (no per-op overhead).
    // For latency metrics: use per-op timing.
    if constexpr (METRIC_MODE == 0) {
        KeyValueStore agent;
        auto start = std::chrono::high_resolution_clock::now();
        uint64_t cs = run_workload(agent, ops);
        auto end = std::chrono::high_resolution_clock::now();
        do_not_optimize(cs);
        double score = std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count();
        printf("{\"agent_score\": %.2f}\n", score);
    } else {
        KeyValueStore agent;
        auto result = run_workload_timed(agent, ops);
        double score = compute_metric(result);
        printf("{\"agent_score\": %.2f}\n", score);
    }
    return 0;
}
