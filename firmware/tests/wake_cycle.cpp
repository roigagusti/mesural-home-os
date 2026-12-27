#include "../components/mesural_config/wake_cycle.h"
using namespace esphome::mesural_config::wake_cycle;

static_assert(should_sleep(true, false, false, true, true, 6000), "successful cycle sleeps");
static_assert(!should_sleep(true, false, false, true, false, 6000), "wait for accepted reading");
static_assert(!should_sleep(true, false, false, false, true, 6000), "wait for configuration/OTA");
static_assert(!should_sleep(true, false, false, false, false, AWAKE_BUDGET_MS - 1), "retry before deadline");
static_assert(should_sleep(true, false, false, false, false, AWAKE_BUDGET_MS), "outage bounded");
static_assert(!should_sleep(false, false, false, true, true, 1000000), "never sleep during provisioning");
static_assert(!should_sleep(true, true, false, true, true, 1000000), "never sleep before OTA verification");
static_assert(!should_sleep(true, false, true, true, true, 1000000), "never sleep during OTA");
static_assert(sleep_ms(3600, 10000) == 3590000, "subtract elapsed time from interval");
static_assert(sleep_ms(60, 12000) == 48000, "normal cadence");
static_assert(sleep_ms(30, 90000) == MIN_SLEEP_MS, "no underflow after failure");
static_assert(sleep_ms(86400, 1000) == 86399000, "one day interval fits");
static_assert(sleep_ms(0, 0) == 30000, "lower bound");
static_assert(sleep_ms(0xFFFFFFFFu, 0) == 86400000, "upper bound");

int main() { return 0; }
