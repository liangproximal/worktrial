/**
 * Oracle: exact drogalis/SPSC-Queue (MIT License)
 * https://github.com/drogalis/SPSC-Queue
 *
 * Copyright (c) 2024 Andrew Drogalis
 *
 * Thin wrapper mapping push/pop to dro::SPSCQueueImpl::emplace/pop.
 */

#pragma once

#ifndef DRO_SPSC_QUEUE
#define DRO_SPSC_QUEUE

#include <array>
#include <atomic>
#include <concepts>
#include <cstddef>
#include <limits>
#include <new>
#include <stdexcept>
#include <type_traits>
#include <utility>
#include <vector>

namespace dro {

namespace details {

#ifdef __cpp_lib_hardware_interference_size
static constexpr std::size_t cacheLineSize =
    std::hardware_destructive_interference_size;
#else
static constexpr std::size_t cacheLineSize = 64;
#endif

static constexpr std::size_t MAX_BYTES_ON_STACK = 2'097'152;

template <typename T>
concept SPSC_Type =
    std::is_default_constructible_v<T> && std::is_nothrow_destructible_v<T> &&
    (std::is_move_assignable_v<T> || std::is_copy_assignable_v<T>);

template <typename T, typename... Args>
concept SPSC_NoThrow_Type =
    std::is_nothrow_constructible_v<T, Args &&...> &&
    ((std::is_nothrow_copy_assignable_v<T> && std::is_copy_assignable_v<T>) ||
     (std::is_nothrow_move_assignable_v<T> && std::is_move_assignable_v<T>));

template <typename T, std::size_t N>
concept MAX_STACK_SIZE = (N <= (MAX_BYTES_ON_STACK / sizeof(T)));

template <SPSC_Type T, typename Allocator = std::allocator<T>>
struct HeapBuffer {
  const std::size_t capacity_;
  std::vector<T, Allocator> buffer_;

  static constexpr std::size_t padding = ((cacheLineSize - 1) / sizeof(T)) + 1;
  static constexpr std::size_t MAX_SIZE_T =
      std::numeric_limits<std::size_t>::max();

  explicit HeapBuffer(const std::size_t capacity,
                      const Allocator &allocator = Allocator())
      : capacity_(capacity + 1), buffer_(allocator) {
    if (capacity < 1) {
      throw std::logic_error("Capacity must be a positive number");
    }
    if (capacity_ > MAX_SIZE_T - (2 * padding)) {
      throw std::overflow_error("Capacity with padding exceeds std::size_t");
    }
    buffer_.resize(capacity_ + (2 * padding));
  }

  ~HeapBuffer() = default;
  HeapBuffer(const HeapBuffer &) = delete;
  HeapBuffer &operator=(const HeapBuffer &) = delete;
  HeapBuffer(HeapBuffer &&) = delete;
  HeapBuffer &operator=(HeapBuffer &&) = delete;
};

} // namespace details

template <details::SPSC_Type T, std::size_t N = 0,
          typename Allocator = std::allocator<T>>
  requires details::MAX_STACK_SIZE<T, N>
class SPSCQueueImpl
    : public details::HeapBuffer<T, Allocator> {
private:
  using base_type = details::HeapBuffer<T, Allocator>;
  static constexpr bool nothrow_v = details::SPSC_NoThrow_Type<T>;

  struct alignas(details::cacheLineSize) WriterCacheLine {
    std::atomic<std::size_t> writeIndex_{0};
    std::size_t readIndexCache_{0};
    const size_t paddingCache_ = base_type::padding;
  } writer_;

  struct alignas(details::cacheLineSize) ReaderCacheLine {
    std::atomic<std::size_t> readIndex_{0};
    std::size_t writeIndexCache_{0};
    std::size_t capacityCache_{};
  } reader_;

public:
  explicit SPSCQueueImpl(const std::size_t capacity = 0,
                     const Allocator &allocator = Allocator())
      : base_type(capacity, allocator) {
    reader_.capacityCache_ = base_type::capacity_;
  }

  ~SPSCQueueImpl() = default;
  SPSCQueueImpl(const SPSCQueueImpl &) = delete;
  SPSCQueueImpl &operator=(const SPSCQueueImpl &) = delete;

  template <typename... Args>
    requires std::constructible_from<T, Args &&...>
  void
  emplace(Args &&...args) noexcept(details::SPSC_NoThrow_Type<T, Args &&...>) {
    const auto writeIndex = writer_.writeIndex_.load(std::memory_order_relaxed);
    const auto nextWriteIndex =
        (writeIndex == base_type::capacity_ - 1) ? 0 : writeIndex + 1;
    while (nextWriteIndex == writer_.readIndexCache_) {
      writer_.readIndexCache_ =
          reader_.readIndex_.load(std::memory_order_acquire);
    }
    write_value(writeIndex, std::forward<Args>(args)...);
    writer_.writeIndex_.store(nextWriteIndex, std::memory_order_release);
  }

  void push(const T &val) noexcept(nothrow_v) { emplace(val); }

  void pop(T &val) noexcept(nothrow_v) {
    const auto readIndex = reader_.readIndex_.load(std::memory_order_relaxed);
    while (readIndex == reader_.writeIndexCache_) {
      reader_.writeIndexCache_ =
          writer_.writeIndex_.load(std::memory_order_acquire);
    }
    read_value(readIndex, val);
    const auto nextReadIndex =
        (readIndex == reader_.capacityCache_ - 1) ? 0 : readIndex + 1;
    reader_.readIndex_.store(nextReadIndex, std::memory_order_release);
  }

private:
  void read_value(std::size_t readIndex, T &val) noexcept(nothrow_v) {
    if constexpr (std::is_move_assignable_v<T>) {
      val = std::move(base_type::buffer_[readIndex + base_type::padding]);
    } else {
      val = base_type::buffer_[readIndex + base_type::padding];
    }
  }

  template <typename U>
    requires(std::same_as<T, U>)
  void write_value(std::size_t writeIndex, U &&val) noexcept(nothrow_v) {
    base_type::buffer_[writeIndex + writer_.paddingCache_] =
        std::forward<U>(val);
  }

  template <typename... Args>
    requires(std::constructible_from<T, Args && ...>)
  void write_value(std::size_t writeIndex, Args &&...args) noexcept(
      details::SPSC_NoThrow_Type<T, Args &&...>) {
    if constexpr (std::is_move_assignable_v<T>) {
      base_type::buffer_[writeIndex + writer_.paddingCache_] =
          T(std::forward<Args>(args)...);
    } else {
      T copyOnly{std::forward<Args>(args)...};
      base_type::buffer_[writeIndex + writer_.paddingCache_] = copyOnly;
    }
  }
};

} // namespace dro
#endif

// Thin wrapper — push/pop map directly to drogalis's emplace/pop.
// No optional, no extra allocation, exact same hot path as author's benchmark.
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
    dro::SPSCQueueImpl<T> impl_;
};
