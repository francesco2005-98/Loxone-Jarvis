#pragma once
namespace esphome {
namespace setup_priority {
inline constexpr float PROCESSOR = 400.0f;
}
class Component {
 public:
  virtual void setup() {}
  virtual void loop() {}
  virtual float get_setup_priority() const { return 0; }
};
}  // namespace esphome
