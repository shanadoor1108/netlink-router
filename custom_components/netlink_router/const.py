"""Constants for the Netlink Router integration."""

from datetime import timedelta

DOMAIN = "netlink_router"

CONF_AUTO = "auto_login"
CONF_CODE = "code"
CONF_CONTROL = "control"
DEFAULT_HOST = "192.168.1.1"
DEFAULT_USERNAME = "admin"

# The LAN ports are read often, so that a loose cable is noticed at once.
PORT_INTERVAL = timedelta(seconds=5)
SCAN_INTERVAL = timedelta(seconds=30)
SETTINGS_INTERVAL = timedelta(minutes=5)

# The router ended the login again at once: someone else may be using its page.
LOGIN_PAUSE = timedelta(minutes=1)

# A phone that sleeps can leave the Wi-Fi list for a moment.
CONSIDER_HOME = timedelta(minutes=3)
