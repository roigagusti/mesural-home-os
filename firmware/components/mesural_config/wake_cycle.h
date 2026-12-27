#pragma once
#include <cstdint>

namespace esphome {
namespace mesural_config {
namespace wake_cycle {

// Limit ordinary failed Wi-Fi, DHT and server attempts. Provisioning and pending OTA verification
// are deliberately exempt; in-flight OTA/HTTP operations are synchronous and not interrupted.
constexpr uint32_t AWAKE_BUDGET_MS = 90000;
constexpr uint32_t MIN_SLEEP_MS = 5000;

constexpr bool should_sleep(bool provisioned, bool pending_verify, bool ota_busy,
                            bool config_received, bool reading_accepted, uint32_t elapsed_ms) {
  return provisioned && !pending_verify && !ota_busy &&
         ((config_received && reading_accepted) || elapsed_ms >= AWAKE_BUDGET_MS);
}

// Server interval is seconds (30..86400). Target wake-to-wake cadence, not interval plus awake time.
// Always leave a positive sleep window, even following a slow connection or OTA download.
constexpr uint32_t sleep_ms(uint32_t interval_s, uint32_t elapsed_ms) {
  const uint32_t interval = (interval_s < 30 ? 30 : (interval_s > 86400 ? 86400 : interval_s)) * 1000U;
  return elapsed_ms < interval && interval - elapsed_ms > MIN_SLEEP_MS
             ? interval - elapsed_ms : MIN_SLEEP_MS;
}
}  // namespace wake_cycle
}  // namespace mesural_config
}  // namespace esphome
