"""Constants for the Netlink Router integration."""

from datetime import timedelta

DOMAIN = "netlink_router"

CONF_CODE = "code"
DEFAULT_HOST = "192.168.1.1"
DEFAULT_USERNAME = "admin"

SCAN_INTERVAL = timedelta(seconds=30)

# A phone that sleeps can leave the Wi-Fi list for a moment.
CONSIDER_HOME = timedelta(minutes=3)
