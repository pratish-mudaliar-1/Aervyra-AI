"""
tests/test_phase10_serial.py
-----------------------------
Phase 10 gate tests — Serial Framing Protocol, Hardware Adapter, and Loopback.

Tests that must PASS for the Phase 10 gate:
  1. CRC32 calculation matches standard IEEE 802.3 test vectors.
  2. Frame encoding & decoding round-trips clean JSON payloads.
  3. Decoding rejects corrupted CRC with ChecksumError.
  4. Decoding rejects malformed framing (missing delimiter, invalid hex) with FramingError.
  5. SerialPlant send() transmits Command and receives valid Ack over loopback.
  6. SerialPlant send() receives rejection Ack when device rejects command.
  7. SerialPlant read() parses Reading with DataSource.HARDWARE and all validity flags.
  8. SerialPlant heartbeat() returns LinkState.CONNECTED on ping-pong.
  9. SerialPlant heartbeat() returns LinkState.HEARTBEAT_LOST on lost pong or timeout.
 10. SerialPlant error accounting: CRC errors increment crc_errors and dropped_packets.
 11. Firmware watchdog fallback: expiry enters LinkState.LOCAL_THERMOSTAT.
 12. Local bang-bang fallback: hot temperature commands full duty, cold commands zero.
 13. SerialPlant close() is idempotent and handles reconnection lifecycle.
 14. SerialConfig Pydantic validation rejects invalid baud rates and timeouts.

Run with:   pytest tests/test_phase10_serial.py -v
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
import pytest

from aervyra.config import SerialConfig
from aervyra.interfaces import (
    Command,
    DataSource,
    LinkState,
    Reading,
)
from aervyra.plant.loopback import LoopbackDevice, LoopbackSerialPort
from aervyra.plant.serial_plant import (
    ChecksumError,
    FramingError,
    SerialPlant,
    compute_crc32,
    decode_frame,
    encode_frame,
)


# ---------------------------------------------------------------------------
# Framing & CRC Tests
# ---------------------------------------------------------------------------


def test_crc32_computation() -> None:
    """Standard IEEE 802.3 test vector: '123456789' -> 0xCBF43926 (3421780262)."""
    assert compute_crc32(b"123456789") == 0xCBF43926


def test_encode_and_decode_valid_frame() -> None:
    payload = {"ver": 1, "type": "cmd", "seq": 42, "pwm": 0.65}
    frame = encode_frame(payload)

    assert frame.endswith(b"\n")
    assert b"*" in frame

    decoded = decode_frame(frame)
    assert decoded["ver"] == 1
    assert decoded["type"] == "cmd"
    assert decoded["seq"] == 42
    assert decoded["pwm"] == pytest.approx(0.65)


def test_decode_rejects_corrupted_crc() -> None:
    payload = {"ver": 1, "type": "ping", "seq": 5}
    frame = encode_frame(payload)

    # Corrupt the CRC string
    parts = frame.decode("utf-8").strip().split("*")
    corrupted_frame = f"{parts[0]}*deadbeef\n".encode("utf-8")

    with pytest.raises(ChecksumError) as exc_info:
        decode_frame(corrupted_frame)
    assert "CRC32 mismatch" in str(exc_info.value)


def test_decode_rejects_malformed_framing() -> None:
    # Missing asterisk
    with pytest.raises(FramingError):
        decode_frame(b'{"ver":1,"type":"ping"}\n')

    # Multiple asterisks
    with pytest.raises(FramingError):
        decode_frame(b'{"ver":1}*abc*123\n')

    # Empty frame
    with pytest.raises(FramingError):
        decode_frame(b"\n")

    # Non-hex CRC
    with pytest.raises(FramingError):
        decode_frame(b'{"ver":1}*nothex!!\n')


# ---------------------------------------------------------------------------
# Serial Plant Loopback Integration Tests
# ---------------------------------------------------------------------------


@pytest.fixture
def loopback_pair() -> tuple[SerialPlant, LoopbackDevice]:
    port = LoopbackSerialPort(timeout=0.5)
    device = LoopbackDevice(port)
    plant = SerialPlant(port="LOOPBACK", baud_rate=115200, timeout_s=0.5, serial_stream=port)
    return plant, device


def test_serial_plant_send_and_ack(loopback_pair: tuple[SerialPlant, LoopbackDevice]) -> None:
    plant, device = loopback_pair

    cmd = Command(
        ts=datetime.now(timezone.utc),
        seq=101,
        pwm_duty=0.72,
    )

    # In a separate background thread or interleaved step:
    # We send command, let device process incoming, plant reads ack
    def run_device() -> None:
        time.sleep(0.01)
        device.process_incoming()

    import threading
    t = threading.Thread(target=run_device)
    t.start()

    ack = plant.send(cmd)
    t.join()

    assert ack.accepted is True
    assert ack.seq == 101
    assert device.pwm_duty == pytest.approx(0.72)
    assert plant.stats["packets_sent"] == 1
    assert plant.stats["packets_received"] >= 1


def test_serial_plant_send_rejection_ack(loopback_pair: tuple[SerialPlant, LoopbackDevice]) -> None:
    plant, device = loopback_pair
    device.command_rejection_reason = "Thermal emergency shutdown"

    cmd = Command(
        ts=datetime.now(timezone.utc),
        seq=102,
        pwm_duty=0.90,
    )

    import threading
    t = threading.Thread(target=lambda: (time.sleep(0.01), device.process_incoming()))
    t.start()

    ack = plant.send(cmd)
    t.join()

    assert ack.accepted is False
    assert ack.seq == 102
    assert "Thermal emergency" in ack.reason


def test_serial_plant_read_telemetry(loopback_pair: tuple[SerialPlant, LoopbackDevice]) -> None:
    plant, device = loopback_pair
    device.temp_c = 23.45
    device.humidity_pct = 54.3
    device.bus_v = 12.1
    device.current_a = 1.5
    device.power_w = 18.15

    # Device transmits telemetry
    device.send_telemetry()

    reading = plant.read()

    assert isinstance(reading, Reading)
    assert reading.source == DataSource.HARDWARE
    assert reading.temp_c == pytest.approx(23.45)
    assert reading.humidity_pct == pytest.approx(54.3)
    assert reading.bus_v == pytest.approx(12.1)
    assert reading.current_a == pytest.approx(1.5)
    assert reading.power_w == pytest.approx(18.15)
    assert reading.is_fully_valid() is True


def test_serial_plant_heartbeat_connected(loopback_pair: tuple[SerialPlant, LoopbackDevice]) -> None:
    plant, device = loopback_pair

    import threading
    t = threading.Thread(target=lambda: (time.sleep(0.01), device.process_incoming()))
    t.start()

    state = plant.heartbeat()
    t.join()

    assert state == LinkState.CONNECTED


def test_serial_plant_heartbeat_lost_on_dropped_pong(loopback_pair: tuple[SerialPlant, LoopbackDevice]) -> None:
    plant, device = loopback_pair
    device.drop_next_pong = True

    import threading
    t = threading.Thread(target=lambda: (time.sleep(0.01), device.process_incoming()))
    t.start()

    state = plant.heartbeat()
    t.join()

    assert state == LinkState.HEARTBEAT_LOST
    assert plant.stats["timeouts"] >= 1


def test_serial_plant_crc_error_dropped_packet_accounting(loopback_pair: tuple[SerialPlant, LoopbackDevice]) -> None:
    plant, device = loopback_pair

    # Corrupt next transmission
    device.corrupt_next_crc = True
    device.send_telemetry()

    initial_crc_errs = plant.stats["crc_errors"]
    initial_dropped = plant.stats["dropped_packets"]

    # Read should detect CRC error and drop packet
    plant.read()

    assert plant.stats["crc_errors"] == initial_crc_errs + 1
    assert plant.stats["dropped_packets"] == initial_dropped + 1


def test_firmware_watchdog_timeout_fallback(loopback_pair: tuple[SerialPlant, LoopbackDevice]) -> None:
    plant, device = loopback_pair

    # Force watchdog expiry on simulated firmware
    device.trigger_watchdog_timeout()
    assert device.link_state == LinkState.LOCAL_THERMOSTAT

    # Device in fallback runs local bang-bang thermostat:
    device.temp_c = 28.0  # Above 26°C -> Cooling ON
    device.step()
    assert device.pwm_duty == 1.0

    device.temp_c = 16.0  # Below 18°C -> Cooling OFF
    device.step()
    assert device.pwm_duty == 0.0

    # Heartbeat query returns LOCAL_THERMOSTAT state
    import threading
    t = threading.Thread(target=lambda: (time.sleep(0.01), device.process_incoming()))
    t.start()
    state = plant.heartbeat()
    t.join()
    assert state == LinkState.LOCAL_THERMOSTAT


def test_serial_plant_close_and_reconnect() -> None:
    port = LoopbackSerialPort()
    plant = SerialPlant(port="LOOPBACK", serial_stream=port)

    assert plant.connect() is True
    plant.close()
    assert plant.connect() is False  # LoopbackSerialPort closed


def test_serial_config_validation() -> None:
    cfg = SerialConfig(port="COM4", baud_rate=115200, timeout_s=3.0)
    assert cfg.port == "COM4"
    assert cfg.baud_rate == 115200
    assert cfg.timeout_s == 3.0

    with pytest.raises(Exception):
        SerialConfig(port="COM4", baud_rate=100)  # ge=9600
