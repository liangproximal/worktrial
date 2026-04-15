#pragma once
#include <cstdint>
#include <cstddef>
#include <vector>
#include <queue>
#include <mutex>
#include <condition_variable>
#include <atomic>

struct Message {
    uint64_t id;
    std::vector<char> payload;
};

struct MessageQueue {
    // === Internal state — you may replace with any implementation ===
    std::queue<Message> queue_;
    std::mutex mutex_;
    std::condition_variable cv_;
    std::atomic<bool> closed_{false};

    // === Interface — do NOT change these signatures ===
    bool push(Message msg);
    bool pop(Message& out);
    void close();
};
