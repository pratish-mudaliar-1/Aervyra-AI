"""
tests/test_phase2_validation.py
--------------------------------
Phase 2 gate tests — Validator (aervyra/validation.py).

Tests that must PASS for the Phase 2 gate (validation half):
  1.  Valid reading passes all flags.
  2.  DS18B20 sentinel 85.0 rejected.
  3.  DS18B20 sentinel -127.0 rejected.
  4.  Temperature below physical minimum rejected.
  5.  Temperature above physical maximum rejected.
  6.  NaN temperature rejected.
  7.  Humidity out-of-range (low) rejected.
  8.  Humidity out-of-range (high) rejected.
  9.  Bus voltage > INA226 max rejected.
  10. Current exceeding INA226 shunt capacity rejected.
  11. Power > INA226 max rejected.
  12. Sequence non-monotonic (wrapped) rejected.
  13. Sequence gap > max_seq_gap rejected.
  14. Stale timestamp rejected.
  15. Future timestamp rejected.
  16. sensor_fault raised after N consecutive bad reads.
  17. reset() clears sensor_fault and consecutive_bad counter.
  18. First reading always passes seq check (no history).
  19. INA226 limits are derived from config (not hardcoded).
  20. ValidationResult.is_valid property consistent with flags.

Run with:   pytest tests/test_phase2_validation.py -v
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from aervyra.interfaces import DataSource, Reading
from aervyra.validation import ValidationResult, Validator


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------


def _make_ina226(
    shunt_ohm: float = 0.010,
    max_bus_v: float = 36.0,
    max_shunt_mv: float = 81.92,
):
    """Build an Ina226Config-compatible object without loading YAML."""
    from aervyra.config import Ina226Config
    return Ina226Config(
        shunt_ohm=shunt_ohm,
        max_bus_v=max_bus_v,
        max_shunt_mv=max_shunt_mv,
    )


def _make_sensor(
    ds18b20_reject_values: list[float] | None = None,
    ds18b20_min_c: float = -55.0,
    ds18b20_max_c: float = 125.0,
    dht22_min_humidity: float = 0.0,
    dht22_max_humidity: float = 100.0,
    max_bad_reads_before_fault: int = 3,
    max_seq_gap: int = 10,
    max_stale_ts_s: float = 120.0,
):
    from aervyra.config import SensorConfig
    return SensorConfig(
        ds18b20_reject_values=ds18b20_reject_values or [85.0, -127.0],
        ds18b20_min_c=ds18b20_min_c,
        ds18b20_max_c=ds18b20_max_c,
        dht22_min_humidity=dht22_min_humidity,
        dht22_max_humidity=dht22_max_humidity,
        max_bad_reads_before_fault=max_bad_reads_before_fault,
        max_seq_gap=max_seq_gap,
        max_stale_ts_s=max_stale_ts_s,
    )


def _make_validator(**kwargs) -> Validator:
    return Validator(
        sensor_cfg=_make_sensor(**{k: v for k, v in kwargs.items()
                                   if k in _make_sensor.__code__.co_varnames}),
        ina226_cfg=_make_ina226(**{k: v for k, v in kwargs.items()
                                   if k in _make_ina226.__code__.co_varnames}),
    )


def _default_validator() -> Validator:
    return Validator(sensor_cfg=_make_sensor(), ina226_cfg=_make_ina226())


def _good_reading(
    temp_c: float = 22.0,
    humidity_pct: float = 50.0,
    bus_v: float = 12.0,
    current_a: float = 0.5,
    power_w: float = 6.0,
    seq: int = 1,
    ts: datetime | None = None,
) -> Reading:
    return Reading(
        ts=ts or datetime.now(timezone.utc),
        seq=seq,
        temp_c=temp_c,
        humidity_pct=humidity_pct,
        bus_v=bus_v,
        current_a=current_a,
        power_w=power_w,
        valid_flags={  # hardware-reported flags; Validator overrides these
            "temp_ok": True, "humidity_ok": True, "bus_v_ok": True,
            "current_ok": True, "power_ok": True, "seq_ok": True, "ts_ok": True,
        },
        source=DataSource.SIMULATOR,
    )


# ---------------------------------------------------------------------------
# 1. Valid reading passes all flags
# ---------------------------------------------------------------------------


def test_valid_reading_passes_all_flags() -> None:
    v = _default_validator()
    r = _good_reading()
    result = v.validate(r)
    assert result.is_valid, f"Expected valid, got reasons: {result.reasons}"
    assert result.reasons == []


# ---------------------------------------------------------------------------
# 2 & 3. DS18B20 sentinel values
# ---------------------------------------------------------------------------


def test_sentinel_85_rejected() -> None:
    v = _default_validator()
    r = _good_reading(temp_c=85.0, seq=1)
    result = v.validate(r)
    assert not result.flags["temp_ok"]
    assert any("85" in reason for reason in result.reasons), result.reasons


def test_sentinel_minus127_rejected() -> None:
    v = _default_validator()
    r = _good_reading(temp_c=-127.0, seq=1)
    result = v.validate(r)
    assert not result.flags["temp_ok"]
    assert any("-127" in reason for reason in result.reasons), result.reasons


# ---------------------------------------------------------------------------
# 4 & 5. Temperature out of physical range
# ---------------------------------------------------------------------------


def test_temp_below_minimum_rejected() -> None:
    v = _default_validator()
    r = _good_reading(temp_c=-60.0, seq=1)  # below DS18B20 min of -55 °C
    result = v.validate(r)
    assert not result.flags["temp_ok"]


def test_temp_above_maximum_rejected() -> None:
    v = _default_validator()
    r = _good_reading(temp_c=130.0, seq=1)  # above DS18B20 max of 125 °C
    result = v.validate(r)
    assert not result.flags["temp_ok"]


# ---------------------------------------------------------------------------
# 6. NaN temperature
# ---------------------------------------------------------------------------


def test_nan_temperature_rejected() -> None:
    v = _default_validator()
    r = _good_reading(temp_c=float("nan"), seq=1)
    result = v.validate(r)
    assert not result.flags["temp_ok"]
    assert any("NaN" in reason or "nan" in reason.lower() for reason in result.reasons)


# ---------------------------------------------------------------------------
# 7 & 8. Humidity out of range
# ---------------------------------------------------------------------------


def test_humidity_too_low_rejected() -> None:
    v = _default_validator()
    r = _good_reading(humidity_pct=-1.0, seq=1)
    result = v.validate(r)
    assert not result.flags["humidity_ok"]


def test_humidity_too_high_rejected() -> None:
    v = _default_validator()
    r = _good_reading(humidity_pct=101.0, seq=1)
    result = v.validate(r)
    assert not result.flags["humidity_ok"]


# ---------------------------------------------------------------------------
# 9. Bus voltage > INA226 max
# ---------------------------------------------------------------------------


def test_bus_voltage_exceeded_rejected() -> None:
    v = _default_validator()  # max_bus_v = 36.0
    r = _good_reading(bus_v=37.0, seq=1)
    result = v.validate(r)
    assert not result.flags["bus_v_ok"]


# ---------------------------------------------------------------------------
# 10. Current exceeds INA226 shunt capacity
# ---------------------------------------------------------------------------


def test_current_exceeded_rejected() -> None:
    # shunt_ohm=0.010, max_shunt_mv=81.92 → max_current = 8.192 A
    v = _default_validator()
    r = _good_reading(current_a=9.0, seq=1)  # > 8.192 A
    result = v.validate(r)
    assert not result.flags["current_ok"], (
        f"Expected current_ok=False for 9 A (max ≈8.192 A)"
    )


# ---------------------------------------------------------------------------
# 11. Power > INA226 max
# ---------------------------------------------------------------------------


def test_power_exceeded_rejected() -> None:
    # max_power = 8.192 A * 36 V ≈ 294.9 W
    v = _default_validator()
    r = _good_reading(power_w=400.0, seq=1)
    result = v.validate(r)
    assert not result.flags["power_ok"]


def test_negative_power_rejected() -> None:
    v = _default_validator()
    r = _good_reading(power_w=-1.0, seq=1)
    result = v.validate(r)
    assert not result.flags["power_ok"]


# ---------------------------------------------------------------------------
# 12. Sequence non-monotonic
# ---------------------------------------------------------------------------


def test_sequence_non_monotonic_rejected() -> None:
    v = _default_validator()
    v.validate(_good_reading(seq=10))  # establish history
    r = _good_reading(seq=9)           # goes backwards
    result = v.validate(r)
    assert not result.flags["seq_ok"]
    # Hardware adapter uses "up" (device uptime) monotonicity checks.
    # A backwards "up" value signals device reset, not a classic seq gap.
    assert any(
        "non-monotonic" in reason
        or "monoton" in reason.lower()
        or "reset" in reason.lower()
        or "decreased" in reason.lower()
        for reason in result.reasons
    ), result.reasons


# ---------------------------------------------------------------------------
# 13. Sequence gap > max_seq_gap
# ---------------------------------------------------------------------------


def test_sequence_gap_too_large_rejected() -> None:
    v = Validator(
        sensor_cfg=_make_sensor(max_seq_gap=5),
        ina226_cfg=_make_ina226(),
    )
    v.validate(_good_reading(seq=1))
    r = _good_reading(seq=100)   # gap = 99 >> max_seq_gap=5
    result = v.validate(r)
    assert not result.flags["seq_ok"]
    assert any("gap" in reason.lower() for reason in result.reasons), result.reasons


# ---------------------------------------------------------------------------
# 14 & 15. Timestamp staleness and future
# ---------------------------------------------------------------------------


def test_stale_timestamp_rejected() -> None:
    v = _default_validator()  # max_stale_ts_s=120
    stale_ts = datetime.now(timezone.utc) - timedelta(seconds=200)
    # Use HARDWARE source: absolute wall-clock check only applies to real hardware
    r = _good_reading(ts=stale_ts, seq=1)
    r = Reading(
        ts=stale_ts, seq=1,
        temp_c=22.0, humidity_pct=50.0, bus_v=12.0,
        current_a=0.5, power_w=6.0,
        valid_flags={k: True for k in ["temp_ok","humidity_ok","bus_v_ok",
                                        "current_ok","power_ok","seq_ok","ts_ok"]},
        source=DataSource.HARDWARE,
    )
    result = v.validate(r)
    assert not result.flags["ts_ok"], (
        f"Expected ts_ok=False for 200s-old HARDWARE timestamp (max=120s)"
    )


def test_future_timestamp_rejected() -> None:
    v = _default_validator()
    future_ts = datetime.now(timezone.utc) + timedelta(seconds=200)
    # Use HARDWARE source: absolute wall-clock check only applies to real hardware
    r = Reading(
        ts=future_ts, seq=1,
        temp_c=22.0, humidity_pct=50.0, bus_v=12.0,
        current_a=0.5, power_w=6.0,
        valid_flags={k: True for k in ["temp_ok","humidity_ok","bus_v_ok",
                                        "current_ok","power_ok","seq_ok","ts_ok"]},
        source=DataSource.HARDWARE,
    )
    result = v.validate(r)
    assert not result.flags["ts_ok"], (
        f"Expected ts_ok=False for HARDWARE timestamp 200s in the future"
    )


# ---------------------------------------------------------------------------
# 16. sensor_fault after N consecutive bad reads
# ---------------------------------------------------------------------------


def test_sensor_fault_after_n_consecutive_bad_reads() -> None:
    n = 3
    v = Validator(
        sensor_cfg=_make_sensor(max_bad_reads_before_fault=n),
        ina226_cfg=_make_ina226(),
    )
    assert not v.is_sensor_fault

    for i in range(n - 1):
        v.validate(_good_reading(temp_c=85.0, seq=i + 1))  # bad: sentinel
        assert not v.is_sensor_fault, f"Fault triggered too early at step {i+1}"

    # nth bad read → fault
    v.validate(_good_reading(temp_c=85.0, seq=n))
    assert v.is_sensor_fault, "sensor_fault should be True after N consecutive bad reads"


# ---------------------------------------------------------------------------
# 17. reset() clears fault state
# ---------------------------------------------------------------------------


def test_reset_clears_sensor_fault() -> None:
    v = Validator(
        sensor_cfg=_make_sensor(max_bad_reads_before_fault=2),
        ina226_cfg=_make_ina226(),
    )
    v.validate(_good_reading(temp_c=85.0, seq=1))
    v.validate(_good_reading(temp_c=85.0, seq=2))
    assert v.is_sensor_fault

    v.reset()
    assert not v.is_sensor_fault
    assert v.consecutive_bad_count == 0

    # Now a good read should pass
    result = v.validate(_good_reading(seq=3))
    assert result.is_valid


# ---------------------------------------------------------------------------
# 18. First reading: no history → seq always passes
# ---------------------------------------------------------------------------


def test_first_reading_seq_always_passes() -> None:
    v = _default_validator()
    for start_seq in [1, 500, 9999]:
        v2 = _default_validator()
        result = v2.validate(_good_reading(seq=start_seq))
        assert result.flags["seq_ok"], (
            f"First reading should always pass seq check, seq={start_seq}"
        )


# ---------------------------------------------------------------------------
# 19. INA226 limits derived from config (not hardcoded)
# ---------------------------------------------------------------------------


def test_ina226_limits_from_config() -> None:
    """
    With a smaller shunt (0.001 Ω), the max current is 81.92 A.
    With the default shunt (0.010 Ω), the max current is 8.192 A.
    Both must be handled correctly by the Validator.
    """
    # Tiny shunt → large max current (81.92 mV / 0.001 Ω = 81.92 A)
    v_large = Validator(
        sensor_cfg=_make_sensor(),
        ina226_cfg=_make_ina226(shunt_ohm=0.001),
    )
    r = _good_reading(current_a=50.0, seq=1)  # valid with tiny shunt
    result = v_large.validate(r)
    assert result.flags["current_ok"], (
        f"50 A should be valid with 0.001 Ω shunt (max≈81.92 A)"
    )

    # Default shunt → 50 A is OVER limit (max≈8.192 A)
    v_small = _default_validator()
    result2 = v_small.validate(_good_reading(current_a=50.0, seq=1))
    assert not result2.flags["current_ok"], (
        f"50 A should be INVALID with 0.010 Ω shunt (max≈8.192 A)"
    )


# ---------------------------------------------------------------------------
# 20. ValidationResult.is_valid consistent with flags
# ---------------------------------------------------------------------------


def test_is_valid_consistent_with_flags() -> None:
    """is_valid must be True iff ALL flags are True."""
    v = _default_validator()

    # All good
    r_good = _good_reading(seq=1)
    res_good = v.validate(r_good)
    assert res_good.is_valid == all(res_good.flags.values())

    # One bad
    r_bad = _good_reading(temp_c=85.0, seq=2)
    res_bad = v.validate(r_bad)
    assert res_bad.is_valid == all(res_bad.flags.values())
    assert not res_bad.is_valid  # sanity
