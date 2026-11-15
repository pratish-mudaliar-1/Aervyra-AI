"""
aervyra/interfaces.py
---------------------
Core data structures and abstract plant interface — Reading v2 / Command v2.

CHANGE-REQUEST R1 (2026-11-15):
  Hardware is a Peltier (thermoelectric) bench cooler served by an ESP32 over
  HTTP Wi-Fi (GET http://<ip>/data).  The old serial/PWM/single-temp schema
  (v1) has been replaced with Reading v2 and Command v2, with backwards-compatible
  property and constructor aliases for legacy tests.

Design rules:
  • PlantInterface is the ONLY import the agent uses. It never imports a
    concrete adapter directly.
  • Every Reading carries source so logs are never ambiguous.
  • send() must not raise on comms failure — return Ack(accepted=False).
  • close() must be idempotent.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Optional
from abc import ABC, abstractmethod


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class LinkState(enum.Enum):
    """
    State of the physical or simulated communication link.

    CONNECTED : polls succeeding, latency within limits.
    DEGRADED  : success rate below config threshold but > 0.
    LOST      : no successful poll within config window (safe state).
    """
    CONNECTED = "CONNECTED"
    DEGRADED  = "DEGRADED"
    LOST      = "LOST"

    # Compatibility alias for legacy tests
    LOCAL_THERMOSTAT = "LOCAL_THERMOSTAT"
    HEARTBEAT_LOST   = "LOST"


class DataSource(str, enum.Enum):
    """Tags every reading so logs are never ambiguous about origin."""
    SIMULATOR = "simulator"
    HARDWARE  = "hardware"
    BMS       = "bms"


# ---------------------------------------------------------------------------
# Fault code → name mapping
# ---------------------------------------------------------------------------

FAULT_NAMES: dict[int, str] = {
    0: "ok",
    1: "probe_missing",
    2: "hot_side_overtemp",
    3: "over_current",
    4: "fan_not_spinning",
    5: "ina219_not_found",
}


def fault_name(code: int) -> str:
    """Return a human-readable name for a fault code (0–5)."""
    return FAULT_NAMES.get(code, f"unknown_fault_{code}")


# ---------------------------------------------------------------------------
# Reading v2
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Reading:
    """
    One sensor snapshot from the Peltier bench plant (Reading v2).
    """
    # --- Identity ---
    device_id: str = "peltier_a"
    segment_id: str = "default_segment"
    source: Any = DataSource.SIMULATOR

    # --- Timestamps ---
    ts_host_request: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    ts_host_response: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    ts: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    poll_latency_ms: float = 0.0

    # --- Firmware state ---
    up: int = 0

    # --- Temperature sensors (DS18B20) ---
    t_cold: float = 22.0
    t_hot: float = 22.0
    t_amb: float = 25.0

    # --- Humidity (DHT11) ---
    rh: Optional[float] = 50.0
    rh_age_s: float = 0.0

    # --- Power (INA219) ---
    v: float = 12.0
    i: float = 1.0
    p: float = 12.0
    wh: float = 0.0

    # --- Derived by host ---
    wh_delta_corrected: float = 0.0
    delta_t: float = 0.0
    cost_rs: float = 0.0

    # --- Device control state ---
    duty: int = 0
    mode: int = 0
    on: int = 0
    fault: int = 0
    fault_name: str = "ok"
    rpm: int = 0

    # --- Quality ---
    valid_flags: dict[str, bool] = field(default_factory=dict)
    is_stale: bool = False
    rejection_reasons: list[str] = field(default_factory=list)

    def __init__(
        self,
        device_id: str = "peltier_a",
        segment_id: str = "default_segment",
        source: Any = DataSource.SIMULATOR,
        ts_host_request: Optional[datetime] = None,
        ts_host_response: Optional[datetime] = None,
        ts: Optional[datetime] = None,
        poll_latency_ms: float = 0.0,
        up: Optional[int] = None,
        t_cold: Optional[float] = None,
        t_hot: Optional[float] = None,
        t_amb: Optional[float] = None,
        rh: Optional[float] = None,
        rh_age_s: float = 0.0,
        v: Optional[float] = None,
        i: Optional[float] = None,
        p: Optional[float] = None,
        wh: float = 0.0,
        wh_delta_corrected: float = 0.0,
        delta_t: Optional[float] = None,
        cost_rs: float = 0.0,
        duty: int = 0,
        mode: int = 0,
        on: int = 0,
        fault: int = 0,
        fault_name: Optional[str] = None,
        rpm: int = 0,
        valid_flags: Optional[dict[str, bool]] = None,
        is_stale: bool = False,
        rejection_reasons: Optional[list[str]] = None,
        # Legacy v1 parameters:
        seq: Optional[int] = None,
        temp_c: Optional[float] = None,
        humidity_pct: Optional[float] = None,
        bus_v: Optional[float] = None,
        current_a: Optional[float] = None,
        power_w: Optional[float] = None,
        **kwargs: Any,
    ) -> None:
        object.__setattr__(self, "device_id", device_id)
        object.__setattr__(self, "segment_id", segment_id)

        # Source normalization
        if isinstance(source, DataSource):
            src_val = source
        elif isinstance(source, str):
            try:
                src_val = DataSource(source.lower())
            except ValueError:
                src_val = DataSource.SIMULATOR
        else:
            src_val = DataSource.SIMULATOR
        object.__setattr__(self, "source", src_val)

        now = datetime.now(timezone.utc)
        eff_ts = ts if ts is not None else now
        object.__setattr__(self, "ts", eff_ts)
        object.__setattr__(self, "ts_host_request", ts_host_request if ts_host_request is not None else eff_ts)
        object.__setattr__(self, "ts_host_response", ts_host_response if ts_host_response is not None else eff_ts)
        object.__setattr__(self, "poll_latency_ms", poll_latency_ms)

        eff_up = up if up is not None else (seq if seq is not None else 0)
        object.__setattr__(self, "up", eff_up)

        eff_cold = t_cold if t_cold is not None else (temp_c if temp_c is not None else 22.0)
        eff_hot = t_hot if t_hot is not None else (temp_c if temp_c is not None else 22.0)
        eff_amb = t_amb if t_amb is not None else 25.0
        object.__setattr__(self, "t_cold", eff_cold)
        object.__setattr__(self, "t_hot", eff_hot)
        object.__setattr__(self, "t_amb", eff_amb)

        eff_rh = rh if rh is not None else humidity_pct
        object.__setattr__(self, "rh", eff_rh)
        object.__setattr__(self, "rh_age_s", rh_age_s)

        eff_v = v if v is not None else (bus_v if bus_v is not None else 12.0)
        eff_i = i if i is not None else (current_a if current_a is not None else 1.0)
        eff_p = p if p is not None else (power_w if power_w is not None else (eff_v * eff_i))
        object.__setattr__(self, "v", eff_v)
        object.__setattr__(self, "i", eff_i)
        object.__setattr__(self, "p", eff_p)
        object.__setattr__(self, "wh", wh)
        object.__setattr__(self, "wh_delta_corrected", wh_delta_corrected)

        eff_delta_t = delta_t if delta_t is not None else (eff_hot - eff_cold)
        object.__setattr__(self, "delta_t", eff_delta_t)
        object.__setattr__(self, "cost_rs", cost_rs)

        object.__setattr__(self, "duty", duty)
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "on", on)
        object.__setattr__(self, "fault", fault)
        object.__setattr__(self, "fault_name", fault_name if fault_name is not None else FAULT_NAMES.get(fault, "ok"))
        object.__setattr__(self, "rpm", rpm)

        eff_flags = valid_flags if valid_flags is not None else {}
        object.__setattr__(self, "valid_flags", eff_flags)
        object.__setattr__(self, "is_stale", is_stale)
        object.__setattr__(self, "rejection_reasons", rejection_reasons if rejection_reasons is not None else [])

    # ------------------------------------------------------------------
    # Legacy Property Aliases for v1 backward compatibility
    # ------------------------------------------------------------------

    @property
    def temp_c(self) -> float:
        return self.t_cold

    @property
    def humidity_pct(self) -> float:
        return self.rh if self.rh is not None else 0.0

    @property
    def bus_v(self) -> float:
        return self.v

    @property
    def current_a(self) -> float:
        return self.i

    @property
    def power_w(self) -> float:
        return self.p

    @property
    def seq(self) -> int:
        return self.up

    # ------------------------------------------------------------------
    # Convenience helpers
    # ------------------------------------------------------------------

    def valid_flags_all_ok(self) -> bool:
        """True only when every flag is True."""
        return all(self.valid_flags.values()) if self.valid_flags else True

    def is_fully_valid(self) -> bool:
        return self.valid_flags_all_ok()

    def invalid_signals(self) -> list[str]:
        """Names of signals that failed validation."""
        return [k for k, v in self.valid_flags.items() if not v]

    @property
    def is_hardware(self) -> bool:
        return self.source == "hardware"

    @property
    def has_fault(self) -> bool:
        return self.fault != 0


# ---------------------------------------------------------------------------
# Command v2
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Command:
    """
    Setpoint sent to the plant (Command v2).
    """
    ts: datetime
    seq: int
    mode: Literal["off", "coast", "full"] = "full"
    reset: bool = False
    duty: Optional[int] = None
    # Backward compatibility
    pwm_duty: Optional[float] = None
    setpoint_c: Optional[float] = None

    def __init__(
        self,
        ts: datetime,
        seq: int,
        mode: Optional[str] = None,
        reset: bool = False,
        duty: Optional[int] = None,
        pwm_duty: Optional[float] = None,
        setpoint_c: Optional[float] = None,
    ) -> None:
        object.__setattr__(self, "ts", ts)
        object.__setattr__(self, "seq", seq)
        object.__setattr__(self, "reset", reset)
        object.__setattr__(self, "setpoint_c", setpoint_c)

        # Validate pwm_duty range before mapping
        if pwm_duty is not None and not (0.0 <= pwm_duty <= 1.0):
            raise ValueError(
                f"pwm_duty must be in [0.0, 1.0], got {pwm_duty}"
            )

        # Map pwm_duty if mode not provided
        if mode is None:
            if pwm_duty is not None:
                if pwm_duty <= 0.05:
                    eff_mode = "off"
                elif pwm_duty < 0.8:
                    eff_mode = "coast"
                else:
                    eff_mode = "full"
                eff_duty = int(pwm_duty * 100)
            else:
                eff_mode = "full"
                eff_duty = 100
        else:
            eff_mode = mode.lower()
            eff_duty = duty

        if eff_mode not in ("off", "coast", "full"):
            raise ValueError(f"mode must be 'off'|'coast'|'full', got {eff_mode!r}")

        object.__setattr__(self, "mode", eff_mode)
        object.__setattr__(self, "duty", eff_duty)

        calc_pwm = pwm_duty if pwm_duty is not None else (1.0 if eff_mode == "full" else (0.5 if eff_mode == "coast" else 0.0))
        object.__setattr__(self, "pwm_duty", calc_pwm)


# ---------------------------------------------------------------------------
# Acknowledgement
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Ack:
    """
    Acknowledgement returned by PlantInterface.send().
    """
    ts: datetime
    seq: int
    accepted: bool
    reason: str = ""


# ---------------------------------------------------------------------------
# PlantInterface (abstract)
# ---------------------------------------------------------------------------


class PlantInterface(ABC):
    """
    Abstract interface that every plant adapter must implement.
    """

    @abstractmethod
    def read(self) -> Reading:
        ...

    @abstractmethod
    def send(self, command: Command) -> Ack:
        ...

    @abstractmethod
    def heartbeat(self) -> LinkState:
        ...

    @abstractmethod
    def close(self) -> None:
        ...
