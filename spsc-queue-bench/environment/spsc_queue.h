#pragma once
#include <cstddef>
#include <vector>
#include <mutex>

template <typename T>
class SPSCQueue {
public:
    explicit SPSCQueue(size_t capacity)
        : buf_(capacity), cap_(capacity), head_(0), tail_(0) {}
    ~SPSCQueue() = default;
    SPSCQueue(const SPSCQueue&) = delete;
    SPSCQueue& operator=(const SPSCQueue&) = delete;

    // Blocking push — spins until space is available.
    void push(const T& item) {
        while (true) {
            std::lock_guard<std::mutex> lock(mtx_);
            size_t next = (tail_ + 1) % cap_;
            if (next != head_) {
                buf_[tail_] = item;
                tail_ = next;
                return;
            }
        }
    }

    // Blocking pop — spins until an item is available.
    T pop() {
        while (true) {
            std::lock_guard<std::mutex> lock(mtx_);
            if (head_ != tail_) {
                T item = buf_[head_];
                head_ = (head_ + 1) % cap_;
                return item;
            }
        }
    }

private:
    std::vector<T> buf_;
    size_t cap_;
    size_t head_;
    size_t tail_;
    std::mutex mtx_;
};
