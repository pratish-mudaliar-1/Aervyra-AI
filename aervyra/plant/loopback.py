"""
aervyra/plant/loopback.py
-------------------------
Software loopback emulator for hardware serial testing.

Allows complete testing of SerialPlant, framing protocols, CRC validation,
packet drops, sensor glitching, and firmware watchdog fallback without
requiring a physical ESP32 or COM port.
"""

from __future__ import annotations

import collections
import io
import json
import logging
import time
from typing import Any, Optional

from aervyra.interfaces import LinkState
from aervyra.plant.serial_plant import (
    ChecksumError,
    FramingError,
    compute_crc32,
    decode_frame,
    encode_frame,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Bidirectional In-Memory Serial Pipe
# ---------------------------------------------------------------------------


class LoopbackSerialPort:
    """
    Virtual in-memory duplex channel mimicking a serial.Serial object.
    Host writes data into tx_buffer, reads data from rx_buffer.
    Device reads data from tx_buffer, writes data into rx_buffer.
    """

    def __init__(self, timeout: float = 1.0) -> None:
        self.timeout = timeout
        self.is_open: bool = True
        self._host_to_device: collections.deque[bytes] = collections.deque()
        self._device_to_host: collections.deque[bytes] = collections.deque()
        self._host_rx_partial: bytes = b""
        self._device_rx_partial: bytes = b""

    # --- Host side interface (used by SerialPlant) ---

    def write(self, data: bytes) -> int:
        if not self.is_open:
            raise IOError("Port is closed")
        self._host_to_device.append(data)
        return len(data)

    def readline(self) -> bytes:
        if not self.is_open:
            raise IOError("Port is closed")

        start = time.monotonic()
        while time.monotonic() - start < self.timeout:
            if b"\n" in self._host_rx_partial:
                line, self._host_rx_partial = self._host_rx_partial.split(b"\n", 1)
                return line + b"\n"

            if self._device_to_host:
                chunk = self._device_to_host.popleft()
                self._host_rx_partial += chunk
                if b"\n" in self._host_rx_partial:
                    line, self._host_rx_partial = self._host_rx_partial.split(b"\n", 1)
                    return line + b"\n"
            time.sleep(0.005)

        # Timeout reached, return whatever is there if newline, else empty
        if b"\n" in self._host_rx_partial:
            line, self._host_rx_partial = self._host_rx_partial.split(b"\n", 1)
            return line + b"\n"
        return b""

    def read(self, size: int = 1) -> bytes:
        if not self.is_open:
            raise IOError("Port is closed")
        if self._host_rx_partial:
            ret = self._host_rx_partial[:size]
            self._host_rx_partial = self._host_rx_partial[size:]
            return ret
        if self._device_to_host:
            chunk = self._device_to_host.popleft()
            ret = chunk[:size]
            self._host_rx_partial = chunk[size:]
            return ret
        return b""

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.is_open = False

    # --- Device side interface (used by LoopbackDevice) ---

    def device_write(self, data: bytes) -> int:
        if not self.is_open:
            return 0
        self._device_to_host.append(data)
        return len(data)

    def device_read_all(self) -> bytes:
        chunks = []
        if self._device_rx_partial:
            chunks.append(self._device_rx_partial)
            self._device_rx_partial = b""
        while self._host_to_device:
            chunks.append(self._host_to_device.popleft())
        return b"".join(chunks)


# ---------------------------------------------------------------------------
# Loopback Device (ESP32 Firmware Emulator)
# ---------------------------------------------------------------------------


class LoopbackDevice:
    """
    Simulates the ESP32 firmware running on the other end of the serial cable.
    """

    def __init__(self, port: LoopbackSerialPort) -> None:
        self.port = port
        self.temp_c: float = 22.5
        self.humidity_pct: float = 52.0
        self.bus_v: float = 12.0
        self.current_a: float = 1.0
        self.power_w: float = 12.0
        self.pwm_duty: float = 0.0

        self.seq_out: int = 1000
        self.link_state: LinkState = LinkState.CONNECTED
        self.watchdog_timeout_s: float = 60.0
        self.last_host_packet_time: float = time.monotonic()

        # Fault Injection Flags
        self.corrupt_next_crc: bool = False
        self.corrupt_next_framing: bool = False
        self.drop_next_ack: bool = False
        self.drop_next_pong: bool = False
        self.inject_bad_temp: bool = False
        self.command_rejection_reason: Optional[str] = None

    def process_incoming(self) -> list[dict[str, Any]]:
        """
        Read pending data sent from host, process commands/pings, and return parsed messages.
        """
        raw = self.port.device_read_all()
        if not raw:
            return []

        processed_messages: list[dict[str, Any]] = []
        lines = raw.split(b"\n")
        for line in lines:
            line = line.strip()
            if not line:
                continue

            try:
                msg = decode_frame(line)
            except (ChecksumError, FramingError, json.JSONDecodeError) as exc:
                logger.debug("LoopbackDevice dropped invalid line: %s", exc)
                continue

            msg_type = msg.get("type")
            msg_seq = msg.get("seq", 0)

            if msg_type == "cmd":
                self.last_host_packet_time = time.monotonic()
                # A valid command resumes host control
                if self.link_state == LinkState.LOCAL_THERMOSTAT:
                    self.link_state = LinkState.CONNECTED

                if self.command_rejection_reason is not None:
                    ack = {"ver": 1, "type": "ack", "seq": msg_seq, "accepted": False, "reason": self.command_rejection_reason}
                else:
                    self.pwm_duty = float(msg.get("pwm", 0.0))
                    # Recalculate simulated power
                    self.current_a = self.pwm_duty * 2.0
                    self.power_w = self.bus_v * self.current_a
                    ack = {"ver": 1, "type": "ack", "seq": msg_seq, "accepted": True, "reason": ""}

                if not self.drop_next_ack:
                    self._send_frame(ack)
                else:
                    self.drop_next_ack = False

            elif msg_type == "ping":
                # Ping probes current state without clearing LOCAL_THERMOSTAT
                pong = {"ver": 1, "type": "pong", "seq": msg_seq, "state": self.link_state.value}
                if not self.drop_next_pong:
                    self._send_frame(pong)
                else:
                    self.drop_next_pong = False

            processed_messages.append(msg)

        return processed_messages

    def send_telemetry(self) -> None:
        """Transmit an unsolicited telemetry frame to host."""
        self.seq_out += 1
        temp = 85.0 if self.inject_bad_temp else self.temp_c
        flags = {
            "temp_ok": not self.inject_bad_temp,
            "humidity_ok": True,
            "bus_v_ok": True,
            "current_ok": True,
            "power_ok": True,
            "seq_ok": True,
            "ts_ok": True,
        }
        telemetry = {
            "ver": 1,
            "type": "reading",
            "seq": self.seq_out,
            "ts_ms": int(time.time() * 1000),
            "temp_c": round(temp, 2),
            "humidity_pct": round(self.humidity_pct, 1),
            "bus_v": round(self.bus_v, 2),
            "current_a": round(self.current_a, 3),
            "power_w": round(self.power_w, 2),
            "state": self.link_state.value,
            "flags": flags,
        }
        self._send_frame(telemetry)

    def step(self, dt: float = 1.0) -> None:
        """Simulate passage of time, watchdog check, and local thermostat fallback."""
        now = time.monotonic()
        if now - self.last_host_packet_time > self.watchdog_timeout_s:
            self.link_state = LinkState.LOCAL_THERMOSTAT

        # If in LOCAL_THERMOSTAT, run bang-bang control
        if self.link_state == LinkState.LOCAL_THERMOSTAT:
            if self.temp_c > 26.0:
                self.pwm_duty = 1.0
            elif self.temp_c < 18.0:
                self.pwm_duty = 0.0
            self.current_a = self.pwm_duty * 2.0
            self.power_w = self.bus_v * self.current_a

    def trigger_watchdog_timeout(self) -> None:
        """Force watchdog timeout into LOCAL_THERMOSTAT."""
        self.last_host_packet_time = time.monotonic() - (self.watchdog_timeout_s + 10.0)
        self.link_state = LinkState.LOCAL_THERMOSTAT

    def _send_frame(self, payload: dict[str, Any]) -> None:
        payload_str = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
        payload_bytes = payload_str.encode("utf-8")
        crc = compute_crc32(payload_bytes)

        if self.corrupt_next_crc:
            crc = (crc ^ 0xDEADBEEF) & 0xFFFFFFFF
            self.corrupt_next_crc = False

        if self.corrupt_next_framing:
            raw = f"{payload_str}INVALID{crc:08x}\n".encode("utf-8")
            self.corrupt_next_framing = False
        else:
            raw = f"{payload_str}*{crc:08x}\n".encode("utf-8")

        self.port.device_write(raw)
