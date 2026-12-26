// The part of ESPHome's microphone interface that pre_roll.h uses, for the test on the computer.
#pragma once
#include <cstdint>
#include <functional>
#include <vector>
namespace esphome::microphone {
enum State : uint8_t { STATE_STOPPED = 0, STATE_STARTING, STATE_RUNNING, STATE_STOPPING };
struct AudioStreamInfo {
  size_t ms_to_bytes(uint32_t ms) const { return ms * 32; }
};
struct Callbacks {
  std::vector<std::function<void(const std::vector<uint8_t> &)>> all;
  void call(const std::vector<uint8_t> &data) {
    for (auto &one : all)
      one(data);
  }
};
class Microphone {
 public:
  virtual void start() = 0;
  virtual void stop() = 0;
  template<typename F> void add_data_callback(F &&f) { this->data_callbacks_.all.push_back(f); }
  bool is_running() const { return this->state_ == STATE_RUNNING; }
  bool is_stopped() const { return this->state_ == STATE_STOPPED; }
  AudioStreamInfo get_audio_stream_info() { return this->audio_stream_info_; }

 protected:
  State state_{STATE_STOPPED};
  AudioStreamInfo audio_stream_info_;
  Callbacks data_callbacks_;
};
}  // namespace esphome::microphone
