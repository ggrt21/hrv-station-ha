"""Services: set_peak, cancel_peak."""

from __future__ import annotations

from datetime import datetime

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .api import BadRequestError, HrvStationError, RateLimitedError, RefusedError
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_END,
    ATTR_START,
    DOMAIN,
    KIND_HRV,
    SERVICE_CANCEL_PEAK,
    SERVICE_SET_PEAK,
)
from .coordinator import HrvStationConfigEntry
from .entity import to_ha_error

SET_PEAK_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_START): cv.datetime,
        vol.Required(ATTR_END): cv.datetime,
    }
)
CANCEL_PEAK_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_START): cv.datetime,
    }
)


def _aware(value: datetime) -> datetime:
    """A time without an offset is taken as Home Assistant's local time."""
    if value.tzinfo is None:
        return value.replace(tzinfo=dt_util.get_default_time_zone())
    return value


def _is_hrv(entry: HrvStationConfigEntry) -> bool:
    """Peak events exist on the HRV Station only, not on an energy monitor."""
    return entry.runtime_data.kind == KIND_HRV


def _get_entry(hass: HomeAssistant, call: ServiceCall) -> HrvStationConfigEntry:
    entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
    if entry_id:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="entry_not_found"
            )
        if entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="entry_not_loaded"
            )
        if not _is_hrv(entry):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="entry_not_hrv"
            )
        return entry
    # An energy monitor next to the station must not make config_entry_id
    # required: only HRV Stations count.
    loaded = [e for e in hass.config_entries.async_loaded_entries(DOMAIN) if _is_hrv(e)]
    if not loaded:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="entry_not_loaded"
        )
    if len(loaded) > 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="entry_required"
        )
    return loaded[0]


def _to_service_error(
    entry: HrvStationConfigEntry, err: HrvStationError
) -> HomeAssistantError:
    """Station rule refusals and bad input are the caller's to fix."""
    if isinstance(err, RefusedError | BadRequestError):
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="refused",
            translation_placeholders={"reason": err.reason},
        )
    if isinstance(err, RateLimitedError):
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="peak_rate_limited",
            translation_placeholders={"retry_after": str(err.retry_after or 12)},
        )
    return to_ha_error(entry.runtime_data, err)


async def _async_set_peak(call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(call.hass, call)
    start = _aware(call.data[ATTR_START])
    end = _aware(call.data[ATTR_END])
    coordinator = entry.runtime_data
    try:
        changed = await coordinator.api.set_peak(start, end)
    except HrvStationError as err:
        raise _to_service_error(entry, err) from err
    coordinator.request_peaks_refresh()
    await coordinator.async_refresh()
    return {"changed": changed} if call.return_response else None


async def _async_cancel_peak(call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(call.hass, call)
    start = _aware(call.data[ATTR_START])
    coordinator = entry.runtime_data
    try:
        changed = await coordinator.api.cancel_peak(start)
    except HrvStationError as err:
        raise _to_service_error(entry, err) from err
    coordinator.request_peaks_refresh()
    await coordinator.async_refresh()
    return {"changed": changed} if call.return_response else None


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration's services."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_PEAK,
        _async_set_peak,
        schema=SET_PEAK_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CANCEL_PEAK,
        _async_cancel_peak,
        schema=CANCEL_PEAK_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
