"""
tests/test_spatial_engine.py
----------------------------
Unit tests for Gate S2:
- Configuration validation (missing/out-of-bounds sensor coordinates)
- Deterministic 3D interpolation (constant field, linear gradient, sensor colocation)
- Hull and max-distance masking
- Leave-one-out cross validation (LOOCV) analytical verification
- Reduced confidence and minimum sensor threshold enforcement
"""

import math
import pytest
from pathlib import Path

pytestmark = pytest.mark.skip(reason="Spatial 3D engine disabled in hardware adaptation (sensors are functional, not spatially distributed)")

from aervyra.spatial.config import (
    EnclosureConfig,
    GridConfig,
    SensorDef,
    SensorsConfig,
    SpatialSettings,
    load_sensors_config,
)
from aervyra.spatial.interpolator import (
    SensorPoint,
    SpatialInterpolator,
    compute_loocv,
)


@pytest.fixture
def valid_config() -> SensorsConfig:
    return load_sensors_config("configs/sensors.yaml")


@pytest.fixture
def four_sensors() -> list[SensorPoint]:
    """Four indoor sensors forming a 3D box inside a 0.3x0.3x0.2 enclosure."""
    return [
        SensorPoint(id="s_core", x=0.15, y=0.15, z=0.10, temp_c=24.0),
        SensorPoint(id="s_north", x=0.15, y=0.25, z=0.10, temp_c=25.0),
        SensorPoint(id="s_south", x=0.15, y=0.05, z=0.10, temp_c=23.0),
        SensorPoint(id="s_top", x=0.15, y=0.15, z=0.18, temp_c=24.5),
    ]


# ---------------------------------------------------------------------------
# 1. Configuration Validation Tests
# ---------------------------------------------------------------------------

def test_load_sensors_config_success(valid_config: SensorsConfig):
    assert valid_config.enclosure.length_m == 0.30
    assert valid_config.enclosure.width_m == 0.30
    assert valid_config.enclosure.height_m == 0.20
    assert len(valid_config.sensors) >= 4
    assert valid_config.spatial.min_valid_sensors == 3


def test_config_rejects_out_of_bounds_x():
    with pytest.raises(ValueError, match="Sensor 's_bad' X position .* outside enclosure"):
        SensorsConfig(
            enclosure=EnclosureConfig(length_m=0.30, width_m=0.30, height_m=0.20),
            sensors=[
                SensorDef(id="s1", label="S1", type="DS18B20", x_m=0.1, y_m=0.1, z_m=0.1, is_indoor=True),
                SensorDef(id="s2", label="S2", type="DS18B20", x_m=0.2, y_m=0.2, z_m=0.1, is_indoor=True),
                SensorDef(id="s_bad", label="Bad X", type="DS18B20", x_m=0.35, y_m=0.1, z_m=0.1, is_indoor=True),
            ],
            spatial=SpatialSettings(),
        )


def test_config_rejects_out_of_bounds_z():
    with pytest.raises(ValueError, match="Sensor 's_high' Z position .* outside enclosure"):
        SensorsConfig(
            enclosure=EnclosureConfig(length_m=0.30, width_m=0.30, height_m=0.20),
            sensors=[
                SensorDef(id="s1", label="S1", type="DS18B20", x_m=0.1, y_m=0.1, z_m=0.1, is_indoor=True),
                SensorDef(id="s2", label="S2", type="DS18B20", x_m=0.2, y_m=0.2, z_m=0.1, is_indoor=True),
                SensorDef(id="s_high", label="High Z", type="DS18B20", x_m=0.1, y_m=0.1, z_m=0.25, is_indoor=True),
            ],
            spatial=SpatialSettings(),
        )


def test_config_rejects_missing_indoor_coordinates():
    with pytest.raises(ValueError, match="Sensor 's_missing' is an indoor sensor but has missing coordinates"):
        SensorsConfig(
            enclosure=EnclosureConfig(length_m=0.30, width_m=0.30, height_m=0.20),
            sensors=[
                SensorDef(id="s1", label="S1", type="DS18B20", x_m=0.1, y_m=0.1, z_m=0.1, is_indoor=True),
                SensorDef(id="s2", label="S2", type="DS18B20", x_m=0.2, y_m=0.2, z_m=0.1, is_indoor=True),
                SensorDef(id="s_missing", label="No Pos", type="DS18B20", x_m=None, y_m=0.1, z_m=0.1, is_indoor=True),
            ],
            spatial=SpatialSettings(),
        )


def test_config_rejects_fewer_than_min_valid_sensors():
    with pytest.raises(ValueError, match="Spatial configuration invalid: only 2 indoor sensors configured"):
        SensorsConfig(
            enclosure=EnclosureConfig(length_m=0.30, width_m=0.30, height_m=0.20),
            sensors=[
                SensorDef(id="s1", label="S1", type="DS18B20", x_m=0.1, y_m=0.1, z_m=0.1, is_indoor=True),
                SensorDef(id="s2", label="S2", type="DS18B20", x_m=0.2, y_m=0.2, z_m=0.1, is_indoor=True),
            ],
            spatial=SpatialSettings(min_valid_sensors=3),
        )


# ---------------------------------------------------------------------------
# 2. Interpolation Physics & Determinism Tests
# ---------------------------------------------------------------------------

def test_constant_field_returns_constant():
    """If all sensors measure C, all interpolated cells must evaluate exactly to C."""
    interp = SpatialInterpolator(max_distance_to_sensor_m=0.20, hull_margin_m=0.05)
    sensors = [
        SensorPoint("s1", 0.10, 0.10, 0.10, 22.5),
        SensorPoint("s2", 0.20, 0.10, 0.10, 22.5),
        SensorPoint("s3", 0.15, 0.20, 0.10, 22.5),
    ]

    # Test center point
    val, _ = interp.estimate_point((0.15, 0.13, 0.10), sensors)
    assert val is not None
    assert pytest.approx(val, abs=1e-5) == 22.5

    # Test full slice
    field = interp.interpolate_slice(sensors, (0.10, 0.20), (0.10, 0.20), z_slice_m=0.10, nx=5, ny=5)
    valid_cells = [v for row in field.estimates for v in row if v is not None]
    assert len(valid_cells) > 0
    for v in valid_cells:
        assert pytest.approx(v, abs=1e-5) == 22.5


def test_estimate_at_sensor_position_matches_reading(four_sensors: list[SensorPoint]):
    """At the exact coordinate of a sensor, estimate must equal its reading."""
    interp = SpatialInterpolator()
    for s in four_sensors:
        val, dist = interp.estimate_point((s.x, s.y, s.z), four_sensors)
        assert dist < 1e-5
        assert val is not None
        assert pytest.approx(val, abs=1e-5) == s.temp_c


def test_linear_field_interpolation():
    """In a linear gradient along Y, midpoints must reflect monotonic interpolation."""
    interp = SpatialInterpolator(max_distance_to_sensor_m=0.20, hull_margin_m=0.05)
    sensors = [
        SensorPoint("s_low", 0.15, 0.05, 0.10, 20.0),
        SensorPoint("s_mid", 0.15, 0.15, 0.10, 25.0),
        SensorPoint("s_high", 0.15, 0.25, 0.10, 30.0),
    ]
    # Point at y=0.10 (between s_low and s_mid)
    val, _ = interp.estimate_point((0.15, 0.10, 0.10), sensors)
    assert val is not None
    assert 20.0 < val < 25.0


def test_cells_beyond_max_distance_are_masked():
    """Cells farther than max_distance_to_sensor_m must evaluate to None (null), not 0."""
    interp = SpatialInterpolator(max_distance_to_sensor_m=0.05, hull_margin_m=0.10)
    sensors = [
        SensorPoint("s1", 0.10, 0.10, 0.10, 22.0),
        SensorPoint("s2", 0.12, 0.10, 0.10, 23.0),
        SensorPoint("s3", 0.11, 0.12, 0.10, 24.0),
    ]
    # Point 0.20m away from all sensors
    val, dist = interp.estimate_point((0.25, 0.25, 0.10), sensors)
    assert val is None
    assert dist > 0.05


def test_cells_outside_hull_plus_margin_are_masked():
    """Points outside convex hull plus hull_margin_m must evaluate to None."""
    interp = SpatialInterpolator(max_distance_to_sensor_m=0.50, hull_margin_m=0.02)
    sensors = [
        SensorPoint("s1", 0.10, 0.10, 0.10, 22.0),
        SensorPoint("s2", 0.20, 0.10, 0.10, 23.0),
        SensorPoint("s3", 0.15, 0.20, 0.10, 24.0),
    ]
    # Point at x=0.01 is outside [0.10 - 0.02, 0.20 + 0.02]
    val, _ = interp.estimate_point((0.01, 0.10, 0.10), sensors)
    assert val is None


def test_fewer_than_min_sensors_raises():
    interp = SpatialInterpolator(min_valid_sensors=3)
    sensors = [
        SensorPoint("s1", 0.10, 0.10, 0.10, 22.0),
        SensorPoint("s2", 0.20, 0.10, 0.10, 23.0),
    ]
    with pytest.raises(ValueError, match="Insufficient valid sensors: got 2"):
        interp.estimate_point((0.15, 0.10, 0.10), sensors)


def test_reduced_confidence_flag_set():
    interp = SpatialInterpolator(min_valid_sensors=3, low_confidence_below=4)
    # 3 sensors is valid (>= 3) but < low_confidence_below (4)
    sensors = [
        SensorPoint("s1", 0.10, 0.10, 0.10, 22.0),
        SensorPoint("s2", 0.20, 0.10, 0.10, 23.0),
        SensorPoint("s3", 0.15, 0.20, 0.10, 24.0),
    ]
    field = interp.interpolate_slice(sensors, (0.10, 0.20), (0.10, 0.20), z_slice_m=0.10)
    assert field.valid_sensor_count == 3
    assert field.reduced_confidence is True


def test_loocv_matches_hand_computation():
    """
    Fixture with 3 collinear sensors along X at y=0, z=0:
    s1 at x=0, T=10
    s2 at x=1, T=20
    s3 at x=2, T=30
    For held-out s2 (x=1):
    Distance to s1 is 1 (weight = 1/1^2 = 1)
    Distance to s3 is 1 (weight = 1/1^2 = 1)
    Estimated T2 = (1*10 + 1*30) / (1 + 1) = 20.0
    Error = 20.0 - 20.0 = 0.0
    """
    sensors = [
        SensorPoint("s1", 0.0, 0.0, 0.0, 10.0),
        SensorPoint("s2", 1.0, 0.0, 0.0, 20.0),
        SensorPoint("s3", 2.0, 0.0, 0.0, 30.0),
    ]
    report = compute_loocv(sensors, power=2.0)
    s2_res = next(r for r in report.sensor_results if r.sensor_id == "s2")
    assert pytest.approx(s2_res.estimated_c, abs=1e-3) == 20.0
    assert pytest.approx(s2_res.error_c, abs=1e-3) == 0.0


def test_interpolation_is_deterministic(four_sensors: list[SensorPoint]):
    """Multiple evaluations with identical inputs produce bitwise identical results."""
    interp = SpatialInterpolator()
    res1 = interp.interpolate_slice(four_sensors, (0.10, 0.20), (0.05, 0.25), z_slice_m=0.10, nx=10, ny=10)
    res2 = interp.interpolate_slice(four_sensors, (0.10, 0.20), (0.05, 0.25), z_slice_m=0.10, nx=10, ny=10)
    assert res1.estimates == res2.estimates
    assert res1.distance_to_nearest_m == res2.distance_to_nearest_m
    assert res1.scale_min_c == res2.scale_min_c
    assert res1.scale_max_c == res2.scale_max_c
