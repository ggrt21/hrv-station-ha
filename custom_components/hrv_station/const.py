"""Constants for the HRV Station integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "hrv_station"

CONF_TOKEN: Final = "token"

# Major version of the station's local API this integration speaks.
API_VERSION: Final = 1

SCAN_INTERVAL: Final = timedelta(seconds=10)
# /peaks is read every Nth poll (60 s) and right after each peak write.
PEAKS_EVERY_N_POLLS: Final = 6

REQUEST_TIMEOUT: Final = 5  # seconds, reads and pairing
# Writes (/command, POST/DELETE /peaks): the station can take up to ~7 s
# (2 s for the main loop to pick it up + its 5 s watchdog), then answers.
WRITE_TIMEOUT: Final = 10  # seconds
BUSY_RETRY_DELAY: Final = 1.0  # seconds, one retry after a 503

DEVICE_NAME: Final = "HRV Station"

# Device kind, from /info and the mDNS TXT record "kind". A device that does
# not send it is the HRV Station (fw 4.x).
CONF_KIND: Final = "kind"
KIND_HRV: Final = "hrv"
KIND_ENERGY: Final = "energy"
KINDS: Final = (KIND_HRV, KIND_ENERGY)
DEVICE_NAMES: Final = {KIND_HRV: DEVICE_NAME, KIND_ENERGY: "Energy Monitor"}
# Entity ids are pinned as <platform>.<prefix>_<object_id>.
ENTITY_ID_PREFIX: Final = {KIND_HRV: "hrv_station", KIND_ENERGY: "energy_monitor"}


def kind_of(value: object) -> str:
    """Kind sent by a device; missing or empty = the HRV Station."""
    return str(value) if value else KIND_HRV


SERVICE_SET_PEAK: Final = "set_peak"
SERVICE_CANCEL_PEAK: Final = "cancel_peak"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_START: Final = "start"
ATTR_END: Final = "end"

# fw 4.6.3+ adds "defrost". A value this version does not know shows as
# unknown (logged once), never as an error.
RUNNING_OPTIONS: Final = ["off", "stopped", "exchange", "recirc", "max", "defrost"]
