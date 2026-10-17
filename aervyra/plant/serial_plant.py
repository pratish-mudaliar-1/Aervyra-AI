"""
aervyra/plant/serial_plant.py
------------------------------
Hardware serial adapter implementing PlantInterface for ESP32 DevKit v1.

Protocol:
    Newline-delimited UTF-8 JSON with asterisk-delimited IEEE 802.3 CRC32:
    <json_payload>*<crc32_hex>\n

    Example:
        {"ver":1,"type":"cmd","seq":42,"pwm":0.65}*27128473\n

Features:
    - Robust framing parser and CRC32 error detection.
    - Full PlantInterface compliance (read, send, heartbeat, close).
    - Packet and error statistics (crc_errors, framing_errors, timeouts, dropped_packets).
    - Stream injection support for virtual loopback testing and physical COM/TTY ports.
    - Hardware link state tracking and recovery.
"""

from __future__ import annotations

import json
import logging
import time
import zlib
from datetime import datetime, timezone
from typing import Any, Optional

from aervyra.config import SerialConfig
from aervyra.interfaces import (
    Ack,
    Command,
    DataSource,
    LinkState,
    PlantInterface,
    Reading,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Framing & CRC Exceptions
# ---------------------------------------------------------------------------


class FramingError(Exception):
    """Raised when serial line framing does not match <payload>*<crc>\\n."""


class ChecksumError(Exception):
    """Raised when CRC32 checksum does not match payload bytes."""


# ---------------------------------------------------------------------------
# Framing Utility Functions
# ---------------------------------------------------------------------------


def compute_crc32(payload_bytes: bytes) -> int:
    """Compute standard IEEE 802.3 CRC32 checksum as unsigned 32-bit integer."""
    return zlib.crc32(payload_bytes) & 0xFFFFFFFF


def encode_frame(payload: dict[str, Any]) -> bytes:
    """
    Encode dictionary to newline-delimited JSON frame with CRC32 checksum.
    Format: <compact_json>*<8_hex_digits>\\n
    """
    payload_str = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    payload_bytes = payload_str.encode("utf-8")
    crc = compute_crc32(payload_bytes)
    return f"{payload_str}*{crc:08x}\n".encode("utf-8")


def decode_frame(raw_line: bytes | str) -> dict[str, Any]:
    """
    Decode raw line, verify CRC32, and parse JSON payload.

    Raises:
        FramingError: If line lacks single asterisk delimiter or contains invalid characters.
        ChecksumError: If computed CRC32 does not match provided checksum.
        json.JSONDecodeError: If payload cannot be parsed as JSON.
    """
    if isinstance(raw_line, bytes):
        try:
            line_str = raw_line.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise FramingError(f"UTF-8 decode failed: {exc}") from exc
    else:
        line_str = raw_line

    line_str = line_str.strip()
    if not line_str:
        raise FramingError("Empty frame received")

    parts = line_str.split("*")
    if len(parts) != 2:
        raise FramingError(f"Expected single '*' checksum delimiter, got {len(parts)-1} in: {line_str[:50]}")

    payload_str, crc_str = parts[0], parts[1].strip()
    payload_bytes = payload_str.encode("utf-8")

    try:
        expected_crc = int(crc_str, 16)
    except ValueError as exc:
        raise FramingError(f"Invalid hex CRC '{crc_str}'") from exc

    actual_crc = compute_crc32(payload_bytes)
    if actual_crc != expected_crc:
        raise ChecksumError(
            f"CRC32 mismatch: expected 0x{expected_crc:08x}, computed 0x{actual_crc:08x}"
        )

    return json.loads(payload_str)


# ---------------------------------------------------------------------------
# Serial Plant Implementation
# ---------------------------------------------------------------------------


class SerialPlant(PlantInterface):
    """
    Serial communications adapter for the ESP32 microcontroller.
    Implements PlantInterface for physical or loopback hardware.
    """

    PROTOCOL_VERSION: int = 1

    def __init__(
        self,
        config: Optional[SerialConfig] = None,
        port: Optional[str] = None,
        baud_rate: int = 115200,
        timeout_s: float = 2.0,
        reconnect_interval_s: float = 5.0,
        max_reconnect_attempts: int = 3,
        serial_stream: Any = None,
    ) -> None:
        if config is not None:
            self.port = config.port
            self.baud_rate = config.baud_rate
            self.timeout_s = config.timeout_s
            self.reconnect_interval_s = config.reconnect_interval_s
            self.max_reconnect_attempts = config.max_reconnect_attempts
        else:
            self.port = port or "COM3"
            self.baud_rate = baud_rate
            self.timeout_s = timeout_s
            self.reconnect_interval_s = reconnect_interval_s
            self.max_reconnect_attempts = max_reconnect_attempts

        self._stream: Any = serial_stream
        self._owns_stream: bool = serial_stream is None
        self._connected: bool = False
        self._last_link_state: LinkState = LinkState.HEARTBEAT_LOST
        self._last_successful_rx_ts: float = 0.0
        self._last_seq_sent: int = 0
        self._last_seq_received: int = 0

        # Diagnostics & Error Accounting
        self.stats: dict[str, int] = {
            "packets_sent": 0,
            "packets_received": 0,
            "crc_errors": 0,
            "framing_errors": 0,
            "timeouts": 0,
            "dropped_packets": 0,
            "reconnects": 0,
        }

        if self._stream is not None:
            self._connected = getattr(self._stream, "is_open", True)
            if self._connected:
                self._last_link_state = LinkState.CONNECTED

    # -----------------------------------------------------------------------
    # Connection Management
    # -----------------------------------------------------------------------

    def connect(self) -> bool:
        """
        Open or re-open the serial port.
        Returns True if connected successfully, False otherwise.
        """
        if self._stream is not None and getattr(self._stream, "is_open", True):
            self._connected = True
            return True

        if not self._owns_stream:
            self._connected = False
            return False

        try:
            import serial  # lazy import
            self._stream = serial.Serial(
                port=self.port,
                baudrate=self.baud_rate,
                timeout=self.timeout_s,
                write_timeout=self.timeout_s,
            )
            self._connected = self._stream.is_open
            self.stats["reconnects"] += 1
            logger.info("Connected to serial port %s at %d baud", self.port, self.baud_rate)
            return self._connected
        except Exception as exc:
            logger.warning("Failed to open serial port %s: %s", self.port, exc)
            self._connected = False
            self._stream = None
            return False

    def close(self) -> None:
        """Close the serial connection. Idempotent."""
        if self._stream is not None:
            try:
                if hasattr(self._stream, "close"):
                    self._stream.close()
            except Exception as exc:
                logger.debug("Error closing serial stream: %s", exc)
            if self._owns_stream:
                self._stream = None
        self._connected = False
        self._last_link_state = LinkState.HEARTBEAT_LOST

    # -----------------------------------------------------------------------
    # PlantInterface implementation
    # -----------------------------------------------------------------------

    def read(self) -> Reading:
        """
        Block until a new Reading is available from ESP32, then return it.
        If timeout occurs or framing/CRC errors happen, returns Reading marked invalid.
        """
        if not self._connected and not self.connect():
            return self._make_error_reading("Disconnected: cannot connect to serial port")

        start_time = time.monotonic()
        while time.monotonic() - start_time < self.timeout_s:
            try:
                line = self._stream.readline()
            except Exception as exc:
                logger.error("Serial read exception on %s: %s", self.port, exc)
                self.stats["timeouts"] += 1
                self.close()
                return self._make_error_reading(f"Serial read error: {exc}")

            if not line:
                # Timeout on readline
                continue

            try:
                msg = decode_frame(line)
            except ChecksumError as exc:
                self.stats["crc_errors"] += 1
                self.stats["dropped_packets"] += 1
                logger.warning("Serial checksum error: %s", exc)
                continue
            except FramingError as exc:
                self.stats["framing_errors"] += 1
                self.stats["dropped_packets"] += 1
                logger.warning("Serial framing error: %s", exc)
                continue
            except json.JSONDecodeError as exc:
                self.stats["framing_errors"] += 1
                self.stats["dropped_packets"] += 1
                logger.warning("Serial JSON decode error: %s", exc)
                continue

            self.stats["packets_received"] += 1
            msg_type = msg.get("type")

            if msg_type == "reading":
                return self._parse_reading_payload(msg)
            elif msg_type == "ack":
                # Stored for send() method if async; ignored during read()
                logger.debug("Received unexpected ack in read(): %s", msg)
            elif msg_type == "pong":
                # Heartbeat reply
                self._update_link_state_from_pong(msg)

        self.stats["timeouts"] += 1
        return self._make_error_reading("Timeout waiting for telemetry frame")

    def send(self, command: Command) -> Ack:
        """
        Transmit a Command frame to ESP32 and await Ack.
        Returns Ack(accepted=False, reason=...) on failure or rejection.
        """
        if not self._connected and not self.connect():
            return Ack(
                ts=datetime.now(timezone.utc),
                seq=command.seq,
                accepted=False,
                reason="Serial port disconnected",
            )

        payload = {
            "ver": self.PROTOCOL_VERSION,
            "type": "cmd",
            "seq": command.seq,
            "pwm": round(command.pwm_duty, 4),
            "ts": command.ts.timestamp(),
        }
        if command.setpoint_c is not None:
            payload["setpoint_c"] = round(command.setpoint_c, 2)

        frame = encode_frame(payload)

        try:
            self._stream.write(frame)
            if hasattr(self._stream, "flush"):
                self._stream.flush()
            self.stats["packets_sent"] += 1
            self._last_seq_sent = command.seq
        except Exception as exc:
            logger.error("Failed to write command to serial port: %s", exc)
            self.close()
            return Ack(
                ts=datetime.now(timezone.utc),
                seq=command.seq,
                accepted=False,
                reason=f"Write error: {exc}",
            )

        # Wait for Ack response
        start_t = time.monotonic()
        while time.monotonic() - start_t < self.timeout_s:
            try:
                line = self._stream.readline()
            except Exception as exc:
                self.stats["timeouts"] += 1
                return Ack(
                    ts=datetime.now(timezone.utc),
                    seq=command.seq,
                    accepted=False,
                    reason=f"Read error while awaiting ack: {exc}",
                )

            if not line:
                continue

            try:
                msg = decode_frame(line)
            except (ChecksumError, FramingError, json.JSONDecodeError):
                self.stats["dropped_packets"] += 1
                continue

            self.stats["packets_received"] += 1
            if msg.get("type") == "ack":
                ack_seq = msg.get("seq", -1)
                accepted = bool(msg.get("accepted", False))
                reason = str(msg.get("reason", ""))
                if ack_seq == command.seq:
                    return Ack(
                        ts=datetime.now(timezone.utc),
                        seq=ack_seq,
                        accepted=accepted,
                        reason=reason,
                    )
            elif msg.get("type") == "reading":
                # Stash or ignore intermediate reading while waiting for ack
                pass

        self.stats["timeouts"] += 1
        return Ack(
            ts=datetime.now(timezone.utc),
            seq=command.seq,
            accepted=False,
            reason="Timeout waiting for command acknowledgement",
        )

    def heartbeat(self) -> LinkState:
        """
        Query link state by transmitting a ping frame.
        """
        if not self._connected and not self.connect():
            self._last_link_state = LinkState.HEARTBEAT_LOST
            return LinkState.HEARTBEAT_LOST

        ping_seq = self._last_seq_sent + 1
        payload = {
            "ver": self.PROTOCOL_VERSION,
            "type": "ping",
            "seq": ping_seq,
        }
        frame = encode_frame(payload)

        try:
            self._stream.write(frame)
            if hasattr(self._stream, "flush"):
                self._stream.flush()
            self.stats["packets_sent"] += 1
        except Exception:
            self.close()
            self._last_link_state = LinkState.HEARTBEAT_LOST
            return LinkState.HEARTBEAT_LOST

        start_t = time.monotonic()
        while time.monotonic() - start_t < self.timeout_s:
            try:
                line = self._stream.readline()
            except Exception:
                break

            if not line:
                continue

            try:
                msg = decode_frame(line)
            except (ChecksumError, FramingError, json.JSONDecodeError):
                self.stats["dropped_packets"] += 1
                continue

            self.stats["packets_received"] += 1
            if msg.get("type") == "pong" and msg.get("seq") == ping_seq:
                self._last_successful_rx_ts = time.monotonic()
                state_str = msg.get("state", "CONNECTED")
                if state_str == LinkState.LOCAL_THERMOSTAT.value:
                    self._last_link_state = LinkState.LOCAL_THERMOSTAT
                else:
                    self._last_link_state = LinkState.CONNECTED
                return self._last_link_state

        self.stats["timeouts"] += 1
        self._last_link_state = LinkState.HEARTBEAT_LOST
        return LinkState.HEARTBEAT_LOST

    # -----------------------------------------------------------------------
    # Internal Helpers
    # -----------------------------------------------------------------------

    def _update_link_state_from_pong(self, msg: dict[str, Any]) -> None:
        state_str = msg.get("state", "CONNECTED")
        if state_str == LinkState.LOCAL_THERMOSTAT.value:
            self._last_link_state = LinkState.LOCAL_THERMOSTAT
        else:
            self._last_link_state = LinkState.CONNECTED

    def _parse_reading_payload(self, msg: dict[str, Any]) -> Reading:
        now = datetime.now(timezone.utc)
        seq = int(msg.get("seq", self._last_seq_received + 1))
        self._last_seq_received = seq
        self._last_successful_rx_ts = time.monotonic()

        temp_c = float(msg.get("temp_c", 0.0))
        humidity_pct = float(msg.get("humidity_pct", 0.0))
        bus_v = float(msg.get("bus_v", 0.0))
        current_a = float(msg.get("current_a", 0.0))
        power_w = float(msg.get("power_w", bus_v * current_a))

        # Flags transmitted by firmware or computed
        flags = msg.get("flags")
        if isinstance(flags, dict):
            valid_flags = {
                "temp_ok": bool(flags.get("temp_ok", True)),
                "humidity_ok": bool(flags.get("humidity_ok", True)),
                "bus_v_ok": bool(flags.get("bus_v_ok", True)),
                "current_ok": bool(flags.get("current_ok", True)),
                "power_ok": bool(flags.get("power_ok", True)),
                "seq_ok": bool(flags.get("seq_ok", True)),
                "ts_ok": bool(flags.get("ts_ok", True)),
            }
        else:
            valid_flags = {
                "temp_ok": -55.0 <= temp_c <= 125.0 and temp_c not in (85.0, -127.0),
                "humidity_ok": 0.0 <= humidity_pct <= 100.0,
                "bus_v_ok": 0.0 <= bus_v <= 36.0,
                "current_ok": current_a >= 0.0,
                "power_ok": power_w >= 0.0,
                "seq_ok": True,
                "ts_ok": True,
            }

        return Reading(
            ts=now,
            seq=seq,
            temp_c=temp_c,
            humidity_pct=humidity_pct,
            bus_v=bus_v,
            current_a=current_a,
            power_w=power_w,
            valid_flags=valid_flags,
            source=DataSource.HARDWARE,
        )

    def _make_error_reading(self, reason: str) -> Reading:
        now = datetime.now(timezone.utc)
        return Reading(
            ts=now,
            seq=self._last_seq_received,
            temp_c=0.0,
            humidity_pct=0.0,
            bus_v=0.0,
            current_a=0.0,
            power_w=0.0,
            valid_flags={
                "temp_ok": False,
                "humidity_ok": False,
                "bus_v_ok": False,
                "current_ok": False,
                "power_ok": False,
                "seq_ok": False,
                "ts_ok": False,
            },
            source=DataSource.HARDWARE,
        )
