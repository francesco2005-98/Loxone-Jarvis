#pragma once
#include <cstdint>
namespace esphome {
extern uint32_t now_ms;
inline uint32_t millis() { return now_ms; }
}  // namespace esphome
