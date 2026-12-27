// Mesural device runtime: identity, enrolment, key rotation, configuration and verified OTA.
//
// Secrets stay on the device. The device key is generated here on first boot, stored in NVS namespace "mesural"
// and only its SHA-256 hash ever leaves the device. Nothing secret is logged.
#pragma once

#include <string>
#include "esphome/core/component.h"
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/deep_sleep/deep_sleep_component.h"

namespace esphome {
namespace mesural_config {

enum class Stage : uint8_t { IDLE, ENROLLING, WAITING_CLAIM, READY };

class MesuralConfig : public PollingComponent {
 public:
  void setup() override;
  void update() override;  // service the awake cycle every 5 s
  float get_setup_priority() const override { return setup_priority::AFTER_WIFI; }

  void set_base_url(const std::string &url) { base_url_ = url; }
  void set_profile(const std::string &profile) { profile_ = profile; }
  void set_firmware_version(const std::string &version) { firmware_version_ = version; }
  // The DHT is read explicitly once per wake (or retried on failure), never by a parallel timer.
  void set_reading_poller(PollingComponent *poller) { reading_poller_ = poller; }
  void set_temperature_sensor(sensor::Sensor *sensor) { temperature_sensor_ = sensor; }
  void set_humidity_sensor(sensor::Sensor *sensor) { humidity_sensor_ = sensor; }
  void set_sleep_controller(deep_sleep::DeepSleepComponent *controller) { sleep_controller_ = controller; }

  // The key used for ingestion: a pending (rotated, not yet confirmed) key if there is one, else the current key.
  std::string ingest_key() const;
  std::string ingest_url() const;
  bool provisioned() const { return provisioned_; }
  // True only when a reading can be sent now: provisioned, Wi-Fi up, a valid HTTPS ingest URL and a plausible reading.
  // Logs the reason when it returns false. No HTTP request runs without a valid sample.
  bool can_submit_reading(float temperature, float humidity) const;
  // The device has been registered on the server (POST /device/v1/pairing returned 202) in this boot.
  bool registered() const { return enrolled_; }
  // Factory reset is erase-only: it never touches Wi-Fi or the server.
  // Called with the HTTP status of each ingestion. Confirms a pending rotation or drops it on rejection.
  void on_ingest_status(int status_code);

  // Explicit factory reset: erases only the Mesural namespace. Wi-Fi (ESP-IDF's own namespace) is kept, so the
  // device is re-enrolled with the same hardware and a new identity. Historical data stays on the server.
  bool factory_reset();

 private:
  bool get_(const char *key, std::string &out) const;
  bool set_(const char *key, const std::string &value);
  bool erase_(const char *key);
  void ensure_identity_();
  void enroll_();
  void new_pairing_id_(const char *reason);
  void poll_pairing_();
  bool fetch_config_();
  void submit_reading_();
  void sleep_if_due_();
  void handle_rotation_(const std::string &device_id);
  void maybe_update_firmware_(const std::string &url, const std::string &sha256, uint32_t size,
                              const std::string &version);
  void report_status_(const char *state, const char *detail);
  void confirm_boot_healthy_();
  void check_boot_verification_();
  bool check_and_apply_(const std::string &url, const std::string &sha256, uint32_t size,
                        const std::string &version);
  // Applies a reading interval (seconds), clamped to the supported range. Returns true when the period changed.
  bool apply_reading_interval_(uint32_t seconds);

  std::string base_url_;
  std::string profile_;
  std::string firmware_version_;
  bool ready_{false};
  bool provisioned_{false};
  bool enrolled_{false};
  bool update_busy_{false};
  uint32_t cycle_started_ms_{0};
  uint32_t last_sample_ms_{0};
  bool config_received_{false};
  bool reading_accepted_{false};
  std::string reading_body_;  // same body and unique ID when retrying a request with an uncertain outcome
  uint32_t last_enroll_ms_{0};
  uint8_t failures_{0};
  // Boot verification: true while this image is PENDING_VERIFY (new OTA, not yet confirmed by the server).
  bool pending_verify_{false};
  uint32_t pending_since_ms_{0};
  PollingComponent *reading_poller_{nullptr};
  sensor::Sensor *temperature_sensor_{nullptr};
  sensor::Sensor *humidity_sensor_{nullptr};
  deep_sleep::DeepSleepComponent *sleep_controller_{nullptr};
  uint32_t reading_interval_s_{60};
};

}  // namespace mesural_config
}  // namespace esphome
