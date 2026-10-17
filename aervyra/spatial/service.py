"""
aervyra/spatial/service.py
--------------------------
Service layer for 3D spatial field queries, sensor temporal alignment,
reading validation, cache management, and data extraction.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from aervyra.spatial.config import SensorsConfig, load_sensors_config
from aervyra.spatial.interpolator import (
    FieldEstimate,
    LoocvReport,
    SensorPoint,
    SpatialInterpolator,
    compute_loocv,
)


class SpatialCache:
    """In-memory cache keyed by query parameters and data version."""

    def __init__(self) -> None:
        self.data_version: int = 1
        self._cache: dict[str, Any] = {}

    def get(self, key: str) -> Optional[Any]:
        version_key = f"v{self.data_version}:{key}"
        return self._cache.get(version_key)

    def set(self, key: str, value: Any) -> None:
        version_key = f"v{self.data_version}:{key}"
        self._cache[version_key] = value

    def invalidate(self) -> None:
        self.data_version += 1
        self._cache.clear()


# Global cache instance
_SPATIAL_CACHE = SpatialCache()


def invalidate_spatial_cache() -> None:
    """Invalidate all spatial query caches."""
    _SPATIAL_CACHE.invalidate()


def _parse_iso(ts_str: str) -> datetime:
    """Parse ISO timestamp with fallback."""
    clean = ts_str.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(clean)
    except Exception:
        return datetime.now(timezone.utc)


def extract_sensor_readings(
    conn: sqlite3.Connection,
    cfg: SensorsConfig,
    source: str,
    run_id: Optional[str] = None,
    batch_id: Optional[str] = None,
    target_ts: Optional[str] = None,
) -> tuple[list[dict[str, Any]], list[SensorPoint], str]:
    """
    Query telemetry and extract time-aligned, validated sensor readings.
    Returns: (sensor_statuses, valid_sensor_points, effective_timestamp)
    """
    indoor_sensors = {s.id: s for s in cfg.sensors if s.is_indoor}
    sensor_statuses: list[dict[str, Any]] = []
    valid_points: list[SensorPoint] = []

    # 1. Querying from run (agent steps)
    if run_id:
        cur = conn.cursor()
        if target_ts:
            cur.execute(
                "SELECT ts, temp_c, sensor_fault, all_valid, source FROM steps "
                "WHERE run_id = ? AND LOWER(source) = ? AND ts <= ? "
                "ORDER BY ts DESC LIMIT 1",
                (run_id, source.lower(), target_ts),
            )
        else:
            cur.execute(
                "SELECT ts, temp_c, sensor_fault, all_valid, source FROM steps "
                "WHERE run_id = ? AND LOWER(source) = ? "
                "ORDER BY ts DESC LIMIT 1",
                (run_id, source.lower()),
            )
        row = cur.fetchone()
        if not row:
            raise KeyError(f"No telemetry found for run_id '{run_id}' and source '{source}'")

        effective_ts = str(row[0])
        temp_c = float(row[1]) if row[1] is not None else None
        sensor_fault = bool(row[2])
        all_valid = bool(row[3])

        # Evaluate sample age
        row_dt = _parse_iso(effective_ts)
        target_dt = _parse_iso(target_ts) if target_ts else row_dt
        age_s = max(0.0, (target_dt - row_dt).total_seconds())

        for s_id, s_def in indoor_sensors.items():
            fault_reason: Optional[str] = None
            is_valid = True
            s_temp = temp_c

            if s_temp is None:
                is_valid = False
                fault_reason = "No sensor reading recorded"
            elif s_temp == 85.0:
                is_valid = False
                fault_reason = "DS18B20 85.0°C sentinel glitch detected"
            elif s_temp == -127.0:
                is_valid = False
                fault_reason = "DS18B20 disconnect sentinel (-127.0°C)"
            elif not (-10.0 <= s_temp <= 60.0):
                is_valid = False
                fault_reason = f"Temperature {s_temp}°C outside physical limits [-10, 60]"
            elif sensor_fault or not all_valid:
                is_valid = False
                fault_reason = "Validation layer flagged sensor fault"
            elif age_s > cfg.spatial.stale_after_s:
                is_valid = False
                fault_reason = f"Reading stale ({age_s:.1f}s > {cfg.spatial.stale_after_s:.1f}s limit)"

            status_entry = {
                "id": s_id,
                "label": s_def.label,
                "position": {"x": s_def.x_m, "y": s_def.y_m, "z": s_def.z_m},
                "latest_value": round(s_temp, 2) if (is_valid and s_temp is not None) else None,
                "sample_age_s": round(age_s, 1),
                "is_valid": is_valid,
                "fault_reason": fault_reason,
            }
            sensor_statuses.append(status_entry)

            if is_valid and s_temp is not None and s_def.x_m is not None and s_def.y_m is not None and s_def.z_m is not None:
                valid_points.append(
                    SensorPoint(
                        id=s_id,
                        x=s_def.x_m,
                        y=s_def.y_m,
                        z=s_def.z_m,
                        temp_c=s_temp,
                    )
                )

        return sensor_statuses, valid_points, effective_ts

    # 2. Querying from import batch
    if batch_id:
        cur = conn.cursor()
        # Check batch source and status
        cur.execute("SELECT source, is_active FROM import_batches WHERE batch_id = ?", (batch_id,))
        b_row = cur.fetchone()
        if not b_row:
            raise KeyError(f"Import batch '{batch_id}' not found")
        if b_row[0].lower() != source.lower():
            raise ValueError(
                f"Batch '{batch_id}' source is '{b_row[0]}', does not match requested source '{source}'"
            )

        # Get rows from import_rows
        if target_ts:
            cur.execute(
                "SELECT ts, sensor_id, temp_c FROM import_rows "
                "WHERE batch_id = ? AND ts <= ? "
                "ORDER BY ts DESC LIMIT 100",
                (batch_id, target_ts),
            )
        else:
            cur.execute(
                "SELECT ts, sensor_id, temp_c FROM import_rows "
                "WHERE batch_id = ? "
                "ORDER BY ts DESC LIMIT 100",
                (batch_id,),
            )
        rows = cur.fetchall()
        if not rows:
            raise KeyError(f"No imported sensor rows found for batch '{batch_id}'")

        effective_ts = str(rows[0][0])
        row_dt = _parse_iso(effective_ts)
        target_dt = _parse_iso(target_ts) if target_ts else row_dt

        # Group readings by sensor_id or fallback to general temp_c
        readings_map: dict[str, tuple[float, float]] = {}
        for r in rows:
            r_ts, s_id, t_val = r[0], r[1], r[2]
            if t_val is not None:
                r_age = max(0.0, (target_dt - _parse_iso(r_ts)).total_seconds())
                if s_id and s_id not in readings_map:
                    readings_map[s_id] = (float(t_val), r_age)
                elif not s_id and "generic" not in readings_map:
                    readings_map["generic"] = (float(t_val), r_age)

        for s_id, s_def in indoor_sensors.items():
            fault_reason = None
            is_valid = True
            reading_data = readings_map.get(s_id) or readings_map.get("generic")

            if not reading_data:
                is_valid = False
                fault_reason = "No sensor reading recorded in batch"
                val = None
                age_s = 0.0
            else:
                val, age_s = reading_data
                if val == 85.0:
                    is_valid = False
                    fault_reason = "DS18B20 85.0°C sentinel glitch detected"
                elif val == -127.0:
                    is_valid = False
                    fault_reason = "DS18B20 disconnect sentinel (-127.0°C)"
                elif not (-10.0 <= val <= 60.0):
                    is_valid = False
                    fault_reason = f"Temperature {val}°C outside physical limits [-10, 60]"
                elif age_s > cfg.spatial.stale_after_s:
                    is_valid = False
                    fault_reason = f"Reading stale ({age_s:.1f}s > {cfg.spatial.stale_after_s:.1f}s limit)"

            status_entry = {
                "id": s_id,
                "label": s_def.label,
                "position": {"x": s_def.x_m, "y": s_def.y_m, "z": s_def.z_m},
                "latest_value": round(val, 2) if (is_valid and val is not None) else None,
                "sample_age_s": round(age_s, 1),
                "is_valid": is_valid,
                "fault_reason": fault_reason,
            }
            sensor_statuses.append(status_entry)

            if is_valid and val is not None and s_def.x_m is not None and s_def.y_m is not None and s_def.z_m is not None:
                valid_points.append(
                    SensorPoint(
                        id=s_id,
                        x=s_def.x_m,
                        y=s_def.y_m,
                        z=s_def.z_m,
                        temp_c=val,
                    )
                )

        return sensor_statuses, valid_points, effective_ts

    raise ValueError("Either 'run_id' or 'batch_id' must be specified.")
