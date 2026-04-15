#pragma once
#include <cstdint>
#include <string>
#include <optional>
#include <vector>
#include <utility>
#include <map>

struct KeyValueStore {
    // === Internal state — you may replace with any data structure ===
    std::map<uint64_t, std::string> store_;

    // === Interface — do NOT change these signatures ===
    void insert(uint64_t key, const std::string& value);
    std::optional<std::string> lookup(uint64_t key) const;
    bool remove(uint64_t key);
    void range_scan(uint64_t lo, uint64_t hi,
                    std::vector<std::pair<uint64_t, std::string>>& out) const;
};
