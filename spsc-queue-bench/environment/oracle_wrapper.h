// Oracle wrapper — includes exact drogalis/SPSC-Queue and maps to push/pop interface.
// Only used during Docker build stage. Never present in the final image.
#pragma once
#include "dro/spsc-queue.hpp"

template <typename T>
class SPSCQueue {
public:
    explicit SPSCQueue(size_t capacity) : impl_(capacity) {}
    ~SPSCQueue() = default;
    SPSCQueue(const SPSCQueue&) = delete;
    SPSCQueue& operator=(const SPSCQueue&) = delete;

    void push(const T& item) { impl_.push(item); }

    T pop() {
        T val;
        impl_.pop(val);
        return val;
    }

private:
    dro::SPSCQueue<T> impl_;
};
