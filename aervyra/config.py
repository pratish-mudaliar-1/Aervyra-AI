"""
aervyra/config.py
-----------------
Pydantic-validated configuration loader.

Rules enforced here:
  1. Any field whose default value is the sentinel string "TODO" causes startup
     to fail with a clear message listing every unfilled field.
  2. All physical bounds are present so downstream modules never hard-code them.
  3. No global state: Config objects are always passed explicitly.

Usage:
    from aervyra.config import load_config
    cfg = load_config("configs/default.yaml")   # raises on TODO or schema error
"""

from __future__ import annotations

import yaml
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, field_validator, model_validator, Field


# ---------------------------------------------------------------------------
# Sentinel
# ---------------------------------------------------------------------------

_TODO = "TODO"


def _check_todos(data: dict[str, Any], path: str = "") -> list[str]:
    """Recursively collect every key whose value is the string 'TODO'."""
    bad: list[str] = []
    for k, v in data.items():
        full = f"{path}.{k}" if path else k
        if isinstance(v, dict):
            bad.extend(_check_todos(v, full))
        elif v == _TODO:
            bad.append(full)
    return bad


# ---------------------------------------------------------------------------
# Sub-models
# ---------------------------------------------------------------------------


class ComfortConfig(BaseModel):
    temp_low_c: float = Field(..., description="Lower comfort bound [°C]")
    temp_high_c: float = Field(..., description="Upper comfort bound [°C]")

    @model_validator(mode="after")
    def _band_valid(self) -> "ComfortConfig":
        if self.temp_low_c >= self.temp_high_c:
            raise ValueError(
                f"temp_low_c ({self.temp_low_c}) must be < temp_high_c ({self.temp_high_c})"
            )
        return self


class SafetyConfig(BaseModel):
    max_pwm_duty: float = Field(..., ge=0.0, le=1.0)
    max_temp_c: float = Field(...)
    min_on_time_s: float = Field(..., ge=0.0, description="Minimum run time [s]")
    min_off_time_s: float = Field(..., ge=0.0, description="Minimum off time [s]")
    max_ramp_duty_per_step: float = Field(..., ge=0.0, le=1.0)
    heartbeat_timeout_s: float = Field(..., gt=0.0)
    recovery_good_heartbeats: int = Field(..., ge=1)
    time_to_safe_state_s: float = Field(..., gt=0.0)


class Ina226Config(BaseModel):
    shunt_ohm: Any = Field(..., description="Shunt resistor value [Ω] — must not be TODO")
    max_bus_v: float = Field(36.0, description="INA226 absolute max bus voltage [V]")
    max_shunt_mv: float = Field(81.92, description="INA226 max differential [mV]")

    @field_validator("shunt_ohm")
    @classmethod
    def _shunt_not_todo(cls, v: Any) -> float:
        if v == _TODO or v is None:
            raise ValueError(
                "ina226.shunt_ohm must be filled with the measured shunt value before running"
            )
        return float(v)


class SensorConfig(BaseModel):
    ds18b20_reject_values: list[float] = Field(
        default=[85.0, -127.0],
        description="DS18B20 power-on / error sentinel values to reject"
    )
    ds18b20_min_c: float = Field(-55.0)
    ds18b20_max_c: float = Field(125.0)
    dht22_min_humidity: float = Field(0.0)
    dht22_max_humidity: float = Field(100.0)
    max_bad_reads_before_fault: int = Field(3, ge=1)
    max_seq_gap: int = Field(10, ge=1, description="Sequence gaps above this trigger fault")
    max_stale_ts_s: float = Field(120.0, gt=0.0, description="Reading older than this [s] = stale")


class ModelConfig(BaseModel):
    # Physical bounds for 1R1C grey-box model
    r_min: Any = Field(..., description="Min thermal resistance R [K/W]")
    r_max: Any = Field(..., description="Max thermal resistance R [K/W]")
    c_min: Any = Field(..., description="Min thermal capacitance C [J/K]")
    c_max: Any = Field(..., description="Max thermal capacitance C [J/K]")
    q_internal_min_w: float = Field(0.0, description="Min internal heat gain [W]")
    q_internal_max_w: float = Field(500.0)
    # Online update
    window_size_steps: int = Field(60, ge=10)
    forgetting_factor: float = Field(0.95, gt=0.0, le=1.0)
    residual_drift_threshold_c: float = Field(
        2.0, gt=0.0,
        description="RMSE above this raises model_untrusted flag"
    )
    # Identifiability
    excitation_amplitude_min: float = Field(
        0.3, ge=0.0, le=1.0,
        description="Minimum PWM amplitude considered adequate excitation"
    )

    @field_validator("r_min", "r_max", "c_min", "c_max", mode="before")
    @classmethod
    def _not_todo(cls, v: Any) -> float:
        if v == _TODO:
            raise ValueError("Model bounds must be filled in config (not TODO)")
        return float(v)


class OptimiserConfig(BaseModel):
    horizon_steps: int = Field(48, ge=1)
    control_period_s: float = Field(60.0, gt=0.0)
    method: str = Field("SLSQP", description="scipy.optimize.minimize method")
    max_iterations: int = Field(500, ge=1)


class MvConfig(BaseModel):
    """ASHRAE Guideline 14 acceptance thresholds (from config, never hardcoded)."""
    cv_rmse_max_pct: float = Field(30.0, gt=0.0)
    nmbe_max_pct: float = Field(10.0, gt=0.0)


class LoggingConfig(BaseModel):
    db_path: str = Field("data/aervyra.db")
    csv_dir: str = Field("data/csv")
    log_level: str = Field("INFO")


class SimulatorConfig(BaseModel):
    """
    True R, C for the synthetic plant — used in model recovery tests only.
    These are NEVER used by the model fitter itself; they are ground truth for
    test assertions.
    """
    true_r: Any = Field(..., description="True thermal resistance [K/W]")
    true_c: Any = Field(..., description="True thermal capacitance [J/K]")
    true_k: float = Field(1.0, description="Actuator gain multiplier")
    p_max_w: float = Field(100.0, gt=0.0, description="Maximum heater power [W]")
    noise_std_c: float = Field(0.1, ge=0.0)
    ambient_temp_c: float = Field(25.0, description="Constant ambient temperature [°C] when no profile file is set")
    glitch_rate: float = Field(0.02, ge=0.0, le=1.0, description="Fraction of readings with injected glitch")
    packet_drop_rate: float = Field(0.01, ge=0.0, le=1.0)
    latency_s: float = Field(0.0, ge=0.0)
    ambient_profile_path: Optional[str] = None

    @field_validator("true_r", "true_c", mode="before")
    @classmethod
    def _not_todo(cls, v: Any) -> float:
        if v == _TODO:
            raise ValueError("Simulator true_r / true_c must not be TODO")
        return float(v)


class SerialConfig(BaseModel):
    port: str = Field("COM3", description="Serial port name or path (e.g. COM3 or /dev/ttyUSB0)")
    baud_rate: int = Field(115200, ge=9600, description="Serial baud rate")
    timeout_s: float = Field(2.0, gt=0.0, description="Read/write timeout [s]")
    reconnect_interval_s: float = Field(5.0, gt=0.0, description="Interval between reconnection attempts [s]")
    max_reconnect_attempts: int = Field(3, ge=1, description="Max consecutive reconnection retries")


# ---------------------------------------------------------------------------
# Root config
# ---------------------------------------------------------------------------


class AervyraConfig(BaseModel):
    project_name: str = Field("Aervyra")
    run_id_prefix: str = Field("run")
    control_period_s: float = Field(60.0, gt=0.0)

    comfort: ComfortConfig
    safety: SafetyConfig
    sensor: SensorConfig
    ina226: Ina226Config
    model: ModelConfig
    optimiser: OptimiserConfig
    mv: MvConfig
    logging: LoggingConfig
    simulator: SimulatorConfig
    serial: Optional[SerialConfig] = None


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------


def load_config(path: str | Path) -> AervyraConfig:
    """
    Load and validate configuration from a YAML file.

    Raises:
        FileNotFoundError  if the file does not exist.
        ValueError         if any field equals "TODO" or schema validation fails.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Config file not found: {p.resolve()}")

    raw: dict[str, Any] = yaml.safe_load(p.read_text(encoding="utf-8")) or {}

    # --- Check for unfilled TODO fields first (before pydantic) ----------
    todos = _check_todos(raw)
    if todos:
        lines = "\n  ".join(todos)
        raise ValueError(
            f"The following config fields are still TODO — fill them before running:\n  {lines}"
        )

    return AervyraConfig.model_validate(raw)
