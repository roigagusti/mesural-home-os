"""Mesural device runtime (ESP-IDF). See docs/provisioning.md for the trust model.

Secrets are never compiled in: the device creates its own key on first boot and the server only receives its hash.
"""
import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import deep_sleep, sensor
from esphome.const import CONF_ID

CODEOWNERS = ["@agustiroig"]
DEPENDENCIES = ["esp32", "network", "wifi", "deep_sleep", "sensor"]
AUTO_LOAD = ["json"]

mesural_config_ns = cg.esphome_ns.namespace("mesural_config")
MesuralConfig = mesural_config_ns.class_("MesuralConfig", cg.PollingComponent)

CONF_BASE_URL = "base_url"
CONF_PROFILE = "profile"
CONF_FIRMWARE_VERSION = "firmware_version"
CONF_READING_SENSOR = "reading_sensor"
CONF_TEMPERATURE_SENSOR = "temperature_sensor"
CONF_HUMIDITY_SENSOR = "humidity_sensor"
CONF_SLEEP_CONTROLLER = "sleep_controller"
# The DHT polling component (esphome/components/dht). Referenced by C++ name because the platform exposes no Python class.
DHT = cg.esphome_ns.namespace("dht").class_("DHT", cg.PollingComponent)

CONFIG_SCHEMA = (
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(MesuralConfig),
            cv.Required(CONF_BASE_URL): cv.url,
            cv.Required(CONF_PROFILE): cv.string,
            cv.Required(CONF_FIRMWARE_VERSION): cv.string,
            cv.Required(CONF_READING_SENSOR): cv.use_id(DHT),
            cv.Required(CONF_TEMPERATURE_SENSOR): cv.use_id(sensor.Sensor),
            cv.Required(CONF_HUMIDITY_SENSOR): cv.use_id(sensor.Sensor),
            cv.Required(CONF_SLEEP_CONTROLLER): cv.use_id(deep_sleep.DeepSleepComponent),
        }
    )
    .extend(cv.polling_component_schema("5s"))
)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_base_url(config[CONF_BASE_URL].rstrip("/")))
    cg.add(var.set_profile(config[CONF_PROFILE]))
    cg.add(var.set_firmware_version(config[CONF_FIRMWARE_VERSION]))
    cg.add(var.set_reading_poller(await cg.get_variable(config[CONF_READING_SENSOR])))
    cg.add(var.set_temperature_sensor(await cg.get_variable(config[CONF_TEMPERATURE_SENSOR])))
    cg.add(var.set_humidity_sensor(await cg.get_variable(config[CONF_HUMIDITY_SENSOR])))
    cg.add(var.set_sleep_controller(await cg.get_variable(config[CONF_SLEEP_CONTROLLER])))
    # Independently verifiable identity of this image: the exact profile and version are written into the binary.
    # Before activating an OTA image the device looks for the expected marker in the downloaded bytes, so the
    # version it runs is the one the manifest authorised, not a string supplied by the server.
    cg.add_global(
        cg.RawStatement(
            f'extern const char MESURAL_IMAGE_ID[] __attribute__((used)) = '
            f'"MESURAL-FW|{config[CONF_PROFILE]}|{config[CONF_FIRMWARE_VERSION]}|END";'
        )
    )
