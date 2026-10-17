"""
aervyra/spatial/interpolator.py
-------------------------------
Pure, deterministic 3D temperature field interpolation, boundary masking,
and leave-one-out cross-validation (LOOCV).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

import numpy as np


@dataclass(frozen=True)
class SensorPoint:
    """Represents a validated spatial sensor observation."""
    id: str
    x: float
    y: float
    z: float
    temp_c: float


@dataclass
class FieldEstimate:
    """Output of spatial interpolation across a grid or slice."""
    nx: int
    ny: int
    nz: int
    x_coords: list[float]
    y_coords: list[float]
    z_coords: list[float]
    estimates: list[Any]               # 2D or 3D nested list of Optional[float]
    distance_to_nearest_m: list[Any]   # 2D or 3D nested list of Optional[float]
    valid_sensor_count: int
    reduced_confidence: bool
    scale_min_c: Optional[float]
    scale_max_c: Optional[float]
    method: str
    parameters: dict[str, Any]


@dataclass
class LoocvSensorResult:
    sensor_id: str
    measured_c: float
    estimated_c: float
    error_c: float


@dataclass
class LoocvReport:
    samples_evaluated: int
    overall_rmse_c: float
    overall_bias_c: float
    sensor_results: list[LoocvSensorResult]


def _is_in_hull_plus_margin(
    pt: tuple[float, float, float],
    sensor_coords: np.ndarray,
    margin_m: float,
) -> bool:
    """
    Check if a 3D point is within the sensor convex hull expanded by margin_m.
    Handles 3D Delaunay, coplanar 2D projections, or bounding boxes.
    """
    px, py, pz = pt
    # Quick axis-aligned bounding box rejection
    min_bounds = np.min(sensor_coords, axis=0) - margin_m
    max_bounds = np.max(sensor_coords, axis=0) + margin_m
    if (px < min_bounds[0] or px > max_bounds[0] or
        py < min_bounds[1] or py > max_bounds[1] or
        pz < min_bounds[2] or pz > max_bounds[2]):
        return False

    # Check distance to nearest sensor
    dists = np.linalg.norm(sensor_coords - np.array(pt), axis=1)
    if np.min(dists) <= margin_m:
        return True

    # If 4+ non-coplanar points, attempt Delaunay tetrahedral containment
    if len(sensor_coords) >= 4:
        try:
            from scipy.spatial import Delaunay
            tri = Delaunay(sensor_coords)
            if tri.find_simplex(np.array(pt)) >= 0:
                return True
        except Exception:
            pass

    # If coplanar in Z (e.g. all sensors at similar height), check 2D polygon in XY
    z_span = np.max(sensor_coords[:, 2]) - np.min(sensor_coords[:, 2])
    if z_span <= margin_m:
        # Check Z distance
        if abs(pz - np.mean(sensor_coords[:, 2])) > margin_m:
            return False
        try:
            from scipy.spatial import Delaunay
            tri2d = Delaunay(sensor_coords[:, :2])
            if tri2d.find_simplex(np.array([px, py])) >= 0:
                return True
        except Exception:
            pass

    # Fallback: if within margin of any line segment between sensors
    for i in range(len(sensor_coords)):
        for j in range(i + 1, len(sensor_coords)):
            p1 = sensor_coords[i]
            p2 = sensor_coords[j]
            seg = p2 - p1
            seg_len_sq = np.dot(seg, seg)
            if seg_len_sq > 1e-12:
                t = max(0.0, min(1.0, np.dot(np.array(pt) - p1, seg) / seg_len_sq))
                proj = p1 + t * seg
                if np.linalg.norm(np.array(pt) - proj) <= margin_m:
                    return True

    return False


class SpatialInterpolator:
    """
    Deterministic spatial interpolator for 3D temperature fields.
    """

    def __init__(
        self,
        method: str = "idw",
        parameters: Optional[dict[str, Any]] = None,
        max_distance_to_sensor_m: float = 0.15,
        hull_margin_m: float = 0.03,
        min_valid_sensors: int = 3,
        low_confidence_below: int = 4,
    ) -> None:
        self.method = method.lower()
        if self.method not in ("idw", "rbf"):
            raise ValueError(f"Unsupported spatial interpolation method: {method}")
        self.parameters = parameters or {"power": 2.0}
        self.power = float(self.parameters.get("power", 2.0))
        self.max_distance_to_sensor_m = float(max_distance_to_sensor_m)
        self.hull_margin_m = float(hull_margin_m)
        self.min_valid_sensors = int(min_valid_sensors)
        self.low_confidence_below = int(low_confidence_below)

    def estimate_point(
        self,
        pt: tuple[float, float, float],
        sensors: Sequence[SensorPoint],
    ) -> tuple[Optional[float], float]:
        """
        Estimate temperature at a single 3D coordinate (x, y, z).
        Returns (estimated_temp_c, min_distance_m).
        """
        if len(sensors) < self.min_valid_sensors:
            raise ValueError(
                f"Insufficient valid sensors: got {len(sensors)}, minimum required is {self.min_valid_sensors}"
            )

        coords = np.array([[s.x, s.y, s.z] for s in sensors], dtype=np.float64)
        temps = np.array([s.temp_c for s in sensors], dtype=np.float64)
        target = np.array(pt, dtype=np.float64)

        dists = np.linalg.norm(coords - target, axis=1)
        min_dist = float(np.min(dists))

        # Check max distance mask
        if min_dist > self.max_distance_to_sensor_m:
            return None, min_dist

        # Check hull + margin mask
        if not _is_in_hull_plus_margin(pt, coords, self.hull_margin_m):
            return None, min_dist

        # Exact match at sensor position
        if min_dist < 1e-6:
            idx = int(np.argmin(dists))
            return float(temps[idx]), min_dist

        # IDW calculation
        inv_weights = 1.0 / (dists ** self.power)
        sum_weights = np.sum(inv_weights)
        if sum_weights < 1e-12:
            return None, min_dist

        est = float(np.sum(inv_weights * temps) / sum_weights)
        return est, min_dist

    def interpolate_slice(
        self,
        sensors: Sequence[SensorPoint],
        x_range: tuple[float, float],
        y_range: tuple[float, float],
        z_slice_m: float,
        nx: int = 15,
        ny: int = 15,
    ) -> FieldEstimate:
        """
        Interpolate a 2D horizontal slice at height z_slice_m.
        """
        if len(sensors) < self.min_valid_sensors:
            raise ValueError(
                f"Insufficient valid sensors: got {len(sensors)}, minimum required is {self.min_valid_sensors}"
            )

        xs = np.linspace(x_range[0], x_range[1], nx)
        ys = np.linspace(y_range[0], y_range[1], ny)

        estimates_2d: list[list[Optional[float]]] = []
        dists_2d: list[list[float]] = []

        valid_values: list[float] = []

        for j in range(ny):
            row_est: list[Optional[float]] = []
            row_dist: list[float] = []
            y = float(ys[j])
            for i in range(nx):
                x = float(xs[i])
                est, dist = self.estimate_point((x, y, z_slice_m), sensors)
                row_est.append(round(est, 3) if est is not None else None)
                row_dist.append(round(dist, 4))
                if est is not None:
                    valid_values.append(est)
            estimates_2d.append(row_est)
            dists_2d.append(row_dist)

        scale_min = round(float(np.min(valid_values)), 2) if valid_values else None
        scale_max = round(float(np.max(valid_values)), 2) if valid_values else None
        reduced_conf = len(sensors) < self.low_confidence_below

        return FieldEstimate(
            nx=nx,
            ny=ny,
            nz=1,
            x_coords=[round(float(x), 4) for x in xs],
            y_coords=[round(float(y), 4) for y in ys],
            z_coords=[round(z_slice_m, 4)],
            estimates=estimates_2d,
            distance_to_nearest_m=dists_2d,
            valid_sensor_count=len(sensors),
            reduced_confidence=reduced_conf,
            scale_min_c=scale_min,
            scale_max_c=scale_max,
            method=self.method,
            parameters=self.parameters,
        )


def compute_loocv(
    sensors: Sequence[SensorPoint],
    method: str = "idw",
    parameters: Optional[dict[str, Any]] = None,
    power: float = 2.0,
) -> LoocvReport:
    """
    Leave-one-sensor-out cross-validation (LOOCV).
    For each sensor, holds it out and estimates its temperature from the remaining sensors.
    """
    if len(sensors) < 3:
        raise ValueError(f"LOOCV requires at least 3 sensors, got {len(sensors)}")

    params = parameters or {"power": power}
    p = float(params.get("power", power))
    results: list[LoocvSensorResult] = []
    errors: list[float] = []

    for i, held_out in enumerate(sensors):
        remaining = [s for j, s in enumerate(sensors) if j != i]
        # Calculate IDW estimate at held_out position
        weights = []
        for s in remaining:
            d = math.sqrt((held_out.x - s.x) ** 2 + (held_out.y - s.y) ** 2 + (held_out.z - s.z) ** 2)
            if d < 1e-6:
                d = 1e-6
            w = 1.0 / (d ** p)
            weights.append((w, s.temp_c))

        sum_w = sum(w for w, _ in weights)
        est = sum(w * t for w, t in weights) / sum_w if sum_w > 0 else held_out.temp_c
        err = est - held_out.temp_c

        results.append(
            LoocvSensorResult(
                sensor_id=held_out.id,
                measured_c=round(held_out.temp_c, 3),
                estimated_c=round(est, 3),
                error_c=round(err, 3),
            )
        )
        errors.append(err)

    rmse = math.sqrt(sum(e * e for e in errors) / len(errors))
    bias = sum(errors) / len(errors)

    return LoocvReport(
        samples_evaluated=len(sensors),
        overall_rmse_c=round(rmse, 4),
        overall_bias_c=round(bias, 4),
        sensor_results=results,
    )
