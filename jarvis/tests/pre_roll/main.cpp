// Every sample carries its own number, so a gap, a repetition or a wrong order shows at once.
#include "pre_roll.h"
#include <cstdio>
uint32_t esphome::now_ms = 1000;
using esphome::now_ms;
#define CHECK(x) \
  if (!(x)) { \
    printf("line %d: %s\n", __LINE__, #x); \
    return 1; \
  }
struct Real : esphome::microphone::Microphone {
  int listeners = 0;
  uint16_t count = 0;
  void start() override { listeners++; }
  void stop() override { listeners--; }
  void loop() { state_ = listeners ? esphome::microphone::STATE_RUNNING : esphome::microphone::STATE_STOPPED; }
  void hear(int ms) {  // in pieces of 16 ms, as the driver reads
    for (int at = 0; at < ms; at += 16) {
      std::vector<uint8_t> data(512);
      for (int i = 0; i < 256; i++, count++)
        memcpy(&data[i * 2], &count, 2);
      now_ms += 16;
      data_callbacks_.call(data);
    }
  }
};
int main() {
  Real real;
  esphome::pre_roll::PreRollMicrophone mic;
  std::vector<uint16_t> got;
  mic.set_microphone(&real);
  mic.set_history_ms(200);
  mic.setup();
  mic.add_data_callback([&](const std::vector<uint8_t> &data) {
    for (size_t i = 0; i + 1 < data.size(); i += 2)
      got.push_back(data[i] | data[i + 1] << 8);
  });
  auto whole = [&]() {
    for (size_t i = 1; i < got.size(); i++)
      if (got[i] != uint16_t(got[i - 1] + 1))
        return false;
    return !got.empty() && got.back() == uint16_t(real.count - 1);
  };
  for (int wait : {0, 16, 48, 160, 800}) {  // from the wake word to the start of the stream
    got.clear();
    real.start();  // the wake word listens
    real.loop();
    real.hear(1504);
    CHECK(got.empty());
    mic.remember();
    real.stop();  // the wake word lets go
    CHECK(real.listeners == 1);
    real.hear(wait);
    const uint16_t called = real.count - wait * 16;
    mic.start();
    CHECK(mic.is_running() && real.listeners == 1);
    real.hear(320);
    CHECK(whole());
    CHECK(wait > 300 ? got.size() == (500 + 320) * 16 : got.front() == uint16_t(called - 200 * 16));
    mic.stop();
    CHECK(real.listeners == 0 && mic.is_stopped());
    real.loop();
  }
  got.clear();  // a reply without the wake word: nothing from before
  real.start();
  real.loop();
  real.hear(480);
  real.stop();
  const uint16_t from = real.count;
  mic.start();
  real.hear(160);
  CHECK(got.front() == from && whole());
  mic.stop();
  real.loop();
  got.clear();  // after a break only what came after it
  real.start();
  real.hear(480);
  now_ms += 5000;
  const uint16_t again = real.count;
  real.hear(96);
  mic.remember();
  real.stop();
  mic.start();
  CHECK(got.size() == 96 * 16 && got.front() == again && whole());
  mic.stop();
  real.start();  // the server is gone: the microphone must not stay open
  real.loop();
  real.hear(480);
  mic.remember();
  real.stop();
  real.hear(1600);
  mic.loop();
  CHECK(real.listeners == 1);
  real.hear(480);
  mic.loop();
  CHECK(real.listeners == 0);
  got.clear();
  mic.start();
  CHECK(got.empty());
  mic.stop();
  CHECK(real.listeners == 0);
  return 0;
}
