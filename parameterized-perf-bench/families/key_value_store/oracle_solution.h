#pragma once
#include <cstdint>
#include <string>
#include <optional>
#include <vector>
#include <utility>
#include <unordered_map>

struct KeyValueStore {
    std::unordered_map<uint64_t, std::string> store_;

    void insert(uint64_t key, const std::string& value);
    std::optional<std::string> lookup(uint64_t key) const;
    bool remove(uint64_t key);
    void range_scan(uint64_t lo, uint64_t hi,
                    std::vector<std::pair<uint64_t, std::string>>& out) const;
};
