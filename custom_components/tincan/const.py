"""Constants for the Tin Can integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "tincan"
MANUFACTURER: Final = "Tin Can (Far Homes Inc.)"

API_BASE_URL: Final = "https://api.tincan.com"
AUTH_BASE_URL: Final = "https://api.tincan.com/identity"

# The Tin Can cloud identifies clients by the companion app's version/platform.
APP_VERSION: Final = "3.1.6"
APP_PLATFORM: Final = "android"

REQUEST_TIMEOUT: Final = 20
# Refresh the access token this many seconds before it expires (lifetime is 1 h).
TOKEN_REFRESH_MARGIN: Final = 120

CONF_DEVICE_ID: Final = "device_id"
CONF_SUBSCRIPTION_ID: Final = "subscription_id"
CONF_TOKEN: Final = "token"
CONF_TOKEN_EXPIRES: Final = "token_expires"
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_REFRESH_TOKEN_EXPIRES: Final = "refresh_token_expires"

CONF_CDR_SCAN_INTERVAL: Final = "cdr_scan_interval"
CONF_STATUS_SCAN_INTERVAL: Final = "status_scan_interval"

DEFAULT_CDR_SCAN_INTERVAL: Final = 15
MIN_CDR_SCAN_INTERVAL: Final = 2
MAX_CDR_SCAN_INTERVAL: Final = 300
DEFAULT_STATUS_SCAN_INTERVAL: Final = 120
MIN_STATUS_SCAN_INTERVAL: Final = 30
MAX_STATUS_SCAN_INTERVAL: Final = 3600

DEFAULT_CDR_INTERVAL: Final = timedelta(seconds=DEFAULT_CDR_SCAN_INTERVAL)
DEFAULT_STATUS_INTERVAL: Final = timedelta(seconds=DEFAULT_STATUS_SCAN_INTERVAL)

CDR_PAGE_LIMIT: Final = 25

EVENT_TINCAN_CALL: Final = "tincan_call"
EVENT_TINCAN_INCOMING_CALL: Final = "tincan_incoming_call"
EVENT_TINCAN_OUTGOING_CALL: Final = "tincan_outgoing_call"

SERVICE_SET_QUIET_MODE: Final = "set_quiet_mode"
SERVICE_APPROVE_CONTACT: Final = "approve_contact"
SERVICE_DENY_CONTACT: Final = "deny_contact"
SERVICE_REFRESH: Final = "refresh"

ATTR_ENABLED: Final = "enabled"
ATTR_DURATION: Final = "duration"
ATTR_UNTIL: Final = "until"
ATTR_CONTACT_ID: Final = "contact_id"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"

DIRECTION_INCOMING: Final = "incoming"
DIRECTION_OUTGOING: Final = "outgoing"

STATUS_MISSED: Final = "missed"
STATUS_VOICEMAIL: Final = "voicemail"

CONTACT_STATUS_PENDING: Final = "pending"
