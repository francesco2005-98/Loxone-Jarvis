#pragma once
#include <cstdlib>
#include <mutex>
namespace esphome {
using Mutex = std::mutex;
using LockGuard = std::lock_guard<std::mutex>;
template<class T> struct RAMAllocator {
  enum Flags { ALLOC_EXTERNAL = 1 };
  explicit RAMAllocator(int) {}
  T *allocate(size_t n) { return static_cast<T *>(malloc(n * sizeof(T))); }
};
}  // namespace esphome
