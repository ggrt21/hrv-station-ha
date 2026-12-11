"""Selects: control, duty, speed, boost."""

from __future__ import annotations

from homeassistant.components.select import DOMAIN as SELECT_DOMAIN, SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HrvStationConfigEntry, HrvStationCoordinator
from .entity import HrvStationEntity

PARALLEL_UPDATES = 1

# key = state field = command name = option list name
SELECT_KEYS = ("control", "duty", "speed", "boost")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HrvStationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the selects."""
    coordinator = entry.runtime_data
    async_add_entities(HrvStationSelect(coordinator, key) for key in SELECT_KEYS)


class HrvStationSelect(HrvStationEntity, SelectEntity):
    """A station setting whose options come from /state."""

    def __init__(self, coordinator: HrvStationCoordinator, key: str) -> None:
        super().__init__(coordinator, SELECT_DOMAIN, key, key)
        self._key = key

    @property
    def options(self) -> list[str]:
        """Options as the station lists them."""
        opts = self._state.get("options", {}).get(self._key)
        return [str(o) for o in opts] if isinstance(opts, list) else []

    @property
    def current_option(self) -> str | None:
        """Current value, if the station lists it."""
        value = self._state.get(self._key)
        if value is None:
            return None
        value = str(value)
        return value if value in self.options else None

    async def async_select_option(self, option: str) -> None:
        """Send the command with the option string as value."""
        await self._async_send(self._key, option)
