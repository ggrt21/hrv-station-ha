"""API client: headers, status mapping, URL encoding."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.hrv_station.api import (
    AuthError,
    BadRequestError,
    BusyError,
    CannotConnect,
    HrvStationApi,
    RateLimitedError,
    RefusedError,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

BASE = "http://10.0.0.5/api/v1"


async def test_headers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Bearer token on token calls, none on pairing; Connection: close always."""
    aioclient_mock.get(f"{BASE}/state", json={"speed": "2"})
    aioclient_mock.post(f"{BASE}/pair/start", json={"expires_in": 120})
    api = HrvStationApi(async_get_clientsession(hass), "10.0.0.5", "tok")
    await api.get_state()
    await api.pair_start()
    state_headers = aioclient_mock.mock_calls[0][3]
    pair_headers = aioclient_mock.mock_calls[1][3]
    assert state_headers["Authorization"] == "Bearer tok"
    assert state_headers["Connection"] == "close"
    assert "Authorization" not in pair_headers
    assert pair_headers["Connection"] == "close"
    # POST bodies are JSON (aiohttp sets Content-Type: application/json).
    assert aioclient_mock.mock_calls[1][2] == {}


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, BadRequestError),
        (401, AuthError),
        (409, RefusedError),
        (503, BusyError),
        (500, CannotConnect),
    ],
)
async def test_status_mapping(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, status: int, error: type
) -> None:
    """Each HTTP status maps to its error, with the reason text."""
    aioclient_mock.post(f"{BASE}/command", status=status, json={"reason": "why"})
    api = HrvStationApi(async_get_clientsession(hass), "10.0.0.5", "tok")
    with pytest.raises(error) as exc:
        await api.command("speed", "2")
    if status != 500:
        assert exc.value.reason == "why"


async def test_429_retry_after(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """429 carries Retry-After."""
    aioclient_mock.post(
        f"{BASE}/command",
        status=429,
        json={"reason": "busy"},
        headers={"Retry-After": "2"},
    )
    api = HrvStationApi(async_get_clientsession(hass), "10.0.0.5", "tok")
    with pytest.raises(RateLimitedError) as exc:
        await api.command("speed", "2")
    assert exc.value.retry_after == 2


async def test_cancel_url_is_utc_and_encoded(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """DELETE path = URL-encoded UTC start."""
    aioclient_mock.delete(
        f"{BASE}/peaks/2026-12-15T11%3A00%3A00Z",
        json={"result": "accepted", "changed": True},
    )
    api = HrvStationApi(async_get_clientsession(hass), "10.0.0.5", "tok")
    start = datetime(2026, 12, 15, 6, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert await api.cancel_peak(start) is True
