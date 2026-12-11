"""Diagnostics. The token never leaves the config entry."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_TOKEN
from .coordinator import HrvStationConfigEntry

TO_REDACT = {CONF_TOKEN}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HrvStationConfigEntry
) -> dict[str, Any]:
    """Return the entry (token redacted), station info, state and peaks."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "info": coordinator.info,
        "last_update_success": coordinator.last_update_success,
        "state": data.state if data else None,
        "peaks": data.peaks if data else None,
    }
