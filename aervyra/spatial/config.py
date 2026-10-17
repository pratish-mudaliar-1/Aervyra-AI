"""
aervyra/spatial/config.py
-------------------------
Pydantic configuration loader and validator for enclosure geometry,
sensor positions, and spatial interpolation settings.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, Field, model_validator


class EnclosureConfig(BaseModel):
    length_m: float = Field(..., gt=0.0, description="X dimension of the enclosure in meters")
    width_m: float = Field(..., gt=0.0, description="Y dimension of the enclosure in meters")
    height_m: float = Field(..., gt=0.0, description="Z dimension of the enclosure in meters")


class SensorDef(BaseModel):
    id: str = Field(..., min_length=1, description="Unique sensor identifier")
    label: str = Field(..., min_length=1, description="Human readable label")
    type: str = Field(..., min_length=1, description="Sensor hardware type (e.g., DS18B20, DHT22)")
    channel: Optional[str] = Field(None, description="Hardware pin or bus channel")
    address: Optional[str] = Field(None, description="Bus address")
    x_m: Optional[float] = Field(None, description="X coordinate in meters")
    y_m: Optional[float] = Field(None, description="Y coordinate in meters")
    z_m: Optional[float] = Field(None, description="Z coordinate in meters")
    is_indoor: bool = Field(True, description="Whether the sensor is placed inside the test chamber")


class GridConfig(BaseModel):
    nx: int = Field(15, ge=3, le=100, description="Number of grid nodes along X")
    ny: int = Field(15, ge=3, le=100, description="Number of grid nodes along Y")
    nz: int = Field(10, ge=2, le=50, description="Number of grid nodes along Z")
    slice_height_m: Optional[float] = Field(None, gt=0.0, description="Default 2D slice height")


class SpatialSettings(BaseModel):
    method: Literal["idw", "rbf"] = Field("idw", description="Interpolation algorithm")
    parameters: dict[str, Any] = Field(default_factory=lambda: {"power": 2.0})
    grid: GridConfig = Field(default_factory=GridConfig)
    max_distance_to_sensor_m: float = Field(0.15, gt=0.0, description="Mask cells farther than this from nearest sensor")
    hull_margin_m: float = Field(0.03, ge=0.0, description="Allowed margin beyond convex hull of sensors")
    stale_after_s: float = Field(120.0, gt=0.0, description="Seconds after which readings are considered stale")
    min_valid_sensors: int = Field(3, ge=3, description="Minimum valid sensors required for interpolation")
    low_confidence_below: int = Field(4, ge=3, description="Flag reduced_confidence if valid count is below this")


class SensorsConfig(BaseModel):
    enclosure: EnclosureConfig
    sensors: list[SensorDef]
    spatial: SpatialSettings

    @model_validator(mode="after")
    def _validate_sensor_positions(self) -> "SensorsConfig":
        enc = self.enclosure
        indoor_sensors = [s for s in self.sensors if s.is_indoor]
        
        # Check that we have at least min_valid_sensors indoor sensors configured
        if len(indoor_sensors) < self.spatial.min_valid_sensors:
            raise ValueError(
                f"Spatial configuration invalid: only {len(indoor_sensors)} indoor sensors configured, "
                f"minimum required is {self.spatial.min_valid_sensors}."
            )

        for s in indoor_sensors:
            # Positions must be measured and never guessed or defaulted
            if s.x_m is None or s.y_m is None or s.z_m is None:
                raise ValueError(
                    f"Sensor '{s.id}' is an indoor sensor but has missing coordinates: "
                    f"x_m={s.x_m}, y_m={s.y_m}, z_m={s.z_m}. Positions cannot be guessed or defaulted."
                )

            # Check bounds
            if not (0.0 <= s.x_m <= enc.length_m):
                raise ValueError(
                    f"Sensor '{s.id}' X position ({s.x_m} m) is outside enclosure length bounds [0.0, {enc.length_m} m]."
                )
            if not (0.0 <= s.y_m <= enc.width_m):
                raise ValueError(
                    f"Sensor '{s.id}' Y position ({s.y_m} m) is outside enclosure width bounds [0.0, {enc.width_m} m]."
                )
            if not (0.0 <= s.z_m <= enc.height_m):
                raise ValueError(
                    f"Sensor '{s.id}' Z position ({s.z_m} m) is outside enclosure height bounds [0.0, {enc.height_m} m]."
                )

        return self


def load_sensors_config(path: str | Path = "configs/sensors.yaml") -> SensorsConfig:
    """Load and validate sensors and spatial configuration from YAML."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Sensors configuration file not found: {p.resolve()}")

    with open(p, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    if not isinstance(raw, dict):
        raise ValueError(f"Invalid YAML structure in {p}: expected dictionary.")

    return SensorsConfig.model_validate(raw)
