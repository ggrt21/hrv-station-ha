"""Energy monitor (kind "energy"): pairing, sensors, and no effect on the station."""

from __future__ import annotations

from datetime import timedelta
from ipaddress import ip_address

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.hrv_station.const import (
    CONF_KIND,
    CONF_TOKEN,
    DOMAIN,
    SCAN_INTERVAL,
)
from homeassistant.config_entries import SOURCE_USER, SOURCE_ZEROCONF, ConfigEntryState
from homeassistant.const import CONF_HOST, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.util import dt as dt_util

from .fake_station import (
    CODE,
    ENERGY_HOST,
    ENERGY_ID,
    TOKEN,
    FakeEnergyNode,
    FakeStation,
)

ENERGY_IDS = {
    "sensor.energy_monitor_voltage": ("241.3", "V"),
    "sensor.energy_monitor_current": ("12.456", "A"),
    "sensor.energy_monitor_power": ("2987.4", "W"),
    "sensor.energy_monitor_energy": ("1234.567", "kWh"),
    "sensor.energy_monitor_frequency": ("60.0", "Hz"),
    "sensor.energy_monitor_power_factor": ("0.99", None),
    "sensor.energy_monitor_wifi_signal": ("-61", "dBm"),
    "sensor.energy_monitor_firmware": ("1.0.0", None),
}
METER_IDS = [i for i in ENERGY_IDS if not i.endswith(("wifi_signal", "firmware"))]


def _discovery(kind: str | None = "energy") -> ZeroconfServiceInfo:
    props = {"id": ENERGY_ID, "api": "1", "fw": "1.0.0", "paired": "0"}
    if kind is not None:
        props["kind"] = kind
    return ZeroconfServiceInfo(
        ip_address=ip_address(ENERGY_HOST),
        ip_addresses=[ip_address(ENERGY_HOST)],
        hostname=f"energy-{ENERGY_ID}.local.",
        name=f"Energy Monitor {ENERGY_ID}._hrvstation._tcp.local.",
        port=80,
        type="_hrvstation._tcp.local.",
        properties=props,
    )


@pytest.fixture
def node(aioclient_mock: AiohttpClientMocker) -> FakeEnergyNode:
    """A fake energy monitor, not paired yet."""
    return FakeEnergyNode(aioclient_mock)


@pytest.fixture
def energy_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A config entry for the paired energy monitor."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Energy Monitor",
        unique_id=ENERGY_ID,
        data={CONF_HOST: ENERGY_HOST, CONF_TOKEN: TOKEN, CONF_KIND: "energy"},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_energy(
    hass: HomeAssistant, node: FakeEnergyNode, energy_entry: MockConfigEntry
) -> MockConfigEntry:
    """The energy monitor loaded."""
    node.paired()
    assert await hass.config_entries.async_setup(energy_entry.entry_id)
    await hass.async_block_till_done()
    return energy_entry


# --- config flow ---------------------------------------------------------


async def test_zeroconf_energy_pair(hass: HomeAssistant, node: FakeEnergyNode) -> None:
    """Discovered card names the monitor; the entry keeps kind energy."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery()
    )
    assert result["step_id"] == "zeroconf_confirm"
    assert result["description_placeholders"]["name"] == f"Energy Monitor {ENERGY_ID}"
    flow = hass.config_entries.flow.async_get(result["flow_id"])
    assert flow["context"]["title_placeholders"] == {
        "name": f"Energy Monitor {ENERGY_ID}"
    }
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "pair"
    assert node.code_on_screen
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Energy Monitor"
    assert result["data"] == {
        CONF_HOST: ENERGY_HOST,
        CONF_TOKEN: TOKEN,
        CONF_KIND: "energy",
    }
    assert result["result"].unique_id == ENERGY_ID
    await hass.async_block_till_done()
    assert result["result"].state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.energy_monitor_power").state == "2987.4"


async def test_manual_energy_pair(hass: HomeAssistant, node: FakeEnergyNode) -> None:
    """Add by IP: kind comes from /info."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: ENERGY_HOST}
    )
    assert result["step_id"] == "pair"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Energy Monitor"
    assert result["data"][CONF_KIND] == "energy"
    await hass.async_block_till_done()


async def test_zeroconf_unknown_kind(hass: HomeAssistant, node: FakeEnergyNode) -> None:
    """A kind this version does not know: abort, nothing shown on the device."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery("pool")
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unsupported_kind"
    assert result["description_placeholders"] == {"kind": "pool"}
    assert not node.code_on_screen


async def test_manual_unknown_kind(hass: HomeAssistant, node: FakeEnergyNode) -> None:
    """Same refusal when the kind comes from /info."""
    node.kind = "pool"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: ENERGY_HOST}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unsupported_kind"
    assert not node.code_on_screen


async def test_energy_reauth(
    hass: HomeAssistant, setup_energy: MockConfigEntry, node: FakeEnergyNode
) -> None:
    """Forget on the monitor -> reauth -> re-paired, kind kept."""
    node.token = None
    flow = await setup_energy.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    assert result["step_id"] == "pair"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert setup_energy.data[CONF_KIND] == "energy"


# --- entities ------------------------------------------------------------


async def test_energy_entities(
    hass: HomeAssistant, setup_energy: MockConfigEntry
) -> None:
    """Six measurements + 2 diagnostics, right ids, units and classes."""
    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, setup_energy.entry_id)
    assert {e.entity_id for e in entries} == set(ENERGY_IDS)
    for entity_id, (state, unit) in ENERGY_IDS.items():
        st = hass.states.get(entity_id)
        assert st.state == state, entity_id
        assert st.attributes.get("unit_of_measurement") == unit, entity_id
    energy = hass.states.get("sensor.energy_monitor_energy")
    assert energy.attributes["device_class"] == "energy"
    assert energy.attributes["state_class"] == "total_increasing"
    power = hass.states.get("sensor.energy_monitor_power")
    assert power.attributes["device_class"] == "power"
    assert power.attributes["state_class"] == "measurement"
    assert registry.async_get("sensor.energy_monitor_energy").unique_id == (
        f"{ENERGY_ID}_energy"
    )
    assert (
        registry.async_get("sensor.energy_monitor_wifi_signal").entity_category
        == "diagnostic"
    )


async def test_energy_device(
    hass: HomeAssistant, setup_energy: MockConfigEntry
) -> None:
    """Device named Energy Monitor, model and firmware from the monitor."""
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, ENERGY_ID)})
    assert device.name == "Energy Monitor"
    assert device.model == "esp32-pzem004t"
    assert device.sw_version == "1.0.0"


async def test_energy_no_peaks_no_commands(
    hass: HomeAssistant,
    setup_energy: MockConfigEntry,
    node: FakeEnergyNode,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Only /info and /state are read, over several polls."""
    for _ in range(7):
        freezer.tick(SCAN_INTERVAL)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert set(node.paths) == {"/info", "/state"}
    assert node.paths.count("/state") >= 7


async def test_meter_lost(
    hass: HomeAssistant,
    setup_energy: MockConfigEntry,
    node: FakeEnergyNode,
    freezer: FrozenDateTimeFactory,
) -> None:
    """pzem_ok false: measurements unavailable, Wi-Fi and firmware stay."""
    node.meter_lost()
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    for entity_id in METER_IDS:
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE, entity_id
    assert hass.states.get("sensor.energy_monitor_wifi_signal").state == "-61"
    assert hass.states.get("sensor.energy_monitor_firmware").state == "1.0.0"
    # Meter back: values back on the next poll.
    from .fake_station import energy_state

    node.state = energy_state()
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.energy_monitor_power").state == "2987.4"


async def test_monitor_offline(
    hass: HomeAssistant,
    setup_energy: MockConfigEntry,
    node: FakeEnergyNode,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Monitor unreachable: every entity unavailable after one failed poll."""
    node.online = False
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    for entity_id in ENERGY_IDS:
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE, entity_id


async def test_wrong_kind_at_host(
    hass: HomeAssistant, node: FakeEnergyNode, energy_entry: MockConfigEntry
) -> None:
    """The host now answers as another kind of device: setup error, no entities."""
    node.paired()
    node.kind = None  # answers like an HRV Station with the same id
    assert not await hass.config_entries.async_setup(energy_entry.entry_id)
    assert energy_entry.state is ConfigEntryState.SETUP_ERROR


async def test_energy_unload(
    hass: HomeAssistant, setup_energy: MockConfigEntry
) -> None:
    """Unload removes the monitor's entities cleanly."""
    assert await hass.config_entries.async_unload(setup_energy.entry_id)
    await hass.async_block_till_done()
    assert setup_energy.state is ConfigEntryState.NOT_LOADED
    assert hass.states.get("sensor.energy_monitor_power").state == STATE_UNAVAILABLE


# --- next to the HRV Station --------------------------------------------


async def test_station_and_monitor_together(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    paired_station: FakeStation,
    setup_energy: MockConfigEntry,
) -> None:
    """Station keeps its 16 ids; set_peak needs no config_entry_id."""
    registry = er.async_get(hass)
    station_ids = {
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, setup_entry.entry_id)
    }
    assert len(station_ids) == 16
    assert all(".hrv_station_" in i for i in station_ids)
    start = dt_util.utcnow().replace(microsecond=0) + timedelta(hours=1)
    response = await hass.services.async_call(
        DOMAIN,
        "set_peak",
        {"start": start.isoformat(), "end": (start + timedelta(hours=2)).isoformat()},
        blocking=True,
        return_response=True,
    )
    assert response == {"changed": True}
    assert len(paired_station.peaks) == 1


async def test_peak_service_on_monitor(
    hass: HomeAssistant, setup_energy: MockConfigEntry
) -> None:
    """set_peak aimed at the energy monitor: clear refusal."""
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            "set_peak",
            {
                "config_entry_id": setup_energy.entry_id,
                "start": "2030-01-15T11:00:00Z",
                "end": "2030-01-15T13:00:00Z",
            },
            blocking=True,
        )
    assert err.value.translation_key == "entry_not_hrv"


async def test_peak_service_only_monitor(
    hass: HomeAssistant, setup_energy: MockConfigEntry
) -> None:
    """Only a monitor loaded: set_peak says no HRV Station is loaded."""
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            "set_peak",
            {"start": "2030-01-15T11:00:00Z", "end": "2030-01-15T13:00:00Z"},
            blocking=True,
        )
    assert err.value.translation_key == "entry_not_loaded"
