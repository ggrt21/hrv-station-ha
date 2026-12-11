"""Fixtures for the HRV Station tests."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.hrv_station.const import CONF_TOKEN, DOMAIN
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .fake_station import DEVICE_ID, HOST, TOKEN, FakeStation


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    return


@pytest.fixture(autouse=True)
def no_busy_wait():
    """Skip the 1 s wait before retrying a 503."""
    with patch("custom_components.hrv_station.api.BUSY_RETRY_DELAY", 0):
        yield


@pytest.fixture
def station(aioclient_mock: AiohttpClientMocker) -> FakeStation:
    """A fake station, not paired yet."""
    return FakeStation(aioclient_mock)


@pytest.fixture
def paired_station(station: FakeStation) -> FakeStation:
    """A fake station paired with the entry below."""
    return station.paired()


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A config entry for the paired station."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="HRV Station",
        unique_id=DEVICE_ID,
        data={CONF_HOST: HOST, CONF_TOKEN: TOKEN},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_entry(
    hass: HomeAssistant, paired_station: FakeStation, config_entry: MockConfigEntry
) -> MockConfigEntry:
    """The integration loaded against the paired fake station."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
