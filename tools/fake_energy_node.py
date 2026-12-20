#!/usr/bin/env python3
"""Fake TYKUN Energy Monitor for live tests of the hrv_station integration.

Stdlib only. Speaks the energy node API v1 (claude/17-energy-node-api-v1.md):
GET /api/v1/info, POST /api/v1/pair/start|finish, GET /api/v1/state.

The pairing code goes to the console and to --code-file: that stands in for
the device's LCD. The token is never printed.

Test controls (no auth, test use only):
  POST /sim/meter/off   -> pzem_ok false, values null
  POST /sim/meter/on    -> meter back
  POST /sim/forget      -> "Forget HA" (token wiped)
  GET  /sim/status      -> paired / meter / energy, no secrets

Run:
  python3 fake_energy_node.py --port 8099            # add in HA by "IP:8099"
  python3 fake_energy_node.py --port 80 --mdns       # also announce by mDNS
                                                     # (pip install zeroconf)
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import random
import secrets
import socket
import threading
import time

FW = "0.9.0-sim"
CODE_TTL = 120
LOCK_S = 300
MAX_WRONG = 5


class Node:
    def __init__(self, device_id: str, code_file: str | None) -> None:
        self.id = device_id
        self.code_file = code_file
        self.lock = threading.Lock()
        self.token_hash: bytes | None = None
        self.code: str | None = None
        self.code_until = 0.0
        self.wrong = 0
        self.locked_until = 0.0
        self.meter_ok = True
        self.energy_wh = 1_234_567.0
        self.last_t = time.monotonic()
        self.on_paired_change = None  # mDNS TXT update

    # --- meter ------------------------------------------------------------

    def _reading(self) -> dict:
        now = time.monotonic()
        voltage = round(240.0 + random.uniform(-1.5, 1.5), 1)
        current = round(12.0 + random.uniform(-0.5, 0.5), 3)
        pf = 0.99
        power = round(voltage * current * pf, 1)
        self.energy_wh += power * (now - self.last_t) / 3600.0
        self.last_t = now
        return {
            "voltage": voltage,
            "current": current,
            "power": power,
            "energy_wh": int(self.energy_wh),
            "frequency": 60.0,
            "pf": pf,
        }

    def state(self) -> dict:
        with self.lock:
            values = self._reading()
            if not self.meter_ok:
                values = dict.fromkeys(values)
            return {"pzem_ok": self.meter_ok, **values, "rssi": -61, "fw": FW}

    # --- pairing ----------------------------------------------------------

    @property
    def paired(self) -> bool:
        return self.token_hash is not None

    def _show(self, text: str) -> None:
        print(f"[LCD] {text}", flush=True)
        if self.code_file:
            with open(self.code_file, "w") as f:
                f.write(text + "\n")

    def _lock_left(self) -> int:
        return max(0, int(self.locked_until - time.monotonic() + 0.999))

    def pair_start(self) -> tuple[int, dict, dict]:
        with self.lock:
            if self._lock_left():
                n = self._lock_left()
                return 429, {"reason": f"pairing locked - try again in {n} s"}, {"Retry-After": str(n)}
            if self.paired:
                return 409, {"reason": "already paired - press Forget Home Assistant on the station first"}, {}
            now = time.monotonic()
            if self.code and now < self.code_until:
                return 200, {"expires_in": int(self.code_until - now)}, {}
            self.code = f"{secrets.randbelow(1_000_000):06d}"
            self.code_until = now + CODE_TTL
            self._show(f"HA code: {self.code} (expires in {CODE_TTL} s)")
            return 200, {"expires_in": CODE_TTL}, {}

    def pair_finish(self, body: object) -> tuple[int, dict, dict]:
        with self.lock:
            if self._lock_left():
                n = self._lock_left()
                return 429, {"reason": f"pairing locked - try again in {n} s"}, {"Retry-After": str(n)}
            code = body.get("code") if isinstance(body, dict) else None
            if not isinstance(code, str) or len(code) != 6 or not code.isdigit():
                return 400, {"reason": "code: 6 digits as a string"}, {}
            if not self.code or time.monotonic() >= self.code_until:
                self.code = None
                return 409, {"reason": "no code on the screen - start the pairing again"}, {}
            if not hmac.compare_digest(code, self.code):
                self.wrong += 1
                if self.wrong >= MAX_WRONG:
                    self.wrong = 0
                    self.code = None
                    self.locked_until = time.monotonic() + LOCK_S
                    self._show("Pairing locked")
                    return 429, {"reason": "wrong code - pairing locked for 5 min"}, {"Retry-After": str(LOCK_S)}
                return 401, {"reason": f"wrong code ({MAX_WRONG - self.wrong} tries left)"}, {}
            token = secrets.token_urlsafe(32)  # 43 chars
            self.token_hash = sha256(token.encode()).digest()
            self.code = None
            self.wrong = 0
            self._show("Paired")
        if self.on_paired_change:
            self.on_paired_change()
        return 200, {"token": token}, {}

    def auth(self, header: str | None) -> tuple[int, dict] | None:
        if not self.paired:
            return 401, {"reason": "not paired"}
        if not header or not header.startswith("Bearer "):
            return 401, {"reason": "invalid token"}
        got = sha256(header[7:].encode()).digest()
        if not hmac.compare_digest(got, self.token_hash):
            return 401, {"reason": "invalid token"}
        return None

    def forget(self) -> None:
        with self.lock:
            self.token_hash = None
            self._show("HA forgotten")
        if self.on_paired_change:
            self.on_paired_change()


def make_handler(node: Node):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # no headers, so no token, in the log
            print(f"{self.address_string()} {self.command} {self.path}", flush=True)

        def _send(self, status: int, body: dict, headers: dict | None = None) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True

        def _body(self) -> object:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1024:
                return None
            raw = self.rfile.read(n) if n else b""
            try:
                return json.loads(raw or b"{}")
            except ValueError:
                return None

        def do_GET(self) -> None:
            if self.path == "/api/v1/info":
                return self._send(200, {"id": node.id, "api": "1", "fw": FW, "model": "esp32-pzem004t", "paired": node.paired, "kind": "energy"})
            if self.path == "/api/v1/state":
                err = node.auth(self.headers.get("Authorization"))
                if err:
                    return self._send(*err)
                return self._send(200, node.state())
            if self.path == "/sim/status":
                return self._send(200, {"paired": node.paired, "meter_ok": node.meter_ok, "energy_wh": int(node.energy_wh)})
            return self._send(404, {"reason": "not found"})

        def do_POST(self) -> None:
            if self.path.startswith("/sim/"):
                self._body()
                if self.path == "/sim/meter/off":
                    node.meter_ok = False
                elif self.path == "/sim/meter/on":
                    node.meter_ok = True
                elif self.path == "/sim/forget":
                    node.forget()
                else:
                    return self._send(404, {"reason": "not found"})
                print(f"[SIM] {self.path}", flush=True)
                return self._send(200, {"ok": True})
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                self._body()
                return self._send(400, {"reason": "Content-Type must be application/json"})
            body = self._body()
            if self.path == "/api/v1/pair/start":
                return self._send(*node.pair_start())
            if self.path == "/api/v1/pair/finish":
                return self._send(*node.pair_finish(body))
            return self._send(404, {"reason": "not found"})

        def do_DELETE(self) -> None:
            self._send(404, {"reason": "not found"})

    return Handler


def start_mdns(node: Node, port: int):
    from zeroconf import ServiceInfo, Zeroconf  # pip install zeroconf

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("8.8.8.8", 80))
    ip = s.getsockname()[0]
    s.close()
    zc = Zeroconf()

    def info() -> ServiceInfo:
        return ServiceInfo(
            "_hrvstation._tcp.local.",
            f"Energy Monitor {node.id}._hrvstation._tcp.local.",
            addresses=[socket.inet_aton(ip)],
            port=port,
            properties={"id": node.id, "api": "1", "fw": FW, "paired": "1" if node.paired else "0", "kind": "energy"},
            server=f"energy-{node.id}.local.",
        )

    zc.register_service(info())
    node.on_paired_change = lambda: zc.update_service(info())
    print(f"[mDNS] announced on {ip}:{port}", flush=True)
    return zc


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=80)
    p.add_argument("--bind", default="0.0.0.0")
    p.add_argument("--id", default="e5e5e5", help="6 hex chars (default e5e5e5)")
    p.add_argument("--mdns", action="store_true", help="announce _hrvstation._tcp (needs zeroconf)")
    p.add_argument("--code-file", help="also write the LCD text to this file")
    a = p.parse_args()
    node = Node(a.id, a.code_file)
    zc = start_mdns(node, a.port) if a.mdns else None
    server = ThreadingHTTPServer((a.bind, a.port), make_handler(node))
    print(f"[SIM] Energy Monitor {a.id} on {a.bind}:{a.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if zc:
            zc.unregister_all_services()
            zc.close()


if __name__ == "__main__":
    main()
