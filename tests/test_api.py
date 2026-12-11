"""API client: headers, status mapping, URL encoding."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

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


class _RecordingSession:
    """Stand-in aiohttp session: records each request's timeout, answers 200."""

    def __init__(self, raise_timeout: bool = False) -> None:
        self.calls: list[tuple[str, str, float | None]] = []
        self._raise_timeout = raise_timeout

    def request(self, method, url, **kwargs):  # noqa: ANN001, ANN201
        self.calls.append((method, url, kwargs["timeout"].total))
        session = self

        class _Ctx:
            async def __aenter__(self_inner):  # noqa: ANN001, ANN204, N805
                if session._raise_timeout:
                    raise TimeoutError
                return _Resp()

            async def __aexit__(self_inner, *exc):  # noqa: ANN001, ANN204, N805
                return False

        return _Ctx()


class _Resp:
    status = 200
    headers: dict[str, str] = {}

    async def json(self, content_type=None):  # noqa: ANN001, ANN201
        return {"result": "accepted", "changed": True}


async def test_write_timeout_covers_station_worst_case() -> None:
    """Writes wait 10 s (station worst case ~7 s); reads keep 5 s."""
    session = _RecordingSession()
    api = HrvStationApi(session, "10.0.0.5", "tok")  # type: ignore[arg-type]
    start = datetime(2026, 12, 15, 11, 0, tzinfo=UTC)
    await api.get_state()
    await api.get_peaks()
    await api.get_info()
    await api.command("speed", "2")
    await api.set_peak(start, start + timedelta(hours=1))
    await api.cancel_peak(start)
    timeouts = {
        (m, u.rsplit("/api/v1", 1)[1].split("/")[1]): t for m, u, t in session.calls
    }
    assert timeouts[("GET", "state")] == 5
    assert timeouts[("GET", "peaks")] == 5
    assert timeouts[("GET", "info")] == 5
    assert timeouts[("POST", "command")] == 10
    assert timeouts[("POST", "peaks")] == 10
    assert timeouts[("DELETE", "peaks")] == 10


async def test_write_timeout_not_retried() -> None:
    """A write that timed out may have run: error, no second send."""
    session = _RecordingSession(raise_timeout=True)
    api = HrvStationApi(session, "10.0.0.5", "tok")  # type: ignore[arg-type]
    with pytest.raises(CannotConnect):
        await api.command("boost", "15 min")
    assert len(session.calls) == 1
