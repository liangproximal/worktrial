#include "solution.h"
#include <random>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <cassert>
#include <algorithm>
#include <iostream>
#include <string>
#include <vector>

constexpr size_t N = {{N}};
constexpr uint64_t SEED = {{SEED}};
// Distribution: {{DISTRIBUTION}}

template <typename T>
static void do_not_optimize(const T& val) {
    asm volatile("" : : "r,m"(val) : "memory");
}

{{GENERATE_DATA_CODE}}

static std::vector<Element> generate_data() {
    std::mt19937_64 rng(SEED);
    return generate_data_impl(rng);
}

int main(int argc, char** argv) {
    bool validate_mode = (argc > 1 && std::string(argv[1]) == "--validate");

    auto data = generate_data();

    if (validate_mode) {
        auto expected = data;
        std::sort(expected.begin(), expected.end());

        auto agent_data = data;
        do_sort(agent_data);

        if (agent_data.size() != expected.size()) {
            fprintf(stderr, "Size mismatch: expected %zu, got %zu\n",
                    expected.size(), agent_data.size());
            return 1;
        }
        for (size_t i = 0; i < expected.size(); i++) {
            if (!(agent_data[i] == expected[i])) {
                fprintf(stderr, "Mismatch at index %zu\n", i);
                return 1;
            }
        }
        printf("Validation passed\n");
        return 0;
    }

    // Benchmark — only time the agent.
    // Reference timing comes from /opt/workload_ref (separate binary).
    constexpr int RUNS = 3;
    double best_agent = 1e18;

    for (int r = 0; r < RUNS; r++) {
        auto d = data;
        auto start = std::chrono::high_resolution_clock::now();
        do_sort(d);
        auto end = std::chrono::high_resolution_clock::now();
        do_not_optimize(d.back());
        double ns = std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count();
        if (ns < best_agent) best_agent = ns;
    }

    printf("{\"agent_ns\": %.2f}\n", best_agent);
    return 0;
}
