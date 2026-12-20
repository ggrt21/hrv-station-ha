"""In-memory fake of the HRV Station v1 API, served through aioclient_mock.

It follows the contract in the design doc (v4.6.0): pairing, token check,
station rules, the 2 s command limit and peak validation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote

from aiohttp import ClientConnectionError
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

HOST = "192.168.1.234"
DEVICE_ID = "81b6c4"
CODE = "123456"
TOKEN = "T" * 43

DUTY_OPTIONS = [f"Duty {n}" for n in range(1, 12)] + ["Recirculate"]


def default_state() -> dict[str, Any]:
    """A /state snapshot like the doc's example."""
    return {
        "control": "Manual",
        "duty": "Recirculate",
        "speed": "2",
        "boost": "Off",
        "boost_left_min": 0,
        "off": False,
        "hrv_state": "Recirculate",
        "running": "recirc",
        "reason": "Manual",
        "peak": "none",
        "schedule": "off",
        "indoor_temp_c": 21.4,
        "indoor_rh": 38,
        "outdoor_temp_c": -8.2,
        "last_command": "speed 2: accepted",
        "fw": "4.6.0-elecrow",
        "options": {
            "control": ["Auto", "Manual"],
            "duty": DUTY_OPTIONS,
            "speed": ["1", "2", "3", "4", "Max"],
            "boost": ["Off", "15 min", "30 min", "45 min", "60 min"],
        },
    }


def _parse_time(value: Any) -> datetime:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, UTC)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeStation:
    """State and rules of one station."""

    def __init__(self, mocker: AiohttpClientMocker, host: str = HOST) -> None:
        self.mocker = mocker
        self.host = host
        self.device_id = DEVICE_ID
        self.api = 1
        self.kind: str | None = None  # the HRV Station sends no kind
        self.model = "elecrow-s3"
        self.online = True
        self.token: str | None = None
        self.code_on_screen = False
        self.wrong_codes = 0
        self.locked = False
        self.state = default_state()
        self.peaks: list[dict[str, Any]] = []
        self.accept_peaks = True
        self.rate_limit_next_command = False
        self.busy_next = 0  # answer 503 to the next N requests
        self.peak_writes_limited = False
        self.commands: list[tuple[str, Any]] = []
        base = f"http://{host}/api/v1"
        for method, path in (
            ("GET", "/info"),
            ("POST", "/pair/start"),
            ("POST", "/pair/finish"),
            ("GET", "/state"),
            ("POST", "/command"),
            ("GET", "/peaks"),
            ("POST", "/peaks"),
        ):
            mocker.request(method, f"{base}{path}", side_effect=self._handle)
        # DELETE /peaks/<start>: any start
        import re

        mocker.request(
            "DELETE",
            re.compile(rf"^http://{re.escape(host)}/api/v1/peaks/.+"),
            side_effect=self._handle,
        )

    # --- helpers --------------------------------------------------------

    def paired(self, token: str = TOKEN) -> FakeStation:
        """Start already paired."""
        self.token = token
        return self

    def _resp(
        self,
        method: str,
        url: URL,
        status: int = 200,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> AiohttpClientMockResponse:
        return AiohttpClientMockResponse(
            method,
            url,
            status=status,
            json=body if body is not None else {},
            headers=headers,
        )

    def _last_headers(self) -> dict[str, str]:
        return dict(self.mocker.mock_calls[-1][3] or {})

    # --- dispatcher -----------------------------------------------------

    async def _handle(
        self, method: str, url: URL, data: Any
    ) -> AiohttpClientMockResponse:
        if not self.online:
            return AiohttpClientMockResponse(
                method, url, exc=ClientConnectionError("host unreachable")
            )
        if self.busy_next:
            self.busy_next -= 1
            return self._resp(method, url, 503, {"reason": "busy, try again"})
        path = url.path.removeprefix("/api/v1")
        method = method.upper()
        if path == "/info":
            info = {
                "id": self.device_id,
                "api": self.api,
                "fw": self.state["fw"],
                "model": self.model,
                "paired": self.token is not None,
            }
            if self.kind is not None:
                info["kind"] = self.kind
            return self._resp(method, url, 200, info)
        if path == "/pair/start":
            return self._pair_start(method, url)
        if path == "/pair/finish":
            return self._pair_finish(method, url, data)
        if (
            self._last_headers().get("Authorization") != f"Bearer {self.token}"
            or not self.token
        ):
            return self._resp(method, url, 401, {"reason": "not paired"})
        if path == "/state":
            return self._resp(method, url, 200, self.state)
        if path == "/command":
            return self._command(method, url, data)
        if path == "/peaks" and method == "GET":
            return self._resp(
                method,
                url,
                200,
                {
                    "accept": self.accept_peaks,
                    "events": [
                        {
                            "start": _iso(e["start"]),
                            "end": _iso(e["end"]),
                            "active": False,
                        }
                        for e in self.peaks
                    ],
                },
            )
        if path == "/peaks" and method == "POST":
            return self._peak_set(method, url, data)
        if path.startswith("/peaks/") and method == "DELETE":
            return self._peak_cancel(
                method, url, unquote(url.raw_path.split("/peaks/", 1)[1])
            )
        return self._resp(method, url, 404, {"reason": "not found"})

    # --- pairing --------------------------------------------------------

    def _pair_start(self, method: str, url: URL) -> AiohttpClientMockResponse:
        if self.locked:
            return self._resp(
                method,
                url,
                429,
                {"reason": "pairing locked - try again in 300 s"},
                {"Retry-After": "300"},
            )
        if self.token is not None:
            return self._resp(
                method,
                url,
                409,
                {
                    "reason": "already paired - press Forget Home Assistant on the station first"
                },
            )
        self.code_on_screen = True
        return self._resp(method, url, 200, {"expires_in": 120})

    def _pair_finish(
        self, method: str, url: URL, data: Any
    ) -> AiohttpClientMockResponse:
        if self.locked:
            return self._resp(
                method,
                url,
                429,
                {"reason": "pairing locked - try again in 300 s"},
                {"Retry-After": "300"},
            )
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("code"), str)
            or len(data["code"]) != 6
        ):
            return self._resp(
                method, url, 400, {"reason": "code: 6 digits as a string"}
            )
        if not self.code_on_screen:
            return self._resp(
                method,
                url,
                409,
                {"reason": "no code on the screen - start the pairing again"},
            )
        if data["code"] != CODE:
            self.wrong_codes += 1
            if self.wrong_codes >= 5:
                self.locked = True
                self.code_on_screen = False
                return self._resp(
                    method,
                    url,
                    429,
                    {"reason": "wrong code - pairing locked for 5 min"},
                    {"Retry-After": "300"},
                )
            return self._resp(
                method,
                url,
                401,
                {"reason": f"wrong code ({5 - self.wrong_codes} tries left)"},
            )
        self.code_on_screen = False
        self.wrong_codes = 0
        self.token = TOKEN
        return self._resp(method, url, 200, {"token": TOKEN})

    # --- commands -------------------------------------------------------

    def _command(self, method: str, url: URL, data: Any) -> AiohttpClientMockResponse:
        if self.rate_limit_next_command:
            self.rate_limit_next_command = False
            return self._resp(
                method,
                url,
                429,
                {"reason": "busy (one command every 2 s)"},
                {"Retry-After": "2"},
            )
        cmd, value = data.get("cmd"), data.get("value")
        st = self.state
        if cmd == "off":
            if not isinstance(value, bool):
                return self._resp(
                    method, url, 400, {"reason": "off takes true or false"}
                )
            if st["control"] == "Auto":
                return self._refuse(
                    method, url, cmd, value, "Auto is selected (Manual required)"
                )
            changed = st["off"] != value
            st["off"] = value
        elif cmd in ("control", "duty", "speed", "boost"):
            if value not in st["options"][cmd]:
                return self._resp(
                    method, url, 400, {"reason": f"unknown value for {cmd}"}
                )
            if cmd in ("speed", "duty") and st["control"] == "Auto":
                return self._refuse(
                    method, url, cmd, value, "Auto is selected (Manual required)"
                )
            if cmd == "speed" and st["boost"] != "Off":
                return self._refuse(method, url, cmd, value, "a Boost runs")
            changed = st[cmd] != value
            st[cmd] = value
            if cmd in ("speed", "duty"):
                st["off"] = False
        else:
            return self._resp(method, url, 400, {"reason": "unknown command"})
        self.commands.append((cmd, value))
        st["last_command"] = f"{cmd} {value}: accepted"
        return self._resp(method, url, 200, {"result": "accepted", "changed": changed})

    def _refuse(
        self, method: str, url: URL, cmd: str, value: Any, reason: str
    ) -> AiohttpClientMockResponse:
        """409, recorded in last_command (firmware 4.6.2)."""
        self.state["last_command"] = f"{cmd} {value}: refused - {reason}"
        return self._resp(method, url, 409, {"reason": reason})

    # --- peaks ----------------------------------------------------------

    def _peak_set(self, method: str, url: URL, data: Any) -> AiohttpClientMockResponse:
        if self.peak_writes_limited:
            return self._resp(
                method,
                url,
                429,
                {"reason": "too many peak changes"},
                {"Retry-After": "12"},
            )
        try:
            start, end = _parse_time(data["start"]), _parse_time(data["end"])
        except (KeyError, TypeError, ValueError):
            return self._resp(method, url, 400, {"reason": "bad body"})
        now = datetime.now(UTC)
        if not self.accept_peaks:
            reason = "Accept peak events is off"
        elif end <= start:
            reason = "end not after start"
        elif end - start > timedelta(hours=12):
            reason = "longer than 12 h"
        elif end <= now:
            reason = "already over"
        elif start - now > timedelta(days=7):
            reason = "starts more than 7 days ahead"
        else:
            reason = ""
        if reason:
            return self._resp(method, url, 409, {"reason": reason})
        for event in self.peaks:
            if event["start"] == start and event["end"] == end:
                return self._resp(
                    method, url, 200, {"result": "accepted", "changed": False}
                )
        if len(self.peaks) >= 4:
            return self._resp(method, url, 409, {"reason": "peak list full"})
        self.peaks.append({"start": start, "end": end})
        return self._resp(method, url, 200, {"result": "accepted", "changed": True})

    def _peak_cancel(
        self, method: str, url: URL, raw: str
    ) -> AiohttpClientMockResponse:
        try:
            start = _parse_time(raw)
        except ValueError:
            return self._resp(method, url, 400, {"reason": "bad start"})
        before = len(self.peaks)
        self.peaks = [e for e in self.peaks if e["start"] != start]
        return self._resp(
            method,
            url,
            200,
            {"result": "accepted", "changed": len(self.peaks) != before},
        )


# --- energy monitor (kind "energy", spec claude/17-energy-node-api-v1.md) ---

ENERGY_HOST = "192.168.1.240"
ENERGY_ID = "a1b2c3"


def energy_state() -> dict[str, Any]:
    """A /state snapshot of the energy monitor, as in the spec."""
    return {
        "pzem_ok": True,
        "voltage": 241.3,
        "current": 12.456,
        "power": 2987.4,
        "energy_wh": 1234567,
        "frequency": 60.0,
        "pf": 0.99,
        "rssi": -61,
        "fw": "1.0.0",
    }


class FakeEnergyNode(FakeStation):
    """The energy monitor: same pairing and auth, its own /info and /state.

    It has no /command and no /peaks: those answer 404.
    """

    def __init__(self, mocker: AiohttpClientMocker, host: str = ENERGY_HOST) -> None:
        super().__init__(mocker, host)
        self.device_id = ENERGY_ID
        self.kind = "energy"
        self.model = "esp32-pzem004t"
        self.state = energy_state()
        self.paths: list[str] = []

    async def _handle(
        self, method: str, url: URL, data: Any
    ) -> AiohttpClientMockResponse:
        path = url.path.removeprefix("/api/v1")
        self.paths.append(path)
        if path in ("/command", "/peaks") or path.startswith("/peaks/"):
            return self._resp(method, url, 404, {"reason": "not found"})
        return await super()._handle(method, url, data)

    def meter_lost(self) -> None:
        """PZEM stopped answering: pzem_ok false, values null."""
        self.state.update(
            pzem_ok=False,
            voltage=None,
            current=None,
            power=None,
            energy_wh=None,
            frequency=None,
            pf=None,
        )
