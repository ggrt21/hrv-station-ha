"""HRV Station: local link to the station, no broker."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import HrvStationApi
from .const import CONF_TOKEN, DOMAIN, KIND_ENERGY, KIND_HRV
from .coordinator import HrvStationConfigEntry, HrvStationCoordinator
from .services import async_setup_services

PLATFORMS_BY_KIND: dict[str, list[Platform]] = {
    KIND_HRV: [Platform.SELECT, Platform.SENSOR, Platform.SWITCH],
    KIND_ENERGY: [Platform.SENSOR],
}

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services once, for every station."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HrvStationConfigEntry) -> bool:
    """Set up one device (HRV Station or energy monitor)."""
    api = HrvStationApi(
        async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_TOKEN]
    )
    coordinator = HrvStationCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    @callback
    def _update_firmware() -> None:
        """Keep the device's firmware version current after a station update."""
        fw = coordinator.data.state.get("fw") if coordinator.data else None
        if not fw:
            return
        registry = dr.async_get(hass)
        # Not async_get_device(identifiers=...): deprecated in HA 2026.12,
        # removed in 2027.8. The entry owns exactly this one device.
        identifier = (DOMAIN, str(entry.unique_id))
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            if identifier in device.identifiers and device.sw_version != fw:
                registry.async_update_device(device.id, sw_version=fw)

    entry.async_on_unload(coordinator.async_add_listener(_update_firmware))

    await hass.config_entries.async_forward_entry_setups(
        entry, PLATFORMS_BY_KIND[coordinator.kind]
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HrvStationConfigEntry) -> bool:
    """Unload one device."""
    return await hass.config_entries.async_unload_platforms(
        entry, PLATFORMS_BY_KIND[entry.runtime_data.kind]
    )
