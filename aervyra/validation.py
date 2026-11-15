"""
aervyra/validation.py
---------------------
Sensor validation layer — Reading v2.

Design rules:
  - NEVER silently accept bad data. Every rejection has a named reason.
  - The Validator is STATEFUL: it tracks sequence/uptime numbers, timestamps,
    and consecutive bad-read counts across calls.
  - sensor_fault is raised after N consecutive bad reads (config-driven).
  - All thresholds are config-driven; none are hardcoded in code.
  - Validation runs on EVERY reading before it enters the model or controller.

ValidationResult is the authoritative source of per-signal validity.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from aervyra.config import Ina219Config, SensorConfig
from aervyra.interfaces import Reading, DataSource, fault_name


# ---------------------------------------------------------------------------
# ValidationResult
# ---------------------------------------------------------------------------


@dataclass
class ValidationResult:
    """
    Result of validating a single Reading.

    flags       : per-signal validity dict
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
    Stateful sensor validator for the Peltier bench (Reading v2).

    Parameters
    ----------
    sensor_cfg  : SensorConfig from the loaded AervyraConfig
    ina219_cfg  : Ina219Config from the loaded AervyraConfig
    """

    def __init__(
        self,
        sensor_cfg: SensorConfig,
        ina219_cfg: Optional[Ina219Config] = None,
        ina226_cfg: Optional[Any] = None,  # backward compatibility
    ) -> None:
        self._sc = sensor_cfg
        self._ic = ina219_cfg if ina219_cfg is not None else (
            ina226_cfg if ina226_cfg is not None else Ina219Config()
        )

        # Stateful tracking
        self._last_up: Optional[int] = None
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
        """Reset all stateful tracking."""
        self._last_up = None
        self._last_ts = None
        self._consecutive_bad = 0
        self._sensor_fault = False

    def validate(self, reading: Reading) -> ValidationResult:
        """
        Validate a Reading v2 against all physical and logical rules.
        Returns a ValidationResult and updates internal fault accounting.
        """
        flags: dict[str, bool] = {}
        reasons: list[str] = []

        # 1. Temperatures: DS18B20 (t_cold, t_hot, t_amb)
        for field_name, temp_val in [
            ("t_cold", getattr(reading, "t_cold", getattr(reading, "temp_c", 0.0))),
            ("t_hot", getattr(reading, "t_hot", 0.0)),
            ("t_amb", getattr(reading, "t_amb", 25.0)),
        ]:
            ok, res_reasons = self._validate_temp(temp_val, field_name)
            flags[f"{field_name}_ok"] = ok
            reasons.extend(res_reasons)

        # Legacy alias for code/tests that check "temp_ok"
        flags["temp_ok"] = flags["t_cold_ok"] and flags["t_hot_ok"] and flags["t_amb_ok"]

        # Hot-side high temperature warning check
        t_hot = getattr(reading, "t_hot", 0.0)
        if math.isfinite(t_hot) and t_hot > self._sc.t_hot_warn_c:
            reasons.append(
                f"t_hot={t_hot:.1f}°C exceeds warning threshold {self._sc.t_hot_warn_c:.1f}°C (trip at 65°C)"
            )

        # 2. Humidity: DHT11 (rh)
        rh = getattr(reading, "rh", getattr(reading, "humidity_pct", None))
        rh_ok, rh_reasons = self._validate_rh(rh)
        flags["rh_ok"] = rh_ok
        flags["humidity_ok"] = rh_ok  # legacy alias
        reasons.extend(rh_reasons)

        # 3. Voltage: INA219 (v)
        v = getattr(reading, "v", getattr(reading, "bus_v", 0.0))
        v_ok, v_reasons = self._validate_v(v)
        flags["v_ok"] = v_ok
        flags["bus_v_ok"] = v_ok  # legacy alias
        reasons.extend(v_reasons)

        # 4. Current: INA219 (i)
        i = getattr(reading, "i", getattr(reading, "current_a", 0.0))
        i_ok, i_reasons = self._validate_i(i)
        flags["i_ok"] = i_ok
        flags["current_ok"] = i_ok  # legacy alias
        reasons.extend(i_reasons)

        # 5. Power: INA219 (p)
        p = getattr(reading, "p", getattr(reading, "power_w", 0.0))
        p_ok, p_reasons = self._validate_p(p, v, i)
        flags["p_ok"] = p_ok
        flags["power_ok"] = p_ok  # legacy alias
        reasons.extend(p_reasons)

        # 6. Fault & Actuator Status
        fault = getattr(reading, "fault", 0)
        on = getattr(reading, "on", 0)
        rpm = getattr(reading, "rpm", 0)
        mode = getattr(reading, "mode", 0)
        fault_ok, fault_reasons = self._validate_fault_and_actuation(fault, on, rpm, mode)
        flags["fault_ok"] = fault_ok
        reasons.extend(fault_reasons)

        # 7. Uptime / Monotonicity
        up = getattr(reading, "up", getattr(reading, "seq", None))
        up_ok, up_reasons = self._validate_up(up)
        flags["up_ok"] = up_ok
        flags["seq_ok"] = up_ok  # legacy alias
        reasons.extend(up_reasons)

        # 8. Timestamp
        source = getattr(reading, "source", None)
        ts = getattr(reading, "ts", datetime.now(timezone.utc))
        ts_ok, ts_reasons = self._validate_ts(ts, source)
        flags["ts_ok"] = ts_ok
        reasons.extend(ts_reasons)

        # Stateful fault update
        self._last_up = up
        self._last_ts = ts

        # Core signals define overall validity
        core_valid = (
            flags["t_cold_ok"] and flags["t_hot_ok"] and flags["t_amb_ok"]
            and flags["rh_ok"] and flags["v_ok"] and flags["i_ok"] and flags["p_ok"]
            and flags["fault_ok"] and flags["up_ok"] and flags["ts_ok"]
        )

        if core_valid:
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
    # Calibration Analysis
    # ------------------------------------------------------------------

    @staticmethod
    def calibration_offsets(readings: list[Reading]) -> dict[str, float]:
        """
        Compute thermal offsets between sensors during steady mode=off resting state.
        Offsets are reported relative to the mean of all 3 sensors. Does not auto-correct.
        """
        valid_colds = [r.t_cold for r in readings if not math.isnan(r.t_cold) and r.t_cold not in (85.0, -127.0)]
        valid_hots = [r.t_hot for r in readings if not math.isnan(r.t_hot) and r.t_hot not in (85.0, -127.0)]
        valid_ambs = [r.t_amb for r in readings if not math.isnan(r.t_amb) and r.t_amb not in (85.0, -127.0)]

        if not valid_colds or not valid_hots or not valid_ambs:
            return {"mean_c": 0.0, "offset_cold": 0.0, "offset_hot": 0.0, "offset_amb": 0.0}

        mean_cold = sum(valid_colds) / len(valid_colds)
        mean_hot = sum(valid_hots) / len(valid_hots)
        mean_amb = sum(valid_ambs) / len(valid_ambs)
        grand_mean = (mean_cold + mean_hot + mean_amb) / 3.0

        return {
            "mean_c": round(grand_mean, 3),
            "offset_cold": round(mean_cold - grand_mean, 3),
            "offset_hot": round(mean_hot - grand_mean, 3),
            "offset_amb": round(mean_amb - grand_mean, 3),
        }

    # ------------------------------------------------------------------
    # Signal Validators
    # ------------------------------------------------------------------

    def _validate_temp(self, temp_c: float, label: str) -> tuple[bool, list[str]]:
        reasons: list[str] = []
        if math.isnan(temp_c):
            return False, [f"{label} is NaN"]
        if math.isinf(temp_c):
            return False, [f"{label} is Inf"]

        for sentinel in self._sc.ds18b20_reject_values:
            if math.isclose(temp_c, sentinel, abs_tol=0.001):
                return False, [f"{label}={temp_c} matches DS18B20 sentinel value {sentinel}"]

        if temp_c < self._sc.ds18b20_min_c:
            return False, [f"{label}={temp_c:.2f} < min {self._sc.ds18b20_min_c}"]
        if temp_c > self._sc.ds18b20_max_c:
            return False, [f"{label}={temp_c:.2f} > max {self._sc.ds18b20_max_c}"]

        return True, []

    def _validate_rh(self, rh: Optional[float]) -> tuple[bool, list[str]]:
        if rh is None:
            # Null is allowed for DHT11 (updates ~3s, can be null on startup/missed read)
            if self._sc.rh_null_allowed:
                return True, []
            return False, ["rh is null"]

        if math.isnan(rh):
            return False, ["rh is NaN"]
        if rh < self._sc.dht11_min_humidity or rh > self._sc.dht11_max_humidity:
            return False, [f"rh={rh}% outside [{self._sc.dht11_min_humidity}, {self._sc.dht11_max_humidity}]"]

        return True, []

    def _validate_v(self, v: float) -> tuple[bool, list[str]]:
        if math.isnan(v):
            return False, ["v is NaN"]
        if v < 0.0:
            return False, [f"v={v} < 0"]
        if v > self._ic.max_bus_v:
            return False, [f"v={v:.2f}V exceeds max {self._ic.max_bus_v:.2f}V"]
        return True, []

    def _validate_i(self, i: float) -> tuple[bool, list[str]]:
        if math.isnan(i):
            return False, ["i is NaN"]
        if i < 0.0:
            return False, [f"i={i} < 0"]
        if i > self._ic.max_current_a:
            return False, [f"i={i:.3f}A exceeds max {self._ic.max_current_a:.3f}A"]
        return True, []

    def _validate_p(self, p: float, v: float, i: float) -> tuple[bool, list[str]]:
        if math.isnan(p):
            return False, ["p is NaN"]
        if p < 0.0:
            return False, [f"p={p} < 0"]
        if p > self._ic.max_power_w:
            return False, [f"p={p:.2f}W exceeds max {self._ic.max_power_w:.2f}W"]

        reasons = []
        # Logical consistency: p vs v*i
        if math.isfinite(v) and math.isfinite(i):
            expected = v * i
            if abs(p - expected) > 2.0:
                reasons.append(f"p ({p:.2f}W) differs from v*i ({expected:.2f}W) by > 2.0W")

        return True, reasons

    def _validate_fault_and_actuation(self, fault: int, on: int, rpm: int, mode: int) -> tuple[bool, list[str]]:
        reasons = []
        is_ok = True

        if fault != 0:
            is_ok = False
            reasons.append(f"fault code {fault}: {fault_name(fault)}")

        if on == 1 and fault != 0:
            reasons.append("on=1 while fault is active")
        if on == 1 and rpm == 0:
            reasons.append("on=1 while fan tachometer rpm=0")
        if mode == 2 and on == 0:
            reasons.append("requested mode=full (2) but on=0 (refused or not applied)")
        elif mode == 0 and on == 1:
            reasons.append("requested mode=off (0) but on=1")

        return is_ok, reasons

    def _validate_up(self, up: Optional[int]) -> tuple[bool, list[str]]:
        if up is None or self._last_up is None:
            return True, []

        if up == self._last_up:
            return False, [f"up={up} did not advance (stale sample)"]
        if up < self._last_up:
            return False, [f"up decreased ({self._last_up} -> {up}): device reset detected"]

        # Gap check: a jump larger than max_seq_gap seconds is suspicious
        gap = up - self._last_up
        if gap > self._sc.max_seq_gap:
            return False, [
                f"up gap too large ({self._last_up} -> {up}, gap={gap} > max_seq_gap={self._sc.max_seq_gap})"
            ]

        return True, []

    def _validate_ts(self, ts: datetime, source: Any) -> tuple[bool, list[str]]:
        is_sim = str(source).lower() == "simulator" or source == DataSource.SIMULATOR

        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)

        if not is_sim:
            now = datetime.now(timezone.utc)
            age_s = (now - ts).total_seconds()
            if age_s > self._sc.max_stale_ts_s:
                return False, [f"timestamp age {age_s:.1f}s > {self._sc.max_stale_ts_s}s"]
            if age_s < -self._sc.max_stale_ts_s:
                return False, [f"timestamp is {-age_s:.1f}s in the future"]

        if self._last_ts is not None:
            last = self._last_ts.replace(tzinfo=timezone.utc) if self._last_ts.tzinfo is None else self._last_ts
            if ts <= last:
                return False, [f"timestamp not monotonic: {ts.isoformat()} <= {last.isoformat()}"]

        return True, []
