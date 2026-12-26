#pragma once

#include "esphome/components/microphone/microphone.h"
#include "esphome/core/component.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"

#include <algorithm>
#include <cstring>
#include <vector>

namespace esphome::pre_roll {

// The wake word model answers a moment after the word is over, and by then a fluent speaker is in the middle of the
// next one: "Jarvis Stehlampe an" arrived as "lampe an". This microphone passes the real one on and keeps its last
// moment. After remember() the next start() hands that moment over first and the live sound without a gap behind it.
// Nothing is kept while the sentence is streamed, and nothing leaves the board without a wake word.
class PreRollMicrophone final : public microphone::Microphone, public Component {
 public:
  void set_microphone(microphone::Microphone *mic) { this->mic_ = mic; }
  void set_history_ms(uint32_t ms) { this->history_ms_ = ms; }

  // After the real microphone, which knows its format only then.
  float get_setup_priority() const override { return setup_priority::PROCESSOR; }

  void setup() override {
    this->audio_stream_info_ = this->mic_->get_audio_stream_info();
    this->size_ = this->audio_stream_info_.ms_to_bytes(this->history_ms_ + HANDOVER_MS);
    this->kept_ = RAMAllocator<uint8_t>(RAMAllocator<uint8_t>::ALLOC_EXTERNAL).allocate(this->size_);
    if (this->kept_ == nullptr)
      this->size_ = 0;  // Without the memory it is the plain microphone.
    this->mic_->add_data_callback([this](const std::vector<uint8_t> &data) { this->heard_(data); });
  }

  /// The wake word was just heard. Holds the real microphone open until start(), the wake word lets go of it meanwhile.
  void remember() {
    if (this->active_)
      return;
    {
      LockGuard guard(this->lock_);
      this->wanted_ = std::min<size_t>(this->filled_, this->audio_stream_info_.ms_to_bytes(this->history_ms_));
    }
    this->remembered_at_ = millis();
    if (!this->held_) {
      this->held_ = true;
      this->mic_->start();
    }
  }

  void start() override {
    if (this->active_)
      return;
    if (this->held_) {
      this->held_ = false;  // The hold becomes the one of this stream.
    } else {
      this->mic_->start();
    }
    this->state_ = this->mic_->is_running() ? microphone::STATE_RUNNING : microphone::STATE_STARTING;
    LockGuard guard(this->lock_);
    if (this->wanted_ > 0) {
      std::vector<uint8_t> piece;
      size_t from = (this->next_ + this->size_ - this->wanted_) % this->size_;
      while (this->wanted_ > 0) {
        const size_t length = std::min({this->wanted_, this->size_ - from, PIECE_BYTES});
        piece.assign(this->kept_ + from, this->kept_ + from + length);
        this->data_callbacks_.call(piece);
        from = (from + length) % this->size_;
        this->wanted_ -= length;
      }
    }
    this->forget_();
    this->active_ = true;
  }

  void stop() override {
    if (!this->active_)
      return;
    {
      LockGuard guard(this->lock_);
      this->active_ = false;
      this->forget_();
    }
    this->mic_->stop();
    this->state_ = microphone::STATE_STOPPED;
  }

  void loop() override {
    if (this->active_) {
      this->state_ = this->mic_->is_running() ? microphone::STATE_RUNNING : microphone::STATE_STARTING;
    } else if (this->held_ && millis() - this->remembered_at_ > HOLD_MS) {
      // Nobody came for it, the server went away in this moment.
      this->held_ = false;
      {
        LockGuard guard(this->lock_);
        this->wanted_ = 0;
      }
      this->mic_->stop();
    }
  }

 protected:
  static constexpr size_t PIECE_BYTES = 1024;
  static constexpr uint32_t HANDOVER_MS = 300;  // from the wake word to start(), usually below 50
  static constexpr uint32_t HOLD_MS = 2000;
  static constexpr uint32_t GAP_MS = 200;  // the microphone was off in between

  void forget_() { this->next_ = this->filled_ = this->wanted_ = 0; }

  // Runs in the task of the real microphone.
  void heard_(const std::vector<uint8_t> &data) {
    LockGuard guard(this->lock_);
    if (this->active_) {
      this->data_callbacks_.call(data);
      return;
    }
    const size_t size = this->size_;
    if (data.empty() || data.size() > size)
      return;
    const uint32_t now = millis();
    if (now - this->heard_at_ > GAP_MS)
      this->forget_();
    this->heard_at_ = now;
    const size_t first = std::min(data.size(), size - this->next_);
    memcpy(this->kept_ + this->next_, data.data(), first);
    memcpy(this->kept_, data.data() + first, data.size() - first);
    this->next_ = (this->next_ + data.size()) % size;
    this->filled_ = std::min(size, this->filled_ + data.size());
    if (this->wanted_ > 0)
      this->wanted_ = std::min(this->filled_, this->wanted_ + data.size());
  }

  microphone::Microphone *mic_{nullptr};
  uint32_t history_ms_{200};
  Mutex lock_;
  uint8_t *kept_{nullptr};
  size_t size_{0};
  size_t next_{0};    // where the next sample goes
  size_t filled_{0};  // how much of kept_ belongs to one unbroken recording
  size_t wanted_{0};  // how much of its end start() hands over
  uint32_t heard_at_{0};
  uint32_t remembered_at_{0};
  volatile bool active_{false};
  bool held_{false};
};

}  // namespace esphome::pre_roll
