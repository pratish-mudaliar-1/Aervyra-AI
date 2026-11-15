"""
tests/test_reading_v2.py
------------------------
Gate R2 tests: Reading v2 parsing, field contracts, and validation rules.

These tests MUST BE ABLE TO FAIL. Never weaken a test to make it pass.
"""

from __future__ import annotations

import math
import pytest
from datetime import datetime, timezone

from tests.fake_device_server import (
    FakeDeviceServer, NOMINAL_PAYLOAD, FAULT_PAYLOADS,
    RH_NULL_PAYLOAD, DS18B20_SENTINEL_85, DS18B20_SENTINEL_127,
    RESET_PAYLOAD_BEFORE, RESET_PAYLOAD_AFTER,
)
from aervyra.plant.http_plant import HttpPlant
from aervyra.interfaces import Command, LinkState, Reading
from aervyra.validation import Validator
from aervyra.config import SensorConfig, Ina219Config


@pytest.fixture
def fake_server():
    srv = FakeDeviceServer()
    srv.start()
    yield srv
    srv.stop()


@pytest.fixture
def plant(fake_server):
    p = HttpPlant(
        device_id="test_device",
        base_url=f"http://127.0.0.1:{fake_server.port}/data",
        http_timeout_ms=500,
        actuation_enabled=False,
    )
    yield p
    p.close()


# ---------------------------------------------------------------------------
# 1. Parse nominal JSON into exact Reading v2 fields
# ---------------------------------------------------------------------------

def test_nominal_reading_fields(plant, fake_server) -> None:
    """Parse the sample JSON into exact Reading v2 fields."""
    fake_server.set_payload(NOMINAL_PAYLOAD)
    r = plant.read()

    assert r.device_id == "test_device"
    assert r.source == "hardware"
    assert r.t_cold == pytest.approx(24.1)
    assert r.t_hot == pytest.approx(41.6)
    assert r.t_amb == pytest.approx(30.2)
    assert r.rh == pytest.approx(55.0)
    assert r.v == pytest.approx(11.9)
    assert r.i == pytest.approx(2.35)
    assert r.p == pytest.approx(27.97)
    assert r.wh == pytest.approx(1.482)
    assert r.duty == 100
    assert r.mode == 2
    assert r.on == 1
    assert r.fault == 0
    assert r.fault_name == "ok"
    assert r.rpm == 2150
    assert r.up == 312
    assert r.delta_t == pytest.approx(41.6 - 24.1)
    assert r.poll_latency_ms >= 0.0
    assert r.segment_id
    assert r.ts_host_request <= r.ts <= r.ts_host_response


# ---------------------------------------------------------------------------
# 2. rh null stays null — never zeroed, never forward-filled
# ---------------------------------------------------------------------------

def test_rh_null_stays_null(plant, fake_server) -> None:
    """rh=null in JSON must map to rh=None in Reading, never 0."""
    fake_server.set_payload(RH_NULL_PAYLOAD)
    r = plant.read()
    assert r.rh is None, f"rh must be None for null JSON, got {r.rh}"
    assert r.valid_flags["rh_ok"] is True, "null rh is valid (no reading yet)"


# ---------------------------------------------------------------------------
# 3. DS18B20 sentinel values rejected
# ---------------------------------------------------------------------------

def test_ds18b20_sentinel_85_flagged(plant, fake_server) -> None:
    """t_cold=85.0 (DS18B20 power-on sentinel) must be flagged invalid."""
    fake_server.set_payload(DS18B20_SENTINEL_85)
    r = plant.read()
    assert r.valid_flags["t_cold_ok"] is False, "85.0 must be flagged invalid"


def test_ds18b20_sentinel_127_flagged(plant, fake_server) -> None:
    """t_hot=-127.0 (DS18B20 read-failure sentinel) must be flagged invalid."""
    fake_server.set_payload(DS18B20_SENTINEL_127)
    r = plant.read()
    assert r.valid_flags["t_hot_ok"] is False, "-127.0 must be flagged invalid"


# ---------------------------------------------------------------------------
# 4. Fault codes mapped and surfaced
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fault_code,expected_name", [
    (1, "probe_missing"),
    (2, "hot_side_overtemp"),
    (3, "over_current"),
    (4, "fan_not_spinning"),
    (5, "ina219_not_found"),
])
def test_fault_codes_mapped(plant, fake_server, fault_code, expected_name) -> None:
    """Each fault code must map to its human-readable name and set fault_ok=False."""
    fake_server.set_payload(FAULT_PAYLOADS[fault_code])
    r = plant.read()
    assert r.fault == fault_code
    assert r.fault_name == expected_name
    assert r.valid_flags["fault_ok"] is False
    assert any(str(fault_code) in reason or expected_name in reason
               for reason in r.rejection_reasons), \
        f"Fault {fault_code} not in rejection_reasons: {r.rejection_reasons}"


# ---------------------------------------------------------------------------
# 5. ESP32 reset detection: up/wh drop starts new segment, wh_delta never negative
# ---------------------------------------------------------------------------

def test_reset_detection_new_segment(plant, fake_server) -> None:
    """up decrease must start a new segment_id."""
    fake_server.set_payload(RESET_PAYLOAD_BEFORE)
    r1 = plant.read()
    seg1 = r1.segment_id

    fake_server.set_payload(RESET_PAYLOAD_AFTER)
    r2 = plant.read()
    seg2 = r2.segment_id

    assert seg1 != seg2, "New segment_id must be generated on reset"


def test_wh_delta_never_negative_or_spanning_reset(plant, fake_server) -> None:
    """wh_delta_corrected must be 0 at the reset boundary, never negative."""
    fake_server.set_payload(RESET_PAYLOAD_BEFORE)
    plant.read()

    fake_server.set_payload(RESET_PAYLOAD_AFTER)
    r = plant.read()
    assert r.wh_delta_corrected >= 0.0
    assert r.wh_delta_corrected == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# 6. Stale duplicate detection
# ---------------------------------------------------------------------------

def test_stale_detection_when_up_unchanged(plant, fake_server) -> None:
    """is_stale=True when up does not advance between polls."""
    fake_server.set_payload(NOMINAL_PAYLOAD)
    r1 = plant.read()
    assert r1.is_stale is False

    fake_server.set_payload(NOMINAL_PAYLOAD)
    r2 = plant.read()
    assert r2.is_stale is True, "Same up value must set is_stale=True"


# ---------------------------------------------------------------------------
# 7. Actuation refused while actuation_enabled=False
# ---------------------------------------------------------------------------

def test_actuation_refused_in_shadow_mode(plant) -> None:
    """send() must refuse and log when actuation_enabled=False."""
    cmd = Command(
        ts=datetime.now(timezone.utc),
        seq=1,
        mode="full",
    )
    ack = plant.send(cmd)
    assert ack.accepted is False
    assert "shadow mode" in ack.reason.lower()


# ---------------------------------------------------------------------------
# 8. HTTP timeout returns error reading
# ---------------------------------------------------------------------------

def test_http_timeout_returns_error_reading() -> None:
    """When server is unreachable, read() must return a Reading with rejection reasons."""
    p = HttpPlant(
        device_id="offline_test",
        base_url="http://127.0.0.1:19999/data",
        http_timeout_ms=100,
        actuation_enabled=False,
    )
    r = p.read()
    assert len(r.rejection_reasons) > 0
    assert math.isnan(r.t_cold)
    p.close()
