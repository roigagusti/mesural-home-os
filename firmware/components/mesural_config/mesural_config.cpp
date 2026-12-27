#include "mesural_config.h"
#include "wake_cycle.h"

#include <cmath>
#include <cstdlib>
#include <cstring>
#include <cstdio>

#include "esphome/components/json/json_util.h"
#include "esphome/components/network/util.h"
#include "esphome/core/log.h"
#include "esphome/core/helpers.h"

#include "esp_http_client.h"
#include "esp_crt_bundle.h"
#include "esp_ota_ops.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_sleep.h"
#include "esp_wifi.h"
#include "mbedtls/base64.h"
#include "mbedtls/sha256.h"
#include "nvs.h"
#include "nvs_flash.h"

// Defined at global scope by the generated code (see __init__.py). Referenced here so the linker keeps it.
extern const char MESURAL_IMAGE_ID[];

namespace esphome {
namespace mesural_config {

static const char *const TAG = "mesural";

static const char *const NS = "mesural";
static const uint32_t ENROLL_RETRY_MS = 60 * 1000;        // enrolment retry
static const size_t MAX_BODY = 2048;
static const uint32_t READING_MIN_S = 30;     // same lower bound as the server (provisioning.py)
static const uint32_t READING_MAX_S = 86400;  // one day
// ESP-IDF NVS keys are limited to 15 characters. The old "reading_interval_s" never persisted.
static const char *const READING_KEY = "interval_s";
// A new image must reach the server (authenticated 200 on the config endpoint) within this time, or it is rolled back.
static const uint32_t VERIFY_DEADLINE_MS = 10 * 60 * 1000;
static const char *const PENDING_VERSION_KEY = "ota_pending";   // version being installed
static const char *const FAILED_VERSION_KEY = "ota_failed";     // version that rolled back; never retried

// ESP-IDF writes esphome.name into the image's app description (project_name). It must equal the profile name
// of the image being activated, so a firmware built for another hardware profile is never installed.
// The app description's version is ESPHome's own version, so the version is not used for this check: integrity
// is established by the SHA-256 of the whole image, which comes from the authenticated manifest.
#ifndef PROFILE_PROJECT_NAME
#define PROFILE_PROJECT_NAME "mesural-e32-dht22"
#endif

// ---- helpers -------------------------------------------------------------------

static std::string hex_of(const uint8_t *data, size_t n) {
  static const char *digits = "0123456789abcdef";
  std::string out;
  out.reserve(n * 2);
  for (size_t i = 0; i < n; i++) {
    out.push_back(digits[data[i] >> 4]);
    out.push_back(digits[data[i] & 0x0F]);
  }
  return out;
}

// URL-safe base64 without padding, produced from 32 random bytes.
static std::string random_key() {
  uint8_t raw[32];
  esp_fill_random(raw, sizeof(raw));
  unsigned char enc[64];
  size_t olen = 0;
  mbedtls_base64_encode(enc, sizeof(enc), &olen, raw, sizeof(raw));
  std::string s(reinterpret_cast<char *>(enc), olen);
  for (auto &c : s) {
    if (c == '+') c = '-';
    if (c == '/') c = '_';
  }
  while (!s.empty() && s.back() == '=') s.pop_back();
  return s;
}

static std::string sha256_hex_of(const std::string &text) {
  uint8_t out[32];
  mbedtls_sha256_context ctx;
  mbedtls_sha256_init(&ctx);
  mbedtls_sha256_starts(&ctx, 0);
  mbedtls_sha256_update(&ctx, reinterpret_cast<const uint8_t *>(text.data()), text.size());
  mbedtls_sha256_finish(&ctx, out);
  mbedtls_sha256_free(&ctx);
  return hex_of(out, sizeof(out));
}

// One HTTPS request with certificate validation against the ESP-IDF bundle. Returns HTTP status or -1.
static int http_call(esp_http_client_method_t method, const std::string &url,
                     const std::string &device_key, const std::string &body, std::string &response) {
  esp_http_client_config_t cfg = {};
  cfg.url = url.c_str();
  cfg.method = method;
  cfg.timeout_ms = 15000;
  cfg.crt_bundle_attach = esp_crt_bundle_attach;
  esp_http_client_handle_t c = esp_http_client_init(&cfg);
  if (c == nullptr) return -1;
  esp_http_client_set_header(c, "Content-Type", "application/json");
  esp_http_client_set_header(c, "User-Agent", "mesural-node/2.0");
  if (!device_key.empty()) esp_http_client_set_header(c, "X-Device-Key", device_key.c_str());
  int status = -1;
  if (esp_http_client_open(c, (int) body.size()) == ESP_OK) {
    const bool body_sent = body.empty() || esp_http_client_write(c, body.c_str(), (int) body.size()) == (int) body.size();
    if (body_sent && esp_http_client_fetch_headers(c) >= 0) {
      status = esp_http_client_get_status_code(c);
      char buf[512];
      response.clear();
      int n;
      while ((n = esp_http_client_read(c, buf, sizeof(buf))) > 0 && response.size() < MAX_BODY) {
        response.append(buf, n);
      }
    }
  }
  esp_http_client_close(c);
  esp_http_client_cleanup(c);
  return status;
}

// ---- NVS -----------------------------------------------------------------------

bool MesuralConfig::get_(const char *key, std::string &out) const {
  nvs_handle_t h;
  if (nvs_open(NS, NVS_READONLY, &h) != ESP_OK) return false;
  size_t len = 0;
  esp_err_t err = nvs_get_str(h, key, nullptr, &len);
  if (err != ESP_OK || len == 0 || len > 512) {
    nvs_close(h);
    return false;
  }
  std::string buf(len, '\0');
  err = nvs_get_str(h, key, &buf[0], &len);
  nvs_close(h);
  if (err != ESP_OK) return false;
  buf.resize(len - 1);
  out = buf;
  return true;
}

bool MesuralConfig::set_(const char *key, const std::string &value) {
  nvs_handle_t h;
  if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) return false;
  esp_err_t err = nvs_set_str(h, key, value.c_str());
  if (err == ESP_OK) err = nvs_commit(h);  // commit survives a power cut
  nvs_close(h);
  return err == ESP_OK;
}

bool MesuralConfig::erase_(const char *key) {
  nvs_handle_t h;
  if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) return false;
  nvs_erase_key(h, key);
  esp_err_t err = nvs_commit(h);
  nvs_close(h);
  return err == ESP_OK;
}

// ---- lifecycle -------------------------------------------------------------------

void MesuralConfig::setup() {
  this->cycle_started_ms_ = millis();
  this->ready_ = true;
  this->ensure_identity_();
  std::string tmp;
  this->provisioned_ = this->get_("device_id", tmp) && this->get_("device_key", tmp) && this->get_("ingest_url", tmp);
  // A stored pairing ID is only a local value. It is not proof that the server knows it, so registration is always
  // (re)confirmed with the server before the device waits for a claim.
  this->enrolled_ = false;
  this->check_boot_verification_();
  ESP_LOGI(TAG, "identity ready, provisioned=%s, image=%s", this->provisioned_ ? "yes" : "no", MESURAL_IMAGE_ID);
  // Read by the Mesural Home installer over USB to claim this device. It is not a credential: the claim also
  // needs a logged-in owner, and only the hash of the device key is ever sent to the server.
  std::string pairing;
  if (this->get_("pairing_id", pairing)) ESP_LOGI(TAG, "Mesural pairing code: %s", pairing.c_str());
  ESP_LOGI(TAG, "wake source: %s", esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_TIMER ? "RTC timer" : "power/reset");
  if (!this->provisioned_) ESP_LOGI(TAG, "server registration pending: staying awake for provisioning");
  // Restore the last reading interval chosen on the server, so a reboot keeps it without waiting for the next check.
  std::string interval;
  if (this->get_(READING_KEY, interval)) this->apply_reading_interval_(std::strtoul(interval.c_str(), nullptr, 10));
}

bool MesuralConfig::apply_reading_interval_(uint32_t seconds) {
  if (seconds == 0) return false;
  uint32_t clamped = seconds < READING_MIN_S ? READING_MIN_S : (seconds > READING_MAX_S ? READING_MAX_S : seconds);
  if (clamped == this->reading_interval_s_) return false;
  this->reading_interval_s_ = clamped;
  // This is now the target wake-to-wake interval; DHT sampling has no independent timer.
  ESP_LOGI(TAG, "reading interval set to %u s", static_cast<unsigned>(clamped));
  return true;
}

void MesuralConfig::ensure_identity_() {
  std::string tmp;
  if (!this->get_("device_key", tmp)) {
    // First boot: the device creates its own secret. It never leaves the device except as a SHA-256 hash.
    if (!this->set_("device_key", random_key())) {
      ESP_LOGE(TAG, "could not store device key");
      this->mark_failed();
      return;
    }
  }
  if (!this->get_("pairing_id", tmp)) {
    uint8_t raw[16];
    esp_fill_random(raw, sizeof(raw));
    this->set_("pairing_id", hex_of(raw, sizeof(raw)));
  }
}

std::string MesuralConfig::ingest_key() const {
  std::string pending, current;
  if (this->get_("pending_key", pending)) return pending;
  this->get_("device_key", current);
  return current;
}

bool MesuralConfig::can_submit_reading(float temperature, float humidity) const {
  if (!this->provisioned_) {
    ESP_LOGW(TAG, "not provisioned yet: reading not sent");
    return false;
  }
  if (!network::is_connected()) {
    ESP_LOGW(TAG, "no Wi-Fi: reading not sent");
    return false;
  }
  if (this->ingest_url().rfind("https://", 0) != 0 || this->ingest_key().empty()) {
    ESP_LOGW(TAG, "no valid ingest URL or key stored: reading not sent");
    return false;
  }
  if (!std::isfinite(temperature) || !std::isfinite(humidity)) {
    ESP_LOGW(TAG, "invalid DHT22 read, skipping");
    return false;
  }
  if (temperature < -40 || temperature > 80 || humidity < 0 || humidity > 100) {
    ESP_LOGW(TAG, "reading out of range, skipping");
    return false;
  }
  return true;
}

std::string MesuralConfig::ingest_url() const {
  std::string url;
  this->get_("ingest_url", url);
  return url;
}

void MesuralConfig::on_ingest_status(int status_code) {
  std::string pending;
  if (!this->get_("pending_key", pending)) return;
  if (status_code == 204) {
    // The new key works: confirm it on the server (which revokes the old key), then promote it locally.
    std::string device_id, ignored;
    this->get_("device_id", device_id);
    int s = http_call(HTTP_METHOD_POST, this->base_url_ + "/device/v1/" + device_id + "/rotate/confirm", pending, "",
                      ignored);
    // 204: confirmed now. 401: the server no longer has this key as pending, which means an earlier confirmation
    // already promoted it (power was lost before it was saved here). The server accepted the reading with this key
    // just now, so it is the active key and is saved as the device key.
    if (s == 204 || s == 401) {
      if (this->set_("device_key", pending)) {
        this->erase_("pending_key");
        ESP_LOGI(TAG, "key rotation confirmed");
      }
    }
  } else if (status_code == 401) {
    // Rejected: keep the current key and drop the pending one.
    this->erase_("pending_key");
    ESP_LOGW(TAG, "pending key rejected, keeping current key");
  }
}

// ---- enrolment -----------------------------------------------------------------

void MesuralConfig::enroll_() {
  std::string pairing_id, key;
  this->get_("pairing_id", pairing_id);
  this->get_("device_key", key);
  std::string body = std::string("{\"pairing_id\":\"") + pairing_id + "\",\"key_hash\":\"" +
                     sha256_hex_of(key) + "\",\"profile_id\":\"" + this->profile_ + "\",\"firmware_version\":\"" +
                     this->firmware_version_ + "\"}";
  ESP_LOGI(TAG, "registering pairing %s with %s", pairing_id.c_str(), this->base_url_.c_str());
  std::string resp;
  int s = http_call(HTTP_METHOD_POST, this->base_url_ + "/device/v1/pairing", "", body, resp);
  ESP_LOGI(TAG, "registration response: HTTP %d %s", s, resp.substr(0, 120).c_str());
  if (s == 202) {
    this->enrolled_ = true;
    ESP_LOGI(TAG, "registered on Mesural Home: claim pairing code %s from the panel", pairing_id.c_str());
  } else if (s == 404 || s == 409) {
    // The server does not hold this pairing ID as the same device. Start again with a new pairing ID, which is
    // registered on the next attempt.
    ESP_LOGW(TAG, "server rejected pairing %s (HTTP %d): generating a new pairing code", pairing_id.c_str(), s);
    this->new_pairing_id_("rejected by the server");
  } else if (s < 0) {
    ESP_LOGW(TAG, "no response from the server (Wi-Fi, DNS or TLS): will retry");
  } else {
    ESP_LOGW(TAG, "registration failed with HTTP %d: will retry", s);
  }
}

void MesuralConfig::new_pairing_id_(const char *reason) {
  uint8_t raw[16];
  esp_fill_random(raw, sizeof(raw));
  std::string id = hex_of(raw, sizeof(raw));
  this->set_("pairing_id", id);
  this->enrolled_ = false;
  this->last_enroll_ms_ = 0;
  ESP_LOGI(TAG, "new pairing code %s (%s)", id.c_str(), reason);
}

void MesuralConfig::poll_pairing_() {
  std::string pairing_id, key;
  this->get_("pairing_id", pairing_id);
  this->get_("device_key", key);
  std::string resp;
  int s = http_call(HTTP_METHOD_GET, this->base_url_ + "/device/v1/pairing/" + pairing_id, key, "", resp);
  if (s == 404 || s == 401) {
    // The server does not know this pairing for this key: register again (the same ID first; see enroll_).
    ESP_LOGW(TAG, "server does not know pairing %s (HTTP %d): registering again", pairing_id.c_str(), s);
    this->enrolled_ = false;
    this->last_enroll_ms_ = 0;
    return;
  }
  if (s != 200) {
    ESP_LOGW(TAG, "pairing status check failed with HTTP %d", s);
    return;
  }
  json::parse_json(resp, [this](JsonObject root) -> bool {
    const char *status = root["status"];
    if (status != nullptr && strcmp(status, "expired") == 0) {
      // The server stopped accepting claims for this pairing. Enrol again with the same identifier and key hash:
      // the server renews the window for a waiting device, so the printed pairing code stays usable.
      this->enrolled_ = false;
      this->last_enroll_ms_ = 0;
      ESP_LOGW(TAG, "pairing expired, requesting renewal");
      return true;
    }
    if (status == nullptr || strcmp(status, "claimed") != 0) return true;
    const char *device_id = root["device_id"];
    const char *ingest_url = root["ingest_url"];
    if (device_id == nullptr || ingest_url == nullptr) return true;
    if (!this->set_("device_id", device_id) || !this->set_("ingest_url", ingest_url)) return false;
    this->provisioned_ = true;
    this->cycle_started_ms_ = millis();  // do not count time spent waiting for the owner
    ESP_LOGI(TAG, "claimed: provisioned");
    return true;
  });
}

// ---- configuration, rotation, firmware ---------------------------------------------

bool MesuralConfig::fetch_config_() {
  std::string device_id, key;
  this->get_("device_id", device_id);
  this->get_("device_key", key);
  std::string resp;
  int s = http_call(HTTP_METHOD_GET, this->base_url_ + "/device/v1/" + device_id + "/config", key, "", resp);
  if (s == 401) {
    ESP_LOGW(TAG, "device key rejected by the server; keeping configuration until the owner re-claims it");
    return false;
  }
  if (s != 200) {
    ESP_LOGW(TAG, "configuration request failed (HTTP %d)", s);
    return false;
  }
  bool want_rotation = false;
  std::string fw_url, fw_sha, fw_version;
  uint32_t fw_size = 0;
  uint32_t interval = 0;
  const bool parsed = json::parse_json(resp, [&](JsonObject root) -> bool {
    want_rotation = root["rotation_requested"] | false;
    interval = root["interval_seconds"] | 0;
    JsonObject target = root["firmware"]["target"];
    if (!target.isNull()) {
      const char *u = target["url"];
      const char *h = target["sha256"];
      const char *v = target["version"];
      if (u && h && v) {
        fw_url = u;
        fw_sha = h;
        fw_version = v;
        fw_size = target["size_bytes"] | 0;
      }
    }
    return true;
  });
  if (!parsed || interval < READING_MIN_S || interval > READING_MAX_S) {
    ESP_LOGW(TAG, "invalid configuration response");
    return false;
  }
  this->confirm_boot_healthy_();
  this->apply_reading_interval_(interval);
  // Avoid a flash write on each wake, but retry persisting if the previous write failed.
  const std::string configured_interval = std::to_string(this->reading_interval_s_);
  std::string stored_interval;
  if ((!this->get_(READING_KEY, stored_interval) || stored_interval != configured_interval) &&
      !this->set_(READING_KEY, configured_interval)) {
    ESP_LOGW(TAG, "could not persist reading interval");
  }
  std::string pending;
  if (want_rotation && !this->get_("pending_key", pending)) {
    this->handle_rotation_(device_id);
  }
  if (!fw_url.empty() && !this->update_busy_ && !this->pending_verify_) {
    this->maybe_update_firmware_(fw_url, fw_sha, fw_size, fw_version);
  }
  return true;
}

void MesuralConfig::handle_rotation_(const std::string &device_id) {
  std::string old_key;
  this->get_("device_key", old_key);
  std::string new_key = random_key();
  // Persist the new key as pending BEFORE telling the server, so a power cut cannot lose it.
  if (!this->set_("pending_key", new_key)) return;
  std::string body = std::string("{\"new_key_hash\":\"") + sha256_hex_of(new_key) + "\"}";
  std::string resp;
  int s = http_call(HTTP_METHOD_POST, this->base_url_ + "/device/v1/" + device_id + "/rotate", old_key, body, resp);
  if (s != 202) {
    this->erase_("pending_key");  // the old key is still valid on the server, nothing is lost
    ESP_LOGW(TAG, "rotation request failed (HTTP %d)", s);
  } else {
    ESP_LOGI(TAG, "rotation requested, confirming with the new key on the next reading");
  }
}

void MesuralConfig::report_status_(const char *state, const char *detail) {
  std::string device_id, key;
  this->get_("device_id", device_id);
  this->get_("device_key", key);
  std::string body = std::string("{\"state\":\"") + state + "\",\"detail\":\"" + detail + "\"}";
  std::string resp;
  http_call(HTTP_METHOD_POST, this->base_url_ + "/device/v1/" + device_id + "/status", key, body, resp);
}

void MesuralConfig::maybe_update_firmware_(const std::string &url, const std::string &sha256, uint32_t size,
                                           const std::string &version) {
  if (version == this->firmware_version_) return;  // already running it
  std::string failed;
  if (this->get_(FAILED_VERSION_KEY, failed) && failed == version) return;  // rolled back before
  this->update_busy_ = true;
  this->report_status_("downloading", "");
  bool ok = this->check_and_apply_(url, sha256, size, version);
  if (ok) {
    this->report_status_("installing", "");
    ESP_LOGI(TAG, "firmware %s verified and activated, restarting", version.c_str());
    esp_restart();
  }
  this->update_busy_ = false;
}

// Streams the image into the inactive OTA partition, computing SHA-256 on the fly. The new image is activated only
// if the size, the SHA-256 and the embedded profile and version all match. Otherwise the running image is kept.
bool MesuralConfig::check_and_apply_(const std::string &url, const std::string &sha256, uint32_t size,
                                     const std::string &version) {
  const esp_partition_t *part = esp_ota_get_next_update_partition(nullptr);
  if (part == nullptr) return false;
  // Size checks before anything is written: the image must fit the inactive slot and not be empty.
  if (size == 0 || size > part->size) {
    ESP_LOGE(TAG, "image size %u does not fit the update slot (%u bytes)", (unsigned) size, (unsigned) part->size);
    this->report_status_("failed", "image does not fit the partition");
    return false;
  }
  std::string key;
  this->get_("device_key", key);

  esp_http_client_config_t cfg = {};
  cfg.url = url.c_str();
  cfg.timeout_ms = 30000;
  cfg.crt_bundle_attach = esp_crt_bundle_attach;
  esp_http_client_handle_t c = esp_http_client_init(&cfg);
  if (c == nullptr) return false;
  esp_http_client_set_header(c, "X-Device-Key", key.c_str());
  esp_http_client_set_header(c, "User-Agent", "mesural-node/2.0");

  bool ok = false;
  esp_ota_handle_t handle = 0;
  if (esp_http_client_open(c, 0) == ESP_OK && esp_http_client_fetch_headers(c) >= 0 &&
      esp_http_client_get_status_code(c) == 200 && esp_ota_begin(part, size, &handle) == ESP_OK) {
    mbedtls_sha256_context ctx;
    mbedtls_sha256_init(&ctx);
    mbedtls_sha256_starts(&ctx, 0);
    uint8_t buf[1024];
    uint32_t total = 0;
    bool io_ok = true;
    int n;
    // The image must contain its own identity marker for exactly this profile and version. The window keeps the
    // tail of the stream so a marker split across two reads is still found.
    const std::string marker = std::string("MESURAL-FW|") + this->profile_ + "|" + version + "|END";
    bool marker_found = false;
    std::string window;
    const uint32_t download_start = millis();
    while ((n = esp_http_client_read(c, reinterpret_cast<char *>(buf), sizeof(buf))) > 0) {
      if (millis() - download_start > 180000) { io_ok = false; break; }
      total += n;
      if (total > size) { io_ok = false; break; }
      mbedtls_sha256_update(&ctx, buf, n);
      if (!marker_found) {
        window.append(reinterpret_cast<const char *>(buf), n);
        if (window.find(marker) != std::string::npos) marker_found = true;
        if (window.size() > marker.size()) window.erase(0, window.size() - (marker.size() - 1));
      }
      if (esp_ota_write(handle, buf, n) != ESP_OK) { io_ok = false; break; }
    }
    uint8_t digest[32];
    mbedtls_sha256_finish(&ctx, digest);
    mbedtls_sha256_free(&ctx);
    if (io_ok && n == 0 && total == size && hex_of(digest, 32) == sha256 && marker_found) {
      if (esp_ota_end(handle) == ESP_OK) {
        esp_app_desc_t desc;
        if (esp_ota_get_partition_description(part, &desc) == ESP_OK &&
            strcmp(desc.project_name, PROFILE_PROJECT_NAME) == 0 && marker_found) {
          // Record the attempt before changing the boot partition, so a reboot can tell a rollback apart.
          this->set_(PENDING_VERSION_KEY, version);
          ok = esp_ota_set_boot_partition(part) == ESP_OK;
        } else {
          ESP_LOGE(TAG, "image is not for this hardware profile: not activated");
        }
      }
    } else {
      ESP_LOGE(TAG, "integrity or identity check failed (sha256=%d, marker=%d): image not activated",
               hex_of(digest, 32) == sha256, marker_found);
      esp_ota_abort(handle);
    }
  } else if (handle != 0) {
    esp_ota_abort(handle);
  }
  esp_http_client_close(c);
  esp_http_client_cleanup(c);
  if (!ok) this->report_status_("failed", "verification or download failed");
  return ok;
}

// Runs once at boot. Detects whether this image is waiting for verification, and whether the previous install
// attempt was rolled back (the version recorded before the reboot is not the running one). A rolled-back version is
// remembered so the device does not install it again on every cycle.
void MesuralConfig::check_boot_verification_() {
  const esp_partition_t *running = esp_ota_get_running_partition();
  esp_ota_img_states_t state = ESP_OTA_IMG_UNDEFINED;
  if (running != nullptr && esp_ota_get_state_partition(running, &state) == ESP_OK &&
      state == ESP_OTA_IMG_PENDING_VERIFY) {
    this->pending_verify_ = true;
    this->pending_since_ms_ = millis();
    ESP_LOGW(TAG, "running a new image: waiting for authenticated contact before it is confirmed");
  }
  std::string attempted;
  if (this->get_(PENDING_VERSION_KEY, attempted) && attempted != this->firmware_version_ && !this->pending_verify_) {
    // The image we tried to install is not running: the install was rolled back.
    this->set_(FAILED_VERSION_KEY, attempted);
    this->erase_(PENDING_VERSION_KEY);
    ESP_LOGE(TAG, "install of %s was rolled back; this version will not be retried", attempted.c_str());
  }
}

// Called only after the server has accepted this device's key on an authenticated request.
void MesuralConfig::confirm_boot_healthy_() {
  if (!this->pending_verify_) return;
  if (esp_ota_mark_app_valid_cancel_rollback() == ESP_OK) {
    this->pending_verify_ = false;
    this->erase_(PENDING_VERSION_KEY);
    ESP_LOGI(TAG, "new image confirmed by Mesural Home");
  }
}

// Read the DHT synchronously after Wi-Fi and configuration. No independent DHT timer or delayed send script.
void MesuralConfig::submit_reading_() {
  if (this->reading_accepted_) return;
  if (this->reading_body_.empty()) {
    // At least three seconds after startup, and each poll is five seconds apart (DHT22 requires >=2s).
    const uint32_t now = millis();
    if (now < 3000 || (this->last_sample_ms_ != 0 && now - this->last_sample_ms_ < 2500) ||
        this->reading_poller_ == nullptr || this->temperature_sensor_ == nullptr || this->humidity_sensor_ == nullptr) return;
    this->last_sample_ms_ = now;
    this->reading_poller_->update();
    const float t = this->temperature_sensor_->state;
    const float h = this->humidity_sensor_->state;
    if (!this->can_submit_reading(t, h)) return;

    // millis() starts again at every wake. Use random 128-bit IDs instead to avoid SQLite deduplication
    // discarding readings after subsequent wakes. Generate with Wi-Fi active, when ESP32 RNG has entropy.
    uint8_t raw[16];
    esp_fill_random(raw, sizeof(raw));
    const std::string reading_id = hex_of(raw, sizeof(raw));
    ESP_LOGI(TAG, "DHT22 sample: %.1f C, %.1f %%", t, h);
    wifi_ap_record_t ap = {};
    std::string rssi;
    if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK && ap.rssi >= -120 && ap.rssi <= 0) {
      rssi = ",\"wifi_rssi\":" + std::to_string(static_cast<int>(ap.rssi));
    }
    char values[96];
    snprintf(values, sizeof(values), "{\"t\":%.1f,\"h\":%.1f,\"uptime_seconds\":%lu",
             t, h, static_cast<unsigned long>(millis() / 1000));
    this->reading_body_ = std::string(values) + rssi + ",\"firmware_version\":\"" +
                          this->firmware_version_ + "\",\"reading_id\":\"" + reading_id + "\"}";
  }
  const std::string url = this->ingest_url();
  const std::string key = this->ingest_key();
  if (!network::is_connected() || url.rfind("https://", 0) != 0 || key.empty()) return;
  std::string resp;
  const int status = http_call(HTTP_METHOD_POST, url, key, this->reading_body_, resp);
  this->on_ingest_status(status);
  if (status == 204) {
    this->reading_accepted_ = true;
    ESP_LOGI(TAG, "reading accepted");
  } else {
    ESP_LOGW(TAG, "reading failed (HTTP %d); will retry", status);
  }
}

void MesuralConfig::sleep_if_due_() {
  const uint32_t elapsed = millis() - this->cycle_started_ms_;
  if (!wake_cycle::should_sleep(this->provisioned_, this->pending_verify_, this->update_busy_,
                                this->config_received_, this->reading_accepted_, elapsed)) return;
  const uint32_t duration = wake_cycle::sleep_ms(this->reading_interval_s_, elapsed);
  ESP_LOGI(TAG, "deep sleep for %lu ms (interval %lu s, reading %s, config %s)",
           static_cast<unsigned long>(duration), static_cast<unsigned long>(this->reading_interval_s_),
           this->reading_accepted_ ? "accepted" : "not sent", this->config_received_ ? "received" : "unavailable");
  // ESPHome's deep sleep component performs normal shutdown (including preference persistence) and
  // configures the RTC wake timer. No run_duration and no GPIO wake source: only this state machine can sleep.
  this->sleep_controller_->set_sleep_duration(duration);
  this->sleep_controller_->begin_sleep(true);
}

void MesuralConfig::update() {
  if (this->pending_verify_ && millis() - this->pending_since_ms_ > VERIFY_DEADLINE_MS) {
    // Never enter deep sleep on an unconfirmed OTA image: the next boot would trigger rollback.
    ESP_LOGE(TAG, "image not verified in time: rolling back");
    esp_ota_mark_app_invalid_rollback_and_reboot();
    return;
  }
  if (!this->ready_) return;
  this->sleep_if_due_();  // do not start another network attempt after the ordinary awake budget
  if (!network::is_connected()) {
    this->last_enroll_ms_ = 0;
    this->sleep_if_due_();  // only provisioned, verified devices may sleep following an outage
    return;
  }
  uint32_t now = millis();
  if (!this->provisioned_) {
    if (!this->enrolled_ && (this->last_enroll_ms_ == 0 || now - this->last_enroll_ms_ >= ENROLL_RETRY_MS)) {
      this->last_enroll_ms_ = now == 0 ? 1 : now;
      this->enroll_();
    }
    if (this->enrolled_) this->poll_pairing_();
    if (!this->provisioned_) return;  // stay awake for improv_serial and the owner's claim
  }
  // Check server configuration and OTA at *every wake*, not every 15 minutes of uptime.
  // This is synchronous; any OTA finishes or restarts before we consider sleep.
  if (!this->config_received_ || this->pending_verify_) this->config_received_ = this->fetch_config_();
  this->submit_reading_();
  this->sleep_if_due_();
}

bool MesuralConfig::factory_reset() {
  nvs_handle_t h;
  if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) return false;
  esp_err_t err = nvs_erase_all(h);
  if (err == ESP_OK) err = nvs_commit(h);
  nvs_close(h);
  ESP_LOGW(TAG, "factory reset of Mesural configuration: %s", err == ESP_OK ? "done" : "failed");
  return err == ESP_OK;
}

}  // namespace mesural_config
}  // namespace esphome
