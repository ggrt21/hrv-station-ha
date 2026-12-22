"""Switch: unit Off (on = the unit is off, as in the MQTT version)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN, SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HrvStationConfigEntry, HrvStationCoordinator
from .entity import HrvStationEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HrvStationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Off switch."""
    async_add_entities([HrvStationOffSwitch(entry.runtime_data)])


class HrvStationOffSwitch(HrvStationEntity, SwitchEntity):
    """ON stops the unit; OFF restarts it at the kept speed."""

    def __init__(self, coordinator: HrvStationCoordinator) -> None:
        super().__init__(coordinator, SWITCH_DOMAIN, "off", "off")

    @property
    def is_on(self) -> bool | None:
        """True when the unit is off.

        The station's ``off`` is the stored Manual Off: it stays true when Auto
        is picked afterwards, while Auto runs the unit. So it only counts
        outside Auto.
        """
        value = self._state.get("off")
        if value is None:
            return None
        return bool(value) and self._state.get("control") != "Auto"

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Stop the unit."""
        await self._async_send("off", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Restart the unit at the kept speed."""
        await self._async_send("off", False)
