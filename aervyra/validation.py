"""
aervyra/validation.py
---------------------
Sensor validation layer.

Design rules:
  - NEVER silently accept bad data. Every rejection has a named reason.
  - The Validator is STATEFUL: it tracks sequence numbers, timestamps and
    consecutive bad-read counts across calls.
  - sensor_fault is raised after N consecutive bad reads (config-driven).
  - Power limits are derived from the INA226 datasheet values (max_shunt_mv,
    max_bus_v) and the measured shunt_ohm from config — never hardcoded.
  - Validation runs on EVERY reading before it enters the agent or model.

ValidationResult is the authoritative source of per-signal validity.
The agent always uses ValidationResult.flags, not Reading.valid_flags.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from aervyra.config import Ina226Config, SensorConfig
from aervyra.interfaces import Reading


# ---------------------------------------------------------------------------
# ValidationResult
# ---------------------------------------------------------------------------


@dataclass
class ValidationResult:
    """
    Result of validating a single Reading.

    flags       : per-signal validity dict (same keys as Reading.valid_flags)
    reasons     : list of human-readable failure descriptions (empty if valid)
    sensor_fault: True when consecutive bad-read count >= threshold
    is_valid    : True only when all flags are True
    """
    flags: dict[str, bool]
    reasons: list[str]
    sensor_fault: bool

    @property
    def is_valid(self) -> bool:
        return all(self.flags.values())


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------


class Validator:
    """
    Stateful sensor validator.

    Parameters
    ----------
    sensor_cfg  : SensorConfig from the loaded AervyraConfig
    ina226_cfg  : Ina226Config from the loaded AervyraConfig
    """

    def __init__(
        self,
        sensor_cfg: SensorConfig,
        ina226_cfg: Ina226Config,
    ) -> None:
        self._sc = sensor_cfg
        self._ic = ina226_cfg

        # Derived INA226 limits (datasheet-based, from config values)
        # max current = max_differential_voltage / shunt_resistance
        self._max_current_a: float = (
            self._ic.max_shunt_mv / 1000.0
        ) / self._ic.shunt_ohm
        # max power = max_current * max_bus_v
        self._max_power_w: float = self._max_current_a * self._ic.max_bus_v

        # Stateful tracking
        self._last_seq: Optional[int] = None
        self._last_ts: Optional[datetime] = None
        self._consecutive_bad: int = 0
        self._sensor_fault: bool = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def is_sensor_fault(self) -> bool:
        """True when consecutive bad reads >= max_bad_reads_before_fault."""
        return self._sensor_fault

    @property
    def consecutive_bad_count(self) -> int:
        return self._consecutive_bad

    def reset(self) -> None:
        """Reset all stateful tracking (e.g. after link recovery)."""
        self._last_seq = None
        self._last_ts = None
        self._consecutive_bad = 0
        self._sensor_fault = False

    def validate(self, reading: Reading) -> ValidationResult:
        """
        Validate a Reading against all rules.

        Returns a ValidationResult.  Also updates the internal fault counter.
        """
        flags: dict[str, bool] = {}
        reasons: list[str] = []

        # -- Temperature (DS18B20) ----------------------------------------
        temp_ok, temp_reasons = self._validate_temp(reading.temp_c)
        flags["temp_ok"] = temp_ok
        reasons.extend(temp_reasons)

        # -- Humidity (DHT22) ---------------------------------------------
        hum_ok, hum_reasons = self._validate_humidity(reading.humidity_pct)
        flags["humidity_ok"] = hum_ok
        reasons.extend(hum_reasons)

        # -- Bus voltage (INA226) -----------------------------------------
        bus_v_ok, bus_v_reasons = self._validate_bus_v(reading.bus_v)
        flags["bus_v_ok"] = bus_v_ok
        reasons.extend(bus_v_reasons)

        # -- Current (INA226) ---------------------------------------------
        current_ok, current_reasons = self._validate_current(reading.current_a)
        flags["current_ok"] = current_ok
        reasons.extend(current_reasons)

        # -- Power (INA226, computed from V * I = P) ----------------------
        power_ok, power_reasons = self._validate_power(reading.power_w)
        flags["power_ok"] = power_ok
        reasons.extend(power_reasons)

        # -- Sequence number ----------------------------------------------
        seq_ok, seq_reasons = self._validate_seq(reading.seq)
        flags["seq_ok"] = seq_ok
        reasons.extend(seq_reasons)

        # -- Timestamp ----------------------------------------------------
        ts_ok, ts_reasons = self._validate_ts(reading.ts, source=reading.source)
        flags["ts_ok"] = ts_ok
        reasons.extend(ts_reasons)

        # -- Update state -------------------------------------------------
        self._last_seq = reading.seq
        self._last_ts = reading.ts

        all_valid = all(flags.values())
        if all_valid:
            self._consecutive_bad = 0
        else:
            self._consecutive_bad += 1
            if self._consecutive_bad >= self._sc.max_bad_reads_before_fault:
                self._sensor_fault = True

        return ValidationResult(
            flags=flags,
            reasons=reasons,
            sensor_fault=self._sensor_fault,
        )

    # ------------------------------------------------------------------
    # Per-signal validators (return (bool, list[str]))
    # ------------------------------------------------------------------

    def _validate_temp(self, temp_c: float) -> tuple[bool, list[str]]:
        reasons: list[str] = []

        if math.isnan(temp_c):
            return False, ["temp_c is NaN"]

        if math.isinf(temp_c):
            return False, ["temp_c is Inf"]

        for sentinel in self._sc.ds18b20_reject_values:
            if math.isclose(temp_c, sentinel, abs_tol=0.001):
                reasons.append(
                    f"temp_c={temp_c} matches DS18B20 sentinel value {sentinel}"
                )
                return False, reasons

        if temp_c < self._sc.ds18b20_min_c:
            reasons.append(
                f"temp_c={temp_c:.4f} < ds18b20_min_c={self._sc.ds18b20_min_c}"
            )
            return False, reasons

        if temp_c > self._sc.ds18b20_max_c:
            reasons.append(
                f"temp_c={temp_c:.4f} > ds18b20_max_c={self._sc.ds18b20_max_c}"
            )
            return False, reasons

        return True, []

    def _validate_humidity(self, humidity_pct: float) -> tuple[bool, list[str]]:
        if math.isnan(humidity_pct):
            return False, ["humidity_pct is NaN"]
        if humidity_pct < self._sc.dht22_min_humidity:
            return False, [
                f"humidity_pct={humidity_pct} < {self._sc.dht22_min_humidity}"
            ]
        if humidity_pct > self._sc.dht22_max_humidity:
            return False, [
                f"humidity_pct={humidity_pct} > {self._sc.dht22_max_humidity}"
            ]
        return True, []

    def _validate_bus_v(self, bus_v: float) -> tuple[bool, list[str]]:
        if math.isnan(bus_v):
            return False, ["bus_v is NaN"]
        if bus_v < 0.0:
            return False, [f"bus_v={bus_v} < 0 (impossible)"]
        if bus_v > self._ic.max_bus_v:
            return False, [
                f"bus_v={bus_v} V > INA226 max {self._ic.max_bus_v} V"
            ]
        return True, []

    def _validate_current(self, current_a: float) -> tuple[bool, list[str]]:
        if math.isnan(current_a):
            return False, ["current_a is NaN"]
        if abs(current_a) > self._max_current_a:
            return False, [
                f"|current_a|={abs(current_a):.3f} A > INA226 max "
                f"{self._max_current_a:.3f} A "
                f"(shunt={self._ic.shunt_ohm*1000:.1f} mΩ, "
                f"max_diff={self._ic.max_shunt_mv:.2f} mV)"
            ]
        return True, []

    def _validate_power(self, power_w: float) -> tuple[bool, list[str]]:
        if math.isnan(power_w):
            return False, ["power_w is NaN"]
        if power_w < 0.0:
            return False, [f"power_w={power_w} < 0 (physically impossible)"]
        if power_w > self._max_power_w:
            return False, [
                f"power_w={power_w:.1f} W > INA226 max {self._max_power_w:.1f} W"
            ]
        return True, []

    def _validate_seq(self, seq: int) -> tuple[bool, list[str]]:
        if self._last_seq is None:
            return True, []  # first reading — no history to compare

        expected_next = self._last_seq + 1

        if seq <= self._last_seq:
            return False, [
                f"seq={seq} is non-monotonic (last={self._last_seq})"
            ]

        gap = seq - self._last_seq
        if gap > self._sc.max_seq_gap:
            return False, [
                f"seq gap={gap} > max_seq_gap={self._sc.max_seq_gap} "
                f"(jumped from {self._last_seq} to {seq})"
            ]

        return True, []

    def _validate_ts(
        self,
        ts: datetime,
        source=None,
    ) -> tuple[bool, list[str]]:
        from aervyra.interfaces import DataSource
        is_simulator = (source == DataSource.SIMULATOR)

        # Ensure ts is timezone-aware
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)

        # Absolute wall-clock checks (stale + future) are only meaningful for
        # real hardware. The simulator uses a virtual clock that can advance
        # faster than wall-time during fast unit/integration tests.
        if not is_simulator:
            now = datetime.now(timezone.utc)
            age_s = (now - ts).total_seconds()

            # Stale reading (too old)
            if age_s > self._sc.max_stale_ts_s:
                return False, [
                    f"timestamp age={age_s:.1f}s > max_stale_ts_s={self._sc.max_stale_ts_s}s"
                ]

            # Future timestamp (clock skew / real sensor bug)
            if age_s < -self._sc.max_stale_ts_s:
                return False, [
                    f"timestamp is {-age_s:.1f}s in the future (clock skew?)"
                ]

        # Monotonicity check (always enforced regardless of source)
        if self._last_ts is not None:
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            last = (
                self._last_ts.replace(tzinfo=timezone.utc)
                if self._last_ts.tzinfo is None
                else self._last_ts
            )
            if ts <= last:
                return False, [
                    f"timestamp is not monotonically increasing "
                    f"(current={ts.isoformat()}, last={last.isoformat()})"
                ]

        return True, []
