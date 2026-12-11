"""Async client for the HRV Station local API (v1).

The station accepts at most 2 HTTP connections. This client sends one request
at a time per station and asks the station to close each connection
(``Connection: close``), so Home Assistant never holds more than one slot.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import logging
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import BUSY_RETRY_DELAY, REQUEST_TIMEOUT, WRITE_TIMEOUT

_LOGGER = logging.getLogger(__name__)


class HrvStationError(Exception):
    """Base error. ``reason`` is the station's own reason text, if any."""

    def __init__(self, reason: str = "") -> None:
        super().__init__(reason)
        self.reason = reason


class CannotConnect(HrvStationError):
    """Station unreachable, timeout or unreadable answer."""


class AuthError(HrvStationError):
    """401: no token, wrong token, or wrong pairing code."""


class RefusedError(HrvStationError):
    """409: refused by a station rule."""


class BadRequestError(HrvStationError):
    """400: malformed body or unknown value."""


class BusyError(HrvStationError):
    """503: station busy or out of connections."""


class RateLimitedError(HrvStationError):
    """429: rate limit or pairing lock. ``retry_after`` in seconds."""

    def __init__(self, reason: str = "", retry_after: int | None = None) -> None:
        super().__init__(reason)
        self.retry_after = retry_after


_STATUS_ERRORS: dict[int, type[HrvStationError]] = {
    400: BadRequestError,
    401: AuthError,
    409: RefusedError,
    503: BusyError,
}


def format_utc(value: datetime) -> str:
    """Format an aware datetime as the station's UTC ISO 8601 form."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class HrvStationApi:
    """One station at one host."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        token: str | None = None,
    ) -> None:
        self._session = session
        self.host = host
        self._token = token
        self._lock = asyncio.Lock()

    @property
    def _base(self) -> str:
        return f"http://{self.host}/api/v1"

    async def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        auth: bool = True,
        retry_busy: bool = False,
        timeout: float = REQUEST_TIMEOUT,
    ) -> dict[str, Any]:
        """Send one request; return the JSON body of a 2xx answer.

        Only a 503 is retried (the station did not run it). A timeout or a
        dropped connection is not: a write may have run.
        """
        try:
            return await self._request_once(
                method, path, body, auth=auth, timeout=timeout
            )
        except BusyError:
            if not retry_busy:
                raise
        await asyncio.sleep(BUSY_RETRY_DELAY)
        return await self._request_once(method, path, body, auth=auth, timeout=timeout)

    async def _request_once(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None,
        *,
        auth: bool,
        timeout: float,
    ) -> dict[str, Any]:
        headers = {"Connection": "close", "Accept": "application/json"}
        if auth and self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        async with self._lock:
            try:
                async with self._session.request(
                    method,
                    f"{self._base}{path}",
                    json=body,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as resp:
                    status = resp.status
                    retry_after = resp.headers.get("Retry-After")
                    try:
                        data = await resp.json(content_type=None)
                    except (ValueError, aiohttp.ContentTypeError):
                        data = None
            except (aiohttp.ClientError, TimeoutError) as err:
                raise CannotConnect(str(err) or type(err).__name__) from err

        if not isinstance(data, dict):
            data = {}
        if 200 <= status < 300:
            return data
        reason = str(data.get("reason", ""))
        _LOGGER.debug("%s %s -> %s %s", method, path, status, reason)
        if status == 429:
            raise RateLimitedError(reason, _parse_retry_after(retry_after))
        raise _STATUS_ERRORS.get(status, CannotConnect)(reason or f"HTTP {status}")

    # --- no token -------------------------------------------------------

    async def get_info(self) -> dict[str, Any]:
        """GET /info: id, api, fw, model, paired."""
        return await self._request("GET", "/info", auth=False, retry_busy=True)

    async def pair_start(self) -> int:
        """Show a code on the station. Return its seconds left."""
        data = await self._request("POST", "/pair/start", {}, auth=False)
        return int(data.get("expires_in", 0))

    async def pair_finish(self, code: str) -> str:
        """Trade the code shown on the station for the token."""
        data = await self._request("POST", "/pair/finish", {"code": code}, auth=False)
        token = data.get("token")
        if not isinstance(token, str) or not token:
            raise CannotConnect("no token in the answer")
        self._token = token
        return token

    # --- token ----------------------------------------------------------

    async def get_state(self) -> dict[str, Any]:
        """GET /state: full snapshot."""
        return await self._request("GET", "/state", retry_busy=True)

    async def command(self, cmd: str, value: Any) -> bool:
        """POST /command. Return ``changed``.

        A 503 means the station did not take the command, so one retry is safe.
        """
        data = await self._request(
            "POST",
            "/command",
            {"cmd": cmd, "value": value},
            retry_busy=True,
            timeout=WRITE_TIMEOUT,
        )
        return bool(data.get("changed", False))

    async def get_peaks(self) -> dict[str, Any]:
        """GET /peaks: accept flag and stored events (UTC)."""
        return await self._request("GET", "/peaks", retry_busy=True)

    async def set_peak(self, start: datetime, end: datetime) -> bool:
        """POST /peaks. Return ``changed``."""
        data = await self._request(
            "POST",
            "/peaks",
            {"start": format_utc(start), "end": format_utc(end)},
            retry_busy=True,
            timeout=WRITE_TIMEOUT,
        )
        return bool(data.get("changed", False))

    async def cancel_peak(self, start: datetime) -> bool:
        """DELETE /peaks/<start>. Idempotent. Return ``changed``."""
        data = await self._request(
            "DELETE",
            f"/peaks/{quote(format_utc(start), safe='')}",
            retry_busy=True,
            timeout=WRITE_TIMEOUT,
        )
        return bool(data.get("changed", False))


def _parse_retry_after(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return max(0, int(float(value)))
    except ValueError:
        return None
