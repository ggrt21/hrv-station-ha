"""Selects: control, duty, speed, boost."""

from __future__ import annotations

from homeassistant.components.persistent_notification import async_create
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN, SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.translation import async_get_translations

from .const import DEVICE_NAME, DOMAIN
from .coordinator import HrvStationConfigEntry, HrvStationCoordinator
from .entity import HrvStationEntity

PARALLEL_UPDATES = 1

# key = state field = command name = option list name
SELECT_KEYS = ("control", "duty", "speed", "boost")
# Commands the station accepts while Off, turning the unit back on.
RESTART_KEYS = ("speed", "duty")
_FALLBACK = {
    "speed": "HRV Station was Off - changing the speed turned it back on.",
    "duty": "HRV Station was Off - changing the duty turned it back on.",
}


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
        """Send the command with the option string as value.

        Speed and duty while the unit is Off are accepted and turn it back on
        (station rule, same as its screen). Say so with a notification.
        """
        was_off = self._key in RESTART_KEYS and self._state.get("off") is True
        await self._async_send(self._key, option)
        if was_off:
            await self._async_notify_turned_on()

    async def _async_notify_turned_on(self) -> None:
        """Persistent notification in HA's language; one per station, replaced."""
        hass = self.hass
        translations = await async_get_translations(
            hass, hass.config.language, "exceptions", {DOMAIN}
        )
        key = f"component.{DOMAIN}.exceptions.turned_on_{self._key}.message"
        async_create(
            hass,
            translations.get(key, _FALLBACK[self._key]),
            title=DEVICE_NAME,
            notification_id=f"{DOMAIN}_{self.coordinator.config_entry.entry_id}_turned_on",
        )
