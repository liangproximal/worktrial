#include "solution.h"
#include <algorithm>

void KeyValueStore::insert(uint64_t key, const std::string& value) {
    store_[key] = value;
}

std::optional<std::string> KeyValueStore::lookup(uint64_t key) const {
    auto it = store_.find(key);
    if (it != store_.end()) return it->second;
    return std::nullopt;
}

bool KeyValueStore::remove(uint64_t key) {
    return store_.erase(key) > 0;
}

void KeyValueStore::range_scan(uint64_t lo, uint64_t hi,
                               std::vector<std::pair<uint64_t, std::string>>& out) const {
    out.clear();
    for (const auto& [k, v] : store_) {
        if (k >= lo && k <= hi) {
            out.emplace_back(k, v);
        }
    }
    std::sort(out.begin(), out.end());
}
