"""
tests/fake_device_server.py
----------------------------
TEST-ONLY fake ESP32 HTTP server for integration testing.

IMPORTANT: This module must NEVER be imported in production code.
It is a test fixture only. The server always includes a "source: FAKE_DEVICE"
header in responses so it can never be confused with the real ESP32.

Usage:
    from tests.fake_device_server import FakeDeviceServer, NOMINAL_PAYLOAD

    with FakeDeviceServer() as srv:
        url = srv.url  # e.g. http://127.0.0.1:PORT/data
        # make requests...
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Optional


# Nominal payload matching the hardware spec example
NOMINAL_PAYLOAD: dict[str, Any] = {
    "t_cold": 24.1, "t_hot": 41.6, "t_amb": 30.2,
    "rh": 55, "v": 11.9, "i": 2.35, "p": 27.97,
    "wh": 1.482, "duty": 100, "mode": 2, "on": 1,
    "fault": 0, "rpm": 2150, "up": 312,
}

# Edge-case payloads for specific tests
FAULT_PAYLOADS: dict[int, dict[str, Any]] = {
    1: {**NOMINAL_PAYLOAD, "fault": 1, "on": 0, "rpm": 0},   # probe missing
    2: {**NOMINAL_PAYLOAD, "fault": 2, "t_hot": 66.0},        # hot side overtemp
    3: {**NOMINAL_PAYLOAD, "fault": 3, "i": 10.0},            # over-current
    4: {**NOMINAL_PAYLOAD, "fault": 4, "rpm": 0, "on": 1},    # fan not spinning
    5: {**NOMINAL_PAYLOAD, "fault": 5, "v": 0.0, "i": 0.0},   # INA219 not found
}

RH_NULL_PAYLOAD = {**NOMINAL_PAYLOAD, "rh": None}
DS18B20_SENTINEL_85 = {**NOMINAL_PAYLOAD, "t_cold": 85.0}
DS18B20_SENTINEL_127 = {**NOMINAL_PAYLOAD, "t_hot": -127.0}
RESET_PAYLOAD_BEFORE = {**NOMINAL_PAYLOAD, "up": 500, "wh": 5.0}
RESET_PAYLOAD_AFTER  = {**NOMINAL_PAYLOAD, "up": 10,  "wh": 0.1}


class FakeDeviceHandler(BaseHTTPRequestHandler):
    """HTTP handler for the fake ESP32 server."""

    def log_message(self, fmt: str, *args: Any) -> None:
        pass  # suppress default HTTP server logging in tests

    def do_GET(self) -> None:  # noqa: N802
        server: FakeDeviceServer = self.server  # type: ignore[assignment]
        path = self.path.split("?")[0]

        if path == "/data":
            payload = server.current_payload
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Aervyra-Source", "FAKE_DEVICE")
            self.end_headers()
            self.wfile.write(body)
            server.request_count += 1

        elif path == "/cmd":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        else:
            self.send_response(404)
            self.end_headers()


class FakeDeviceServer(HTTPServer):
    """
    Local HTTP server that mimics the ESP32 /data endpoint for testing.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        super().__init__((host, port), FakeDeviceHandler)
        self.current_payload: dict[str, Any] = dict(NOMINAL_PAYLOAD)
        self.request_count: int = 0
        self._thread: Optional[threading.Thread] = None

    @property
    def port(self) -> int:
        return self.server_address[1]

    @property
    def url(self) -> str:
        return f"http://{self.server_address[0]}:{self.port}/data"

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self.serve_forever,
            daemon=True,
            name="fake-device-server",
        )
        self._thread.start()

    def stop(self) -> None:
        self.shutdown()
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    def set_payload(self, payload: dict[str, Any]) -> None:
        self.current_payload = dict(payload)

    def __enter__(self) -> "FakeDeviceServer":
        self.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()
