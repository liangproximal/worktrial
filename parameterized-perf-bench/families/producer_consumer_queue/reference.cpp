#include "solution.h"

bool MessageQueue::push(Message msg) {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (closed_.load()) return false;
        queue_.push(std::move(msg));
    }
    cv_.notify_one();
    return true;
}

bool MessageQueue::pop(Message& out) {
    std::unique_lock<std::mutex> lock(mutex_);
    cv_.wait(lock, [this]{ return !queue_.empty() || closed_.load(); });
    if (queue_.empty()) return false;
    out = std::move(queue_.front());
    queue_.pop();
    return true;
}

void MessageQueue::close() {
    closed_.store(true);
    cv_.notify_all();
}
