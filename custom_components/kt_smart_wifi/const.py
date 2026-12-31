"""Constants for the KT Smart WiFi integration."""

from datetime import timedelta

DOMAIN = "kt_smart_wifi"

CONF_BSSID = "bssid"
CONF_DEVICE_KEY = "device_key"
CONF_DEVICE_TYPE = "device_type"
CONF_SSID = "ssid"

# Fixed key of the KT Smart WiFi app, the same for all users. Needed to search devices.
APP_KEY = "KangTai0abcd1234"

SCAN_INTERVAL = timedelta(seconds=10)
TIMER_INTERVAL = 300.0  # seconds between reads of the timers stored in the plug
REDISCOVER_INTERVAL = 60.0  # seconds between searches for an unreachable plug
