"""Setup, entity ids, polling, availability, reauth, unload, diagnostics."""

from __future__ import annotations

import json
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.hrv_station.const import DOMAIN, SCAN_INTERVAL
from custom_components.hrv_station.diagnostics import (
    async_get_config_entry_diagnostics,
)
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .fake_station import DEVICE_ID, TOKEN, FakeStation

# The 15 ids of the MQTT version, plus running.
EXPECTED_IDS = {
    "select.hrv_station_control",
    "select.hrv_station_duty",
    "select.hrv_station_speed",
    "select.hrv_station_boost",
    "switch.hrv_station_off",
    "sensor.hrv_station_indoor_temperature",
    "sensor.hrv_station_indoor_humidity",
    "sensor.hrv_station_outdoor_temperature",
    "sensor.hrv_station_hrv_state",
    "sensor.hrv_station_hrv_reason",
    "sensor.hrv_station_peak",
    "sensor.hrv_station_schedule",
    "sensor.hrv_station_boost_left",
    "sensor.hrv_station_firmware",
    "sensor.hrv_station_last_command",
    "sensor.hrv_station_running",
}


async def test_setup_entity_ids_and_states(
    hass: HomeAssistant, setup_entry: MockConfigEntry
) -> None:
    """All 16 entities get the pinned ids and the /state values."""
    assert setup_entry.state is ConfigEntryState.LOADED
    ent_reg = er.async_get(hass)
    ids = {
        e.entity_id
        for e in er.async_entries_for_config_entry(ent_reg, setup_entry.entry_id)
    }
    assert ids == EXPECTED_IDS

    assert hass.states.get("select.hrv_station_speed").state == "2"
    assert hass.states.get("select.hrv_station_speed").attributes["options"] == [
        "1",
        "2",
        "3",
        "4",
        "Max",
    ]
    assert hass.states.get("select.hrv_station_duty").state == "Recirculate"
    assert hass.states.get("switch.hrv_station_off").state == "off"
    assert hass.states.get("sensor.hrv_station_indoor_temperature").state == "21.4"
    assert hass.states.get("sensor.hrv_station_outdoor_temperature").state == "-8.2"
    assert hass.states.get("sensor.hrv_station_hrv_state").state == "Recirculate"
    assert hass.states.get("sensor.hrv_station_hrv_reason").state == "Manual"
    assert hass.states.get("sensor.hrv_station_running").state == "recirc"
    assert hass.states.get("sensor.hrv_station_firmware").state == "4.6.0-elecrow"
    peak = hass.states.get("sensor.hrv_station_peak")
    assert peak.state == "none"
    assert peak.attributes["events"] == []
    assert peak.attributes["accept"] is True

    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, DEVICE_ID)})
    assert device.name == "HRV Station"
    assert device.model == "elecrow-s3"
    assert device.sw_version == "4.6.0-elecrow"


async def test_ids_with_french_ha(
    hass: HomeAssistant, paired_station: FakeStation, config_entry: MockConfigEntry
) -> None:
    """Entity ids stay English when HA runs in French."""
    hass.config.language = "fr"
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("select.hrv_station_speed") is not None
    assert hass.states.get("switch.hrv_station_off") is not None
    assert hass.states.get("sensor.hrv_station_hrv_reason") is not None


async def test_outdoor_null_is_unknown(
    hass: HomeAssistant, paired_station: FakeStation, config_entry: MockConfigEntry
) -> None:
    """outdoor_temp_c null -> unknown, not unavailable."""
    paired_station.state["outdoor_temp_c"] = None
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.hrv_station_outdoor_temperature").state == "unknown"


async def test_unavailable_after_one_failed_poll(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    paired_station: FakeStation,
    freezer: FrozenDateTimeFactory,
) -> None:
    """One failed poll -> unavailable; next good poll -> back."""
    paired_station.online = False
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("select.hrv_station_speed").state == STATE_UNAVAILABLE

    paired_station.online = True
    paired_station.state["speed"] = "3"
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("select.hrv_station_speed").state == "3"


async def test_single_503_is_retried(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    paired_station: FakeStation,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A single 503 on /state does not make the entities unavailable."""
    paired_station.busy_next = 1
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("select.hrv_station_speed").state == "2"


async def test_forget_starts_reauth(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    paired_station: FakeStation,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Forget on the station -> 401 -> a reauth flow; entities kept."""
    paired_station.token = None
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    assert er.async_get(hass).async_get("select.hrv_station_speed") is not None


async def test_firmware_update_updates_device(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    paired_station: FakeStation,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A new fw in /state updates the device's sw_version."""
    paired_station.state["fw"] = "4.6.1-elecrow"
    # async_get_device(identifiers=...) is deprecated in HA 2026.12
    # (removed in 2027.8): the integration must not call it.
    with patch.object(
        dr.DeviceRegistry,
        "async_get_device",
        side_effect=AssertionError("deprecated async_get_device called"),
    ):
        freezer.tick(SCAN_INTERVAL)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, DEVICE_ID)})
    assert device.sw_version == "4.6.1-elecrow"


async def test_wrong_device_at_host(
    hass: HomeAssistant, paired_station: FakeStation, config_entry: MockConfigEntry
) -> None:
    """Another station answering at the host -> setup error, no entities."""
    paired_station.device_id = "ffffff"
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR


async def test_station_offline_at_start(
    hass: HomeAssistant, paired_station: FakeStation, config_entry: MockConfigEntry
) -> None:
    """Station off when HA starts -> retry later."""
    paired_station.online = False
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    """Unload is clean; services stay registered."""
    assert await hass.config_entries.async_unload(setup_entry.entry_id)
    await hass.async_block_till_done()
    assert setup_entry.state is ConfigEntryState.NOT_LOADED
    assert hass.states.get("select.hrv_station_speed").state == STATE_UNAVAILABLE
    assert hass.services.has_service(DOMAIN, "set_peak")


async def test_diagnostics_redacts_token(
    hass: HomeAssistant, setup_entry: MockConfigEntry
) -> None:
    """The token never appears in diagnostics."""
    diag = await async_get_config_entry_diagnostics(hass, setup_entry)
    dumped = json.dumps(diag, default=str)
    assert TOKEN not in dumped
    assert diag["entry"]["data"]["token"] == "**REDACTED**"
    assert diag["state"]["speed"] == "2"
