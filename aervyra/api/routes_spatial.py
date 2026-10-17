"""
aervyra/api/routes_spatial.py
-----------------------------
FastAPI router for 3D spatial temperature field, time series replay,
leave-one-out cross validation (LOOCV), and sensor configuration.
Protected under RBAC with role viewer+.
Zero Actuation Invariant: Never touches plant hardware or sends control commands.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from aervyra.api.audit import record_audit_entry
from aervyra.api.auth import Role
from aervyra.api.dependencies import get_current_user, get_db, require_role
from aervyra.spatial.config import load_sensors_config
from aervyra.spatial.interpolator import SpatialInterpolator, compute_loocv
from aervyra.spatial.service import (
    _SPATIAL_CACHE,
    extract_sensor_readings,
)

router = APIRouter(prefix="/spatial", tags=["Spatial"])


# ---------------------------------------------------------------------------
# GET /spatial/config
# ---------------------------------------------------------------------------


@router.get(
    "/config",
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Get spatial enclosure geometry, sensor layout, and grid settings",
)
def get_spatial_config(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = load_sensors_config("configs/sensors.yaml")
    return {
        "enclosure": {
            "length_m": cfg.enclosure.length_m,
            "width_m": cfg.enclosure.width_m,
            "height_m": cfg.enclosure.height_m,
        },
        "sensors": [
            {
                "id": s.id,
                "label": s.label,
                "type": s.type,
                "channel": s.channel,
                "position": {"x": s.x_m, "y": s.y_m, "z": s.z_m},
                "is_indoor": s.is_indoor,
            }
            for s in cfg.sensors
        ],
        "grid": {
            "nx": cfg.spatial.grid.nx,
            "ny": cfg.spatial.grid.ny,
            "nz": cfg.spatial.grid.nz,
            "slice_height_m": cfg.spatial.grid.slice_height_m,
        },
        "limits": {
            "max_distance_to_sensor_m": cfg.spatial.max_distance_to_sensor_m,
            "hull_margin_m": cfg.spatial.hull_margin_m,
            "stale_after_s": cfg.spatial.stale_after_s,
            "min_valid_sensors": cfg.spatial.min_valid_sensors,
            "low_confidence_below": cfg.spatial.low_confidence_below,
        },
    }


get_spatial_config._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /spatial
# ---------------------------------------------------------------------------


@router.get(
    "",
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Get 3D spatial field snapshot at target timestamp",
)
def get_spatial_snapshot(
    request: Request,
    source: str = Query(..., description="Data source: 'simulator' or 'hardware'"),
    run_id: Optional[str] = Query(None, description="Run ID from telemetry steps"),
    batch_id: Optional[str] = Query(None, description="Import batch ID"),
    ts: Optional[str] = Query(None, description="ISO timestamp of target sample"),
    z_slice: Optional[float] = Query(None, description="Horizontal slice height (m)"),
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    src_lower = source.strip().lower()
    if src_lower not in ("simulator", "hardware"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Query parameter 'source' must be explicitly 'simulator' or 'hardware'.",
        )

    if (run_id is None and batch_id is None) or (run_id is not None and batch_id is not None):
        record_audit_entry(
            db,
            action="SPATIAL_REFUSAL",
            target="spatial_snapshot",
            details={"error": "Must specify exactly one of 'run_id' or 'batch_id'"},
            user=current_user,
            source_context=src_lower,
            success=False,
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Must specify exactly one of 'run_id' or 'batch_id'.",
        )

    cache_key = f"snap:{src_lower}:{run_id}:{batch_id}:{ts}:{z_slice}"
    cached = _SPATIAL_CACHE.get(cache_key)
    if cached is not None:
        return cached

    cfg = load_sensors_config("configs/sensors.yaml")

    try:
        sensor_statuses, valid_points, effective_ts = extract_sensor_readings(
            conn=db,
            cfg=cfg,
            source=src_lower,
            run_id=run_id,
            batch_id=batch_id,
            target_ts=ts,
        )
    except KeyError as exc:
        record_audit_entry(
            db,
            action="SPATIAL_REFUSAL",
            target="spatial_snapshot",
            details={"error": str(exc)},
            user=current_user,
            source_context=src_lower,
            success=False,
        )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:
        record_audit_entry(
            db,
            action="SPATIAL_REFUSAL",
            target="spatial_snapshot",
            details={"error": str(exc)},
            user=current_user,
            source_context=src_lower,
            success=False,
        )
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    # Minimum valid sensors check
    if len(valid_points) < cfg.spatial.min_valid_sensors:
        faulted = [
            {"id": s["id"], "reason": s["fault_reason"] or "Unknown fault"}
            for s in sensor_statuses
            if not s["is_valid"]
        ]
        record_audit_entry(
            db,
            action="SPATIAL_REFUSAL",
            target="spatial_snapshot",
            details={
                "reason": "insufficient_valid_sensors",
                "valid_count": len(valid_points),
                "min_required": cfg.spatial.min_valid_sensors,
                "faulted_sensors": faulted,
            },
            user=current_user,
            source_context=src_lower,
            success=False,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Spatial field interpolation refused: insufficient valid sensors",
                "valid_count": len(valid_points),
                "min_required": cfg.spatial.min_valid_sensors,
                "faulted_sensors": faulted,
            },
        )

    # Perform interpolation
    interp = SpatialInterpolator(
        method=cfg.spatial.method,
        parameters=cfg.spatial.parameters,
        max_distance_to_sensor_m=cfg.spatial.max_distance_to_sensor_m,
        hull_margin_m=cfg.spatial.hull_margin_m,
        min_valid_sensors=cfg.spatial.min_valid_sensors,
        low_confidence_below=cfg.spatial.low_confidence_below,
    )

    z_height = z_slice if z_slice is not None else (cfg.spatial.grid.slice_height_m or 0.10)
    field_res = interp.interpolate_slice(
        sensors=valid_points,
        x_range=(0.0, cfg.enclosure.length_m),
        y_range=(0.0, cfg.enclosure.width_m),
        z_slice_m=z_height,
        nx=cfg.spatial.grid.nx,
        ny=cfg.spatial.grid.ny,
    )

    method_desc = "estimated between sensors"
    if src_lower == "simulator":
        method_desc = "estimated between sensors (SIMULATED - single-zone lumped model)"

    payload = {
        "run_id": run_id,
        "batch_id": batch_id,
        "source": src_lower.upper(),
        "timestamp": effective_ts,
        "enclosure": {
            "length_m": cfg.enclosure.length_m,
            "width_m": cfg.enclosure.width_m,
            "height_m": cfg.enclosure.height_m,
        },
        "grid": {
            "nx": field_res.nx,
            "ny": field_res.ny,
            "nz": field_res.nz,
            "z_slice_m": z_height,
        },
        "sensors": sensor_statuses,
        "valid_sensor_count": field_res.valid_sensor_count,
        "reduced_confidence": field_res.reduced_confidence,
        "field": {
            "units": "celsius",
            "method": field_res.method,
            "method_description": method_desc,
            "parameters": field_res.parameters,
            "scale": {
                "min_c": field_res.scale_min_c,
                "max_c": field_res.scale_max_c,
            },
            "estimates": field_res.estimates,
            "distance_to_nearest_m": field_res.distance_to_nearest_m,
        },
        "tariff_window": "STANDARD",
    }

    _SPATIAL_CACHE.set(cache_key, payload)
    return payload


get_spatial_snapshot._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /spatial/series
# ---------------------------------------------------------------------------


@router.get(
    "/series",
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Get paginated spatial time series for replay slider",
)
def get_spatial_series(
    request: Request,
    source: str = Query(..., description="Data source: 'simulator' or 'hardware'"),
    run_id: Optional[str] = Query(None, description="Run ID"),
    batch_id: Optional[str] = Query(None, description="Batch ID"),
    from_ts: Optional[str] = Query(None, description="Start ISO timestamp"),
    to_ts: Optional[str] = Query(None, description="End ISO timestamp"),
    step_s: int = Query(60, ge=1, description="Decimation step in seconds"),
    limit: int = Query(30, ge=1, le=120, description="Page limit"),
    offset: int = Query(0, ge=0, description="Page offset"),
    z_slice: Optional[float] = Query(None, description="Slice height (m)"),
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    src_lower = source.strip().lower()
    if src_lower not in ("simulator", "hardware"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Source must be 'simulator' or 'hardware'.",
        )

    if (run_id is None and batch_id is None) or (run_id is not None and batch_id is not None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Must specify exactly one of 'run_id' or 'batch_id'.",
        )

    cur = db.cursor()
    if run_id:
        query = "SELECT DISTINCT ts FROM steps WHERE run_id = ? AND LOWER(source) = ?"
        params: list[Any] = [run_id, src_lower]
        if from_ts:
            query += " AND ts >= ?"
            params.append(from_ts)
        if to_ts:
            query += " AND ts <= ?"
            params.append(to_ts)
        query += " ORDER BY ts ASC"
        cur.execute(query, params)
        all_ts = [row[0] for row in cur.fetchall()]
    else:
        query = "SELECT DISTINCT ts FROM import_rows WHERE batch_id = ? AND LOWER(source) = ?"
        params = [batch_id, src_lower]
        if from_ts:
            query += " AND ts >= ?"
            params.append(from_ts)
        if to_ts:
            query += " AND ts <= ?"
            params.append(to_ts)
        query += " ORDER BY ts ASC"
        cur.execute(query, params)
        all_ts = [row[0] for row in cur.fetchall()]

    total_steps = len(all_ts)
    paged_ts = all_ts[offset : offset + limit]

    cfg = load_sensors_config("configs/sensors.yaml")
    interp = SpatialInterpolator(
        method=cfg.spatial.method,
        parameters=cfg.spatial.parameters,
        max_distance_to_sensor_m=cfg.spatial.max_distance_to_sensor_m,
        hull_margin_m=cfg.spatial.hull_margin_m,
        min_valid_sensors=cfg.spatial.min_valid_sensors,
        low_confidence_below=cfg.spatial.low_confidence_below,
    )
    z_height = z_slice if z_slice is not None else (cfg.spatial.grid.slice_height_m or 0.10)

    series_items = []
    for t_str in paged_ts:
        try:
            _, valid_points, effective_ts = extract_sensor_readings(
                conn=db,
                cfg=cfg,
                source=src_lower,
                run_id=run_id,
                batch_id=batch_id,
                target_ts=t_str,
            )
            if len(valid_points) >= cfg.spatial.min_valid_sensors:
                field_res = interp.interpolate_slice(
                    sensors=valid_points,
                    x_range=(0.0, cfg.enclosure.length_m),
                    y_range=(0.0, cfg.enclosure.width_m),
                    z_slice_m=z_height,
                    nx=cfg.spatial.grid.nx,
                    ny=cfg.spatial.grid.ny,
                )
                series_items.append(
                    {
                        "timestamp": effective_ts,
                        "valid_sensor_count": field_res.valid_sensor_count,
                        "reduced_confidence": field_res.reduced_confidence,
                        "scale": {"min_c": field_res.scale_min_c, "max_c": field_res.scale_max_c},
                        "estimates": field_res.estimates,
                    }
                )
        except Exception:
            continue

    record_audit_entry(
        db,
        action="SPATIAL_EXPORT",
        target=f"series:{run_id or batch_id}",
        details={"returned_steps": len(series_items), "total_steps": total_steps, "offset": offset, "limit": limit},
        user=current_user,
        source_context=src_lower,
        success=True,
    )

    return {
        "run_id": run_id,
        "batch_id": batch_id,
        "source": src_lower.upper(),
        "total_steps": total_steps,
        "returned_steps": len(series_items),
        "offset": offset,
        "limit": limit,
        "series": series_items,
    }


get_spatial_series._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /spatial/validation
# ---------------------------------------------------------------------------


@router.get(
    "/validation",
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Leave-one-sensor-out cross-validation (LOOCV) metrics",
)
def get_spatial_validation(
    request: Request,
    source: str = Query(..., description="Data source: 'simulator' or 'hardware'"),
    run_id: Optional[str] = Query(None, description="Run ID"),
    batch_id: Optional[str] = Query(None, description="Batch ID"),
    from_ts: Optional[str] = Query(None, description="Start timestamp"),
    to_ts: Optional[str] = Query(None, description="End timestamp"),
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    src_lower = source.strip().lower()
    if src_lower not in ("simulator", "hardware"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Source must be 'simulator' or 'hardware'.",
        )

    if (run_id is None and batch_id is None) or (run_id is not None and batch_id is not None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Must specify exactly one of 'run_id' or 'batch_id'.",
        )

    cfg = load_sensors_config("configs/sensors.yaml")

    # Sample timestamps across the requested range
    cur = db.cursor()
    if run_id:
        query = "SELECT DISTINCT ts FROM steps WHERE run_id = ? AND LOWER(source) = ?"
        params: list[Any] = [run_id, src_lower]
        if from_ts:
            query += " AND ts >= ?"
            params.append(from_ts)
        if to_ts:
            query += " AND ts <= ?"
            params.append(to_ts)
        query += " ORDER BY ts ASC LIMIT 50"
        cur.execute(query, params)
        sample_ts = [row[0] for row in cur.fetchall()]
    else:
        query = "SELECT DISTINCT ts FROM import_rows WHERE batch_id = ? AND LOWER(source) = ?"
        params = [batch_id, src_lower]
        if from_ts:
            query += " AND ts >= ?"
            params.append(from_ts)
        if to_ts:
            query += " AND ts <= ?"
            params.append(to_ts)
        query += " ORDER BY ts ASC LIMIT 50"
        cur.execute(query, params)
        sample_ts = [row[0] for row in cur.fetchall()]

    if not sample_ts:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No telemetry samples found for validation")

    sensor_stats: dict[str, dict[str, Any]] = {}
    total_loocv_errors: list[float] = []

    for t_str in sample_ts:
        try:
            _, valid_points, _ = extract_sensor_readings(
                conn=db,
                cfg=cfg,
                source=src_lower,
                run_id=run_id,
                batch_id=batch_id,
                target_ts=t_str,
            )
            if len(valid_points) >= 3:
                report = compute_loocv(
                    sensors=valid_points,
                    method=cfg.spatial.method,
                    parameters=cfg.spatial.parameters,
                )
                for res in report.sensor_results:
                    if res.sensor_id not in sensor_stats:
                        sensor_stats[res.sensor_id] = {
                            "samples": 0,
                            "measured_sum": 0.0,
                            "estimated_sum": 0.0,
                            "errors": [],
                        }
                    sensor_stats[res.sensor_id]["samples"] += 1
                    sensor_stats[res.sensor_id]["measured_sum"] += res.measured_c
                    sensor_stats[res.sensor_id]["estimated_sum"] += res.estimated_c
                    sensor_stats[res.sensor_id]["errors"].append(res.error_c)
                    total_loocv_errors.append(res.error_c)
        except Exception:
            continue

    if not total_loocv_errors:
        record_audit_entry(
            db,
            action="SPATIAL_REFUSAL",
            target=f"validation:{run_id or batch_id}",
            details={"reason": "Insufficient valid multi-sensor points for LOOCV"},
            user=current_user,
            source_context=src_lower,
            success=False,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Insufficient valid multi-sensor samples to perform leave-one-out cross validation.",
        )

    sensor_reports = []
    for s_id, data in sensor_stats.items():
        n = data["samples"]
        errs = data["errors"]
        rmse = (sum(e * e for e in errs) / n) ** 0.5
        bias = sum(errs) / n
        sensor_reports.append(
            {
                "sensor_id": s_id,
                "samples": n,
                "mean_measured_c": round(data["measured_sum"] / n, 2),
                "mean_estimated_c": round(data["estimated_sum"] / n, 2),
                "rmse_c": round(rmse, 4),
                "bias_c": round(bias, 4),
            }
        )

    overall_rmse = (sum(e * e for e in total_loocv_errors) / len(total_loocv_errors)) ** 0.5
    overall_bias = sum(total_loocv_errors) / len(total_loocv_errors)

    record_audit_entry(
        db,
        action="SPATIAL_EXPORT",
        target=f"validation:{run_id or batch_id}",
        details={"samples_evaluated": len(sample_ts), "overall_rmse_c": round(overall_rmse, 4)},
        user=current_user,
        source_context=src_lower,
        success=True,
    )

    return {
        "run_id": run_id,
        "batch_id": batch_id,
        "source": src_lower.upper(),
        "method": cfg.spatial.method,
        "evaluation_type": "leave_one_sensor_out_cross_validation",
        "samples_evaluated": len(sample_ts),
        "overall_rmse_c": round(overall_rmse, 4),
        "overall_bias_c": round(overall_bias, 4),
        "sensor_errors": sensor_reports,
    }


get_spatial_validation._required_role = "viewer"  # type: ignore[attr-defined]
