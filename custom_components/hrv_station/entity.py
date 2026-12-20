"""Base entity for the HRV Station."""

from __future__ import annotations

from typing import Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import (
    AuthError,
    BadRequestError,
    BusyError,
    CannotConnect,
    HrvStationError,
    RateLimitedError,
    RefusedError,
)
from .const import DEVICE_NAMES, DOMAIN, ENTITY_ID_PREFIX
from .coordinator import HrvStationCoordinator

# Refusals by the station's rules and the 2 s command limit.
_USER_ERRORS = frozenset({"refused", "rate_limited"})


class HrvStationEntity(CoordinatorEntity[HrvStationCoordinator]):
    """One value of a device (HRV Station or energy monitor).

    ``object_id`` pins the entity id at first registration
    (e.g. select.hrv_station_speed), so dashboards, helpers and automations
    written for the MQTT version keep working, whatever HA's language or the
    device's name. The energy monitor's ids are sensor.energy_monitor_<key>
    (HA adds _2 for a second monitor). A user rename in the registry still
    wins afterwards.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: HrvStationCoordinator,
        platform: str,
        key: str,
        object_id: str,
    ) -> None:
        super().__init__(coordinator)
        device_id = coordinator.config_entry.unique_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{device_id}_{key}"
        kind = coordinator.kind
        self.entity_id = f"{platform}.{ENTITY_ID_PREFIX[kind]}_{object_id}"
        info = coordinator.info
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(device_id))},
            name=DEVICE_NAMES[kind],
            model=info.get("model"),
            sw_version=coordinator.data.state.get("fw") or info.get("fw"),
            serial_number=str(device_id),
        )

    @property
    def _state(self) -> dict[str, Any]:
        return self.coordinator.data.state

    async def _async_send(self, cmd: str, value: Any) -> None:
        """Send one command; refresh /state on success, raise a toast on error.

        A refusal (409) also refreshes /state first, so last_command shows it
        by the time the toast appears.
        """
        try:
            await self.coordinator.api.command(cmd, value)
        except HrvStationError as err:
            if isinstance(err, RefusedError):
                await self.coordinator.async_refresh()
            raise to_ha_error(self.coordinator, err) from err
        await self.coordinator.async_refresh()


def to_ha_error(
    coordinator: HrvStationCoordinator, err: HrvStationError
) -> HomeAssistantError:
    """Map a station error to a translated Home Assistant error."""
    placeholders = {"reason": err.reason}
    if isinstance(err, AuthError):
        coordinator.config_entry.async_start_reauth(coordinator.hass)
        key = "not_paired"
    elif isinstance(err, RefusedError):
        key = "refused"
    elif isinstance(err, RateLimitedError):
        key = "rate_limited"
        placeholders["retry_after"] = str(err.retry_after or 2)
    elif isinstance(err, BusyError):
        key = "busy"
    elif isinstance(err, BadRequestError):
        key = "bad_request"
    elif isinstance(err, CannotConnect):
        key = "cannot_connect"
    else:  # pragma: no cover - every subclass is listed above
        key = "cannot_connect"
    if key in _USER_ERRORS:
        # The station is fine; the user asked for something it won't do now.
        # ServiceValidationError: toast only, no ERROR line in the HA log.
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders=placeholders,
        )
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )
