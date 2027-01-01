"""Constants for the KT Smart WiFi integration."""

from datetime import timedelta

DOMAIN = "kt_smart_wifi"

CONF_BSSID = "bssid"
CONF_DEVICE_KEY = "device_key"
CONF_DEVICE_TYPE = "device_type"
CONF_ORIGINAL_SERVER = "original_server"  # what the plug had before Home Assistant
CONF_OWN_SERVER = "own_server"  # what Home Assistant last set
CONF_PUSH = "push"
CONF_PUSH_ADDRESS = "push_address"
CONF_SERVER_CHANGED = "server_changed"  # only set by 0.3.0, which did not store the original
CONF_SSID = "ssid"

# Fixed key of the KT Smart WiFi app, the same for all users. Needed to search devices.
APP_KEY = "KangTai0abcd1234"

SCAN_INTERVAL = timedelta(seconds=10)
TIMER_INTERVAL = 300.0  # seconds between reads of the timers stored in the plug
SERVER_CHANGE_INTERVAL = 3600.0  # seconds; each change restarts the plug
PUSH_CONNECT_TIMEOUT = 180.0  # seconds a plug may take to report to Home Assistant
REDISCOVER_INTERVAL = 60.0  # seconds between searches for an unreachable plug
