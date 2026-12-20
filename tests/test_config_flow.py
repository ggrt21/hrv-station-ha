"""Config flow: discovery, manual host, pairing errors, reauth, reconfigure."""

from __future__ import annotations

from ipaddress import ip_address

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.hrv_station.const import CONF_KIND, CONF_TOKEN, DOMAIN
from homeassistant.config_entries import SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .fake_station import CODE, DEVICE_ID, HOST, TOKEN, FakeStation


def _discovery(
    host: str = HOST, api: str = "1", paired: str = "0"
) -> ZeroconfServiceInfo:
    return ZeroconfServiceInfo(
        ip_address=ip_address(host),
        ip_addresses=[ip_address(host)],
        hostname=f"hrvstation-{DEVICE_ID}.local.",
        name=f"HRV Station {DEVICE_ID}._hrvstation._tcp.local.",
        port=80,
        type="_hrvstation._tcp.local.",
        properties={
            "id": DEVICE_ID,
            "api": api,
            "fw": "4.6.0-elecrow",
            "paired": paired,
        },
    )


async def _start_zeroconf(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"
    return await hass.config_entries.flow.async_configure(result["flow_id"], {})


async def test_zeroconf_pair_success(hass: HomeAssistant, station: FakeStation) -> None:
    """Discovered card -> code on screen -> right code -> entry with token."""
    result = await _start_zeroconf(hass)
    assert result["step_id"] == "pair"
    assert station.code_on_screen
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "HRV Station"
    assert result["data"] == {CONF_HOST: HOST, CONF_TOKEN: TOKEN, CONF_KIND: "hrv"}
    assert result["result"].unique_id == DEVICE_ID
    await hass.async_block_till_done()
    assert hass.states.get("select.hrv_station_speed").state == "2"


async def test_wrong_code_then_right(hass: HomeAssistant, station: FakeStation) -> None:
    """401 shows tries left; the right code still works."""
    result = await _start_zeroconf(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": "000000"}
    )
    assert result["errors"] == {"base": "wrong_code"}
    assert result["description_placeholders"]["reason"] == "wrong code (4 tries left)"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_bad_code_format_not_sent(
    hass: HomeAssistant, station: FakeStation, aioclient_mock: AiohttpClientMocker
) -> None:
    """A code that is not 6 digits never reaches the station."""
    result = await _start_zeroconf(hass)
    calls = aioclient_mock.call_count
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": "12a4"}
    )
    assert result["errors"] == {"base": "invalid_code_format"}
    assert aioclient_mock.call_count == calls


async def test_five_wrong_codes_lock(hass: HomeAssistant, station: FakeStation) -> None:
    """5th wrong code -> locked with Retry-After."""
    result = await _start_zeroconf(hass)
    for _ in range(5):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "000000"}
        )
    assert result["errors"] == {"base": "locked"}
    assert result["description_placeholders"]["retry_after"] == "300"


async def test_expired_code_restarts(hass: HomeAssistant, station: FakeStation) -> None:
    """409 no code on screen -> a new code is shown, user told so."""
    result = await _start_zeroconf(hass)
    station.code_on_screen = False  # expired on the station
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": CODE}
    )
    assert result["errors"] == {"base": "code_expired"}
    assert station.code_on_screen
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_paired(hass: HomeAssistant, station: FakeStation) -> None:
    """Station paired elsewhere -> error on the confirm step."""
    station.token = "other"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery(paired="1")
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "zeroconf_confirm"
    assert result["errors"] == {"base": "already_paired"}


async def test_unsupported_api(hass: HomeAssistant, station: FakeStation) -> None:
    """TXT api=2 -> abort with a clear reason."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery(api="2")
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unsupported_api"


async def test_zeroconf_updates_host(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """New DHCP address -> same entry, new host, no duplicate."""
    FakeStation(aioclient_mock).paired()
    FakeStation(aioclient_mock, host="192.168.1.50").paired()
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DEVICE_ID, data={CONF_HOST: HOST, CONF_TOKEN: TOKEN}
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_discovery(host="192.168.1.50"),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "192.168.1.50"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_manual_host(hass: HomeAssistant, station: FakeStation) -> None:
    """mDNS blocked: add by IP, then pair."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST}
    )
    assert result["step_id"] == "pair"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == DEVICE_ID


async def test_manual_host_unreachable(
    hass: HomeAssistant, station: FakeStation
) -> None:
    """Unreachable host -> cannot_connect, form kept."""
    station.online = False
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST}
    )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_reauth(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """Forget on the station -> re-pair -> new token, same entry and entities."""
    paired_station.token = None  # Forget Home Assistant
    result = await setup_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "pair"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert setup_entry.data[CONF_TOKEN] == TOKEN
    await hass.async_block_till_done()
    assert hass.states.get("select.hrv_station_speed").state == "2"


async def test_reconfigure_wrong_device(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Reconfigure to an address where another station answers -> abort."""
    other = FakeStation(aioclient_mock, host="192.168.1.60")
    other.device_id = "aaaaaa"
    result = await setup_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "192.168.1.60"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"


async def test_reconfigure_ok(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Reconfigure to the station's new address."""
    FakeStation(aioclient_mock, host="192.168.1.61").paired()
    result = await setup_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "192.168.1.61"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert setup_entry.data[CONF_HOST] == "192.168.1.61"


async def test_manual_host_while_discovered(
    hass: HomeAssistant, station: FakeStation
) -> None:
    """Discovered card open -> IP form still pairs, and the card goes away."""
    discovered = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery()
    )
    assert discovered["step_id"] == "zeroconf_confirm"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST}
    )
    assert result["step_id"] == "pair"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
