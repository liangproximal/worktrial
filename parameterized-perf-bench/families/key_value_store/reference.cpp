#include "solution.h"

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
    auto it = store_.lower_bound(lo);
    while (it != store_.end() && it->first <= hi) {
        out.emplace_back(it->first, it->second);
        ++it;
    }
}
