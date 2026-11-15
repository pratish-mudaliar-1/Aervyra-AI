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


class Ina219Config(BaseModel):
    max_bus_v: float = Field(26.0, description="INA219 max bus voltage [V]")
    max_current_a: float = Field(3.2, description="INA219 max current [A]")
    max_power_w: float = Field(50.0, description="INA219 max power [W]")
    accuracy_pct: float = Field(1.0, gt=0.0, description="INA219 measurement accuracy [% FSR]")


# Backward compatibility alias for any legacy test referencing Ina226Config
class Ina226Config(Ina219Config):
    shunt_ohm: Optional[float] = 0.1
    max_shunt_mv: Optional[float] = 81.92

    def __init__(self, **data):
        # Compute max_current_a from shunt params if not explicitly set.
        # max_current_a = max_shunt_mv / 1000 / shunt_ohm
        if "max_current_a" not in data:
            shunt = data.get("shunt_ohm", 0.1)
            mv = data.get("max_shunt_mv", 81.92)
            if shunt and shunt > 0:
                data["max_current_a"] = (mv / 1000.0) / shunt
        super().__init__(**data)


class SensorConfig(BaseModel):
    ds18b20_reject_values: list[float] = Field(
        default=[85.0, -127.0],
        description="DS18B20 power-on / error sentinel values to reject"
    )
    ds18b20_min_c: float = Field(-55.0)
    ds18b20_max_c: float = Field(125.0)
    dht11_min_humidity: float = Field(0.0)
    dht11_max_humidity: float = Field(100.0)
    rh_null_allowed: bool = Field(True, description="DHT11 humidity can be null")
    t_hot_warn_c: float = Field(55.0, description="Hot-side warning threshold before hardware 65°C trip")
    max_bad_reads_before_fault: int = Field(3, ge=1)
    max_seq_gap: int = Field(10, ge=1, description="Sequence gaps above this trigger fault")
    max_stale_ts_s: float = Field(120.0, gt=0.0, description="Reading older than this [s] = stale")

    # Compatibility properties for dht22_*
    @property
    def dht22_min_humidity(self) -> float:
        return self.dht11_min_humidity

    @property
    def dht22_max_humidity(self) -> float:
        return self.dht11_max_humidity


class ModelConfig(BaseModel):
    # Physical bounds for grey-box model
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
        description="Minimum PWM/duty amplitude considered adequate excitation"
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


class HttpPlantConfig(BaseModel):
    device_id: str = Field("peltier_a", description="Unique device ID")
    base_url: str = Field("http://192.168.0.108/data", description="URL endpoint of ESP32 /data")
    http_timeout_ms: int = Field(700, ge=100, le=2000, description="HTTP timeout [ms]")
    poll_interval_s: float = Field(1.0, gt=0.0, description="Target poll interval [s]")
    reconnect_backoff_s: float = Field(2.0, gt=0.0, description="Initial reconnect backoff [s]")
    max_backoff_s: float = Field(30.0, gt=0.0, description="Max backoff ceiling [s]")


class PollHealthConfig(BaseModel):
    window_size: int = Field(60, ge=5, description="Samples in health window")
    degraded_below_pct: float = Field(80.0, ge=1.0, le=100.0)
    lost_after_s: float = Field(10.0, gt=0.0)


class IngestConfig(BaseModel):
    raw_jsonl_dir: str = Field("data/raw", description="Directory for raw .jsonl telemetry logs")
    wh_power_crosscheck_tolerance_pct: float = Field(10.0, ge=0.0, description="Crosscheck tolerance between wh and power integration")


class FeatureFlagsConfig(BaseModel):
    spatial_enabled: bool = Field(False, description="Enable spatial 3D interpolator and routes")
    llm_enabled: bool = Field(False, description="Enable LLM explainer")
    bms_enabled: bool = Field(False, description="Enable BMS adapter")
    actuation_enabled: bool = Field(False, description="Enable physical actuation (default: shadow mode)")


class SerialConfig(BaseModel):
    """Legacy SerialConfig kept for backward compatibility with existing tests."""
    port: str = Field("COM3")
    baud_rate: int = Field(115200, ge=9600)
    timeout_s: float = Field(2.0, gt=0.0)
    reconnect_interval_s: float = Field(5.0, gt=0.0)
    max_reconnect_attempts: int = Field(3, ge=1)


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
    ina219: Ina219Config
    model: ModelConfig
    optimiser: OptimiserConfig
    mv: MvConfig
    logging: LoggingConfig
    simulator: SimulatorConfig

    # Hardware adaptation additions
    http_plant: Optional[HttpPlantConfig] = None
    poll_health: PollHealthConfig = Field(default_factory=PollHealthConfig)
    ingest: IngestConfig = Field(default_factory=IngestConfig)
    feature_flags: FeatureFlagsConfig = Field(default_factory=FeatureFlagsConfig)

    # Legacy fields supported as optional
    serial: Optional[SerialConfig] = None
    ina226: Optional[Ina226Config] = None

    @model_validator(mode="before")
    @classmethod
    def _handle_legacy_aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # If ina226 present but not ina219, map it
            if "ina226" in data and "ina219" not in data:
                ina226_data = data["ina226"]
                if isinstance(ina226_data, dict):
                    data["ina219"] = {
                        "max_bus_v": ina226_data.get("max_bus_v", 26.0),
                        "max_current_a": 3.2,
                        "max_power_w": 50.0,
                        "accuracy_pct": 1.0,
                    }
        return data

    @property
    def actuation_enabled(self) -> bool:
        return self.feature_flags.actuation_enabled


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
