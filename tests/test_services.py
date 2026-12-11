"""set_peak / cancel_peak services."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hrv_station.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

from .fake_station import FakeStation


def _future(hours: float) -> datetime:
    return (datetime.now(UTC) + timedelta(hours=hours)).replace(microsecond=0)


async def test_set_peak_with_offset(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """A -05:00 time is stored as the same instant; response has changed."""
    start = _future(24).astimezone(dt_util.get_time_zone("America/Toronto"))
    end = start + timedelta(hours=3)
    result = await hass.services.async_call(
        DOMAIN,
        "set_peak",
        {"start": start.isoformat(), "end": end.isoformat()},
        blocking=True,
        return_response=True,
    )
    assert result == {"changed": True}
    assert paired_station.peaks == [
        {"start": start.astimezone(UTC), "end": end.astimezone(UTC)}
    ]
    events = hass.states.get("sensor.hrv_station_peak").attributes["events"]
    assert events[0]["start"] == start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Same event again: accepted, not changed.
    result = await hass.services.async_call(
        DOMAIN,
        "set_peak",
        {"start": start.isoformat(), "end": end.isoformat()},
        blocking=True,
        return_response=True,
    )
    assert result == {"changed": False}


async def test_set_peak_naive_is_local_time(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """A time without an offset is HA's local time."""
    await hass.config.async_set_time_zone("America/Toronto")
    local = _future(24).astimezone(dt_util.get_time_zone("America/Toronto"))
    naive = local.replace(tzinfo=None)
    await hass.services.async_call(
        DOMAIN,
        "set_peak",
        {"start": naive.isoformat(), "end": (naive + timedelta(hours=1)).isoformat()},
        blocking=True,
    )
    assert paired_station.peaks[0]["start"] == local.astimezone(UTC)


async def test_set_peak_refused(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """Station rule -> ServiceValidationError with the reason."""
    start = _future(24)
    with pytest.raises(ServiceValidationError) as exc:
        await hass.services.async_call(
            DOMAIN,
            "set_peak",
            {
                "start": start.isoformat(),
                "end": (start + timedelta(hours=13)).isoformat(),
            },
            blocking=True,
        )
    assert exc.value.translation_placeholders["reason"] == "longer than 12 h"


async def test_set_peak_list_full(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """5th event -> 409 peak list full."""
    for n in range(4):
        start = _future(10 + n * 13)
        await hass.services.async_call(
            DOMAIN,
            "set_peak",
            {
                "start": start.isoformat(),
                "end": (start + timedelta(hours=1)).isoformat(),
            },
            blocking=True,
        )
    start = _future(80)
    with pytest.raises(ServiceValidationError) as exc:
        await hass.services.async_call(
            DOMAIN,
            "set_peak",
            {
                "start": start.isoformat(),
                "end": (start + timedelta(hours=1)).isoformat(),
            },
            blocking=True,
        )
    assert exc.value.translation_placeholders["reason"] == "peak list full"


async def test_peak_rate_limited(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """429 on a peak write -> HomeAssistantError with Retry-After."""
    paired_station.peak_writes_limited = True
    start = _future(24)
    with pytest.raises(HomeAssistantError) as exc:
        await hass.services.async_call(
            DOMAIN,
            "set_peak",
            {
                "start": start.isoformat(),
                "end": (start + timedelta(hours=1)).isoformat(),
            },
            blocking=True,
        )
    assert exc.value.translation_key == "peak_rate_limited"
    assert exc.value.translation_placeholders["retry_after"] == "12"


async def test_cancel_peak_by_instant(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """Cancel with the -05:00 form of a UTC-stored start; idempotent."""
    start = _future(24)
    paired_station.peaks.append({"start": start, "end": start + timedelta(hours=2)})
    local_start = start.astimezone(dt_util.get_time_zone("America/Toronto"))
    result = await hass.services.async_call(
        DOMAIN,
        "cancel_peak",
        {"start": local_start.isoformat()},
        blocking=True,
        return_response=True,
    )
    assert result == {"changed": True}
    assert paired_station.peaks == []
    result = await hass.services.async_call(
        DOMAIN,
        "cancel_peak",
        {"start": local_start.isoformat()},
        blocking=True,
        return_response=True,
    )
    assert result == {"changed": False}


async def test_service_without_loaded_station(
    hass: HomeAssistant, paired_station: FakeStation, config_entry: MockConfigEntry
) -> None:
    """Services exist once the integration is set up; no loaded entry -> error."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(config_entry.entry_id)
    start = _future(24)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "cancel_peak", {"start": start.isoformat()}, blocking=True
        )


async def test_service_wrong_entry_id(
    hass: HomeAssistant, setup_entry: MockConfigEntry
) -> None:
    """Unknown config_entry_id -> validation error."""
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "cancel_peak",
            {"config_entry_id": "nope", "start": _future(24).isoformat()},
            blocking=True,
        )
