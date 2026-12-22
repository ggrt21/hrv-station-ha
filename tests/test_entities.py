"""Commands from selects and the Off switch, and their errors."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hrv_station.const import DOMAIN
from homeassistant.components import persistent_notification
from homeassistant.components.select import ATTR_OPTION, SERVICE_SELECT_OPTION
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_OFF, SERVICE_TURN_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .fake_station import FakeStation


async def _select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    await hass.services.async_call(
        "select",
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
        blocking=True,
    )


async def test_select_sends_command_and_refreshes(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """Speed 3 -> one command, state follows at once."""
    await _select(hass, "select.hrv_station_speed", "3")
    assert paired_station.commands == [("speed", "3")]
    assert hass.states.get("select.hrv_station_speed").state == "3"
    assert (
        hass.states.get("sensor.hrv_station_last_command").state == "speed 3: accepted"
    )


async def test_every_select(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """Duty, boost and control send their option strings."""
    await _select(hass, "select.hrv_station_duty", "Duty 5")
    await _select(hass, "select.hrv_station_boost", "15 min")
    await _select(hass, "select.hrv_station_control", "Auto")
    assert paired_station.commands == [
        ("duty", "Duty 5"),
        ("boost", "15 min"),
        ("control", "Auto"),
    ]
    assert hass.states.get("select.hrv_station_boost").state == "15 min"


async def test_refused_shows_reason(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """409 -> ServiceValidationError (toast, no ERROR log), reason, state unchanged."""
    paired_station.state["control"] = "Auto"
    with pytest.raises(ServiceValidationError) as exc:
        await _select(hass, "select.hrv_station_speed", "3")
    assert exc.value.translation_key == "refused"
    assert exc.value.translation_placeholders["reason"] == (
        "Auto is selected (Manual required)"
    )
    assert "Auto is selected (Manual required)" in str(exc.value)
    assert hass.states.get("select.hrv_station_speed").state == "2"


async def test_rate_limited(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """429 -> error, no retry (contract: toast only)."""
    paired_station.rate_limit_next_command = True
    with pytest.raises(ServiceValidationError) as exc:
        await _select(hass, "select.hrv_station_speed", "3")
    assert exc.value.translation_key == "rate_limited"
    assert paired_station.commands == []


async def test_busy_command_retried_once(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """503 (not taken) -> one retry, then it runs."""
    paired_station.busy_next = 1
    await _select(hass, "select.hrv_station_speed", "4")
    assert paired_station.commands == [("speed", "4")]


async def test_busy_twice_fails(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """503 twice -> busy error."""
    paired_station.busy_next = 2
    with pytest.raises(HomeAssistantError) as exc:
        await _select(hass, "select.hrv_station_speed", "4")
    assert exc.value.translation_key == "busy"
    # A station fault, not a user error: stays a logged HomeAssistantError.
    assert not isinstance(exc.value, ServiceValidationError)


async def test_command_401_starts_reauth(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """401 on a command -> error + reauth flow."""
    paired_station.token = None
    with pytest.raises(HomeAssistantError) as exc:
        await _select(hass, "select.hrv_station_speed", "3")
    assert exc.value.translation_key == "not_paired"
    await hass.async_block_till_done()
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_off_switch(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """Switch ON -> off:true (unit stops); OFF -> off:false."""
    await hass.services.async_call(
        "switch",
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: "switch.hrv_station_off"},
        blocking=True,
    )
    assert hass.states.get("switch.hrv_station_off").state == "on"
    await hass.services.async_call(
        "switch",
        SERVICE_TURN_OFF,
        {ATTR_ENTITY_ID: "switch.hrv_station_off"},
        blocking=True,
    )
    assert hass.states.get("switch.hrv_station_off").state == "off"
    assert paired_station.commands == [("off", True), ("off", False)]


@pytest.mark.parametrize(
    ("control", "off", "expected"),
    [
        ("Auto", True, "off"),  # Off, then Auto: the station keeps off true
        ("Auto", False, "off"),
        ("Manual", True, "on"),
        ("Manual", False, "off"),
    ],
)
async def test_off_switch_ignores_stored_off_in_auto(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    paired_station: FakeStation,
    control: str,
    off: bool,
    expected: str,
) -> None:
    """The stored Manual Off only counts outside Auto; reading sends nothing."""
    paired_station.state.update(control=control, off=off)
    await setup_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("switch.hrv_station_off").state == expected
    assert paired_station.commands == []


async def test_speed_restarts_after_off(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """Station rule since v3.0.13: a speed pick restarts a Manual Off."""
    await hass.services.async_call(
        "switch",
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: "switch.hrv_station_off"},
        blocking=True,
    )
    await _select(hass, "select.hrv_station_speed", "3")
    assert hass.states.get("switch.hrv_station_off").state == "off"


async def test_unknown_option_value_hidden(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """A value missing from the station's list shows as unknown."""
    paired_station.state["speed"] = "9"
    await hass.config_entries.async_reload(setup_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("select.hrv_station_speed").state == "unknown"


async def test_refused_refreshes_last_command(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """409 -> /state read before the toast, so last_command shows the refusal."""
    paired_station.state["control"] = "Auto"
    with pytest.raises(ServiceValidationError):
        await _select(hass, "select.hrv_station_speed", "3")
    assert hass.states.get("sensor.hrv_station_last_command").state == (
        "speed 3: refused - Auto is selected (Manual required)"
    )


async def _turn_unit_off(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "switch",
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: "switch.hrv_station_off"},
        blocking=True,
    )


@pytest.mark.parametrize(
    ("entity_id", "option", "language", "message"),
    [
        (
            "select.hrv_station_speed",
            "3",
            "en",
            "HRV Station was Off - changing the speed turned it back on.",
        ),
        (
            "select.hrv_station_duty",
            "Duty 5",
            "en",
            "HRV Station was Off - changing the duty turned it back on.",
        ),
        (
            "select.hrv_station_speed",
            "3",
            "fr",
            "Le VRC était à l'arrêt - changer la vitesse l'a remis en marche.",
        ),
        (
            "select.hrv_station_duty",
            "Duty 5",
            "fr",
            "Le VRC était à l'arrêt - changer le mode l'a remis en marche.",
        ),
    ],
)
async def test_speed_or_duty_while_off_notifies(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    paired_station: FakeStation,
    entity_id: str,
    option: str,
    language: str,
    message: str,
) -> None:
    """Speed/duty accepted while Off -> unit back on + persistent notification."""
    hass.config.language = language
    await _turn_unit_off(hass)
    with patch("custom_components.hrv_station.select.async_create") as create:
        await _select(hass, entity_id, option)
    assert hass.states.get("switch.hrv_station_off").state == "off"
    create.assert_called_once()
    assert create.call_args.args[1] == message
    assert create.call_args.kwargs["title"] == "HRV Station"
    assert create.call_args.kwargs["notification_id"] == (
        f"{DOMAIN}_{setup_entry.entry_id}_turned_on"
    )


async def test_notification_shows_in_ha(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """The real notification is created (no patch)."""
    await _turn_unit_off(hass)
    await _select(hass, "select.hrv_station_speed", "3")
    notes = persistent_notification._async_get_or_create_notifications(hass)
    assert f"{DOMAIN}_{setup_entry.entry_id}_turned_on" in notes


@pytest.mark.parametrize(
    ("entity_id", "option"),
    [
        ("select.hrv_station_speed", "3"),  # unit on
        ("select.hrv_station_boost", "15 min"),  # boost, unit off
        ("select.hrv_station_control", "Auto"),  # control, unit off
    ],
)
async def test_no_notification(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    paired_station: FakeStation,
    entity_id: str,
    option: str,
) -> None:
    """Only speed/duty sent while Off notify."""
    if entity_id != "select.hrv_station_speed":
        await _turn_unit_off(hass)
    with patch("custom_components.hrv_station.select.async_create") as create:
        await _select(hass, entity_id, option)
    create.assert_not_called()


async def test_refused_while_off_no_notification(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """Refused speed with a stored Off, in Auto -> toast only."""
    await _turn_unit_off(hass)
    paired_station.state["control"] = "Auto"
    with (
        patch("custom_components.hrv_station.select.async_create") as create,
        pytest.raises(ServiceValidationError),
    ):
        await _select(hass, "select.hrv_station_speed", "3")
    create.assert_not_called()
    # The stored Off is untouched, but it doesn't count in Auto.
    assert paired_station.state["off"] is True
    assert hass.states.get("switch.hrv_station_off").state == "off"


async def test_running_defrost(
    hass: HomeAssistant, setup_entry: MockConfigEntry, paired_station: FakeStation
) -> None:
    """fw 4.6.3 running=defrost -> a real state, listed in the options."""
    paired_station.state["running"] = "defrost"
    paired_station.state["hrv_state"] = "Defrost"
    paired_station.state["reason"] = "Defrost"
    await setup_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get("sensor.hrv_station_running")
    assert state.state == "defrost"
    assert "defrost" in state.attributes["options"]
    assert hass.states.get("sensor.hrv_station_hrv_reason").state == "Defrost"


async def test_running_unknown_value(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    paired_station: FakeStation,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A running value from a newer firmware -> unknown, logged once, nothing breaks."""
    coordinator = setup_entry.runtime_data
    paired_station.state["running"] = "thaw"
    for _ in range(3):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert hass.states.get("sensor.hrv_station_running").state == "unknown"
    assert hass.states.get("select.hrv_station_speed").state == "2"
    logged = [r for r in caplog.records if "'thaw'" in r.getMessage()]
    assert len(logged) == 1
    assert logged[0].levelname == "WARNING"
    paired_station.state["running"] = "exchange"
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.hrv_station_running").state == "exchange"
