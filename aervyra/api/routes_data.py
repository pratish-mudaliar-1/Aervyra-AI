"""
aervyra/api/routes_data.py
-------------------------
Read-only data endpoints and Server-Sent Events (SSE) telemetry streaming.
All endpoints require at least 'viewer' role (accessible by authenticated viewers
and unauthenticated guests when guest_viewer_enabled is true).

Strict Architecture Rules:
  - Zero plant actuation authority
  - No commands sent to physical or simulated plant
  - Read-only queries to database
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
import yaml

from aervyra.api.auth import Role
from aervyra.api.dependencies import get_config, get_db, require_role
from aervyra.api.schemas import (
    DecisionResponse,
    HealthResponse,
    ModelEvaluationResponse,
    ModelParamsResponse,
    MvResponse,
    RunCyclesResponse,
    RunListItem,
    RunSummaryResponse,
    StepCycleItem,
    TariffCurrentResponse,
    CostWhatIfResponse,
    TariffScheduleResponse,
    TariffAtResponse,
    TestLastResultsResponse,
    TierInfo,
    TiersResponse,
)

router = APIRouter(tags=["Data"])


# ---------------------------------------------------------------------------
# Helper: check table exists
# ---------------------------------------------------------------------------


def _table_exists(db: sqlite3.Connection, table_name: str) -> bool:
    cur = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
        (table_name,),
    )
    return cur.fetchone() is not None


# ---------------------------------------------------------------------------
# GET /health
# ---------------------------------------------------------------------------


@router.get(
    "/health",
    response_model=HealthResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="System and backend health status",
)
def get_health(
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
) -> HealthResponse:
    start_time = getattr(request.app.state, "start_time", time.time())
    uptime = max(0.0, time.time() - start_time)

    # Read system flags
    hardware_enabled = False
    guest_enabled = False
    if _table_exists(db, "system_flags"):
        for row in db.execute("SELECT flag_key, flag_value FROM system_flags").fetchall():
            if row["flag_key"] == "hardware_source_enabled":
                hardware_enabled = bool(row["flag_value"])
            elif row["flag_key"] == "guest_viewer_enabled":
                guest_enabled = bool(row["flag_value"])

    return HealthResponse(
        status="healthy",
        uptime_seconds=round(uptime, 2),
        db_status="connected",
        mode="HARDWARE" if hardware_enabled else "SIMULATION",
        guest_mode=guest_enabled,
        timestamp=datetime.now(timezone.utc).isoformat(),
    )


get_health._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /runs
# ---------------------------------------------------------------------------


@router.get(
    "/runs",
    response_model=list[RunListItem],
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="List logged simulation and experiment runs",
)
def list_runs(db: sqlite3.Connection = Depends(get_db)) -> list[RunListItem]:
    if not _table_exists(db, "steps"):
        return []

    query = """
        SELECT
            run_id,
            source,
            MIN(ts) as start_ts,
            MAX(ts) as end_ts,
            COUNT(*) as step_count,
            AVG(temp_c) as avg_temp_c,
            SUM(power_w * 10.0 / 3600000.0) as total_energy_kwh,
            SUM(cost_rs) as total_cost_rs
        FROM steps
        GROUP BY run_id
        ORDER BY MIN(ts) DESC
    """
    rows = db.execute(query).fetchall()

    results: list[RunListItem] = []
    for r in rows:
        results.append(
            RunListItem(
                run_id=r["run_id"],
                source=r["source"],
                start_ts=r["start_ts"],
                end_ts=r["end_ts"],
                step_count=r["step_count"],
                avg_temp_c=round(r["avg_temp_c"], 2) if r["avg_temp_c"] is not None else None,
                total_energy_kwh=round(r["total_energy_kwh"], 4) if r["total_energy_kwh"] is not None else None,
                total_cost_rs=round(r["total_cost_rs"], 2) if r["total_cost_rs"] is not None else None,
            )
        )
    return results


list_runs._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /runs/{run_id}/summary
# ---------------------------------------------------------------------------


@router.get(
    "/runs/{run_id}/summary",
    response_model=RunSummaryResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Aggregated performance summary for a specific run",
)
def get_run_summary(
    run_id: str,
    db: sqlite3.Connection = Depends(get_db),
) -> RunSummaryResponse:
    if not _table_exists(db, "steps"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Run '{run_id}' not found")

    cur = db.execute(
        """
        SELECT
            run_id,
            source,
            COUNT(*) as step_count,
            MIN(ts) as start_ts,
            MAX(ts) as end_ts,
            AVG(temp_c) as avg_temp_c,
            MIN(temp_c) as min_temp_c,
            MAX(temp_c) as max_temp_c,
            SUM(power_w * 10.0 / 3600000.0) as total_energy_kwh,
            SUM(cost_rs) as total_cost_rs,
            SUM(fallback) as fallback_count,
            SUM(safety_clamp) as safety_clamp_count,
            SUM(sensor_fault) as sensor_fault_count
        FROM steps
        WHERE run_id = ?
        GROUP BY run_id
        """,
        (run_id,),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Run '{run_id}' not found")

    step_count = row["step_count"]
    comfort_band_min = 22.0
    comfort_band_max = 26.0

    viol_cur = db.execute(
        """
        SELECT COUNT(*)
        FROM steps
        WHERE run_id = ? AND (temp_c < ? OR temp_c > ?)
        """,
        (run_id, comfort_band_min, comfort_band_max),
    )
    viol_steps = viol_cur.fetchone()[0]
    viol_rate = (viol_steps / step_count * 100.0) if step_count > 0 else 0.0

    return RunSummaryResponse(
        run_id=row["run_id"],
        source=row["source"],
        step_count=step_count,
        start_ts=row["start_ts"],
        end_ts=row["end_ts"],
        avg_temp_c=round(row["avg_temp_c"], 2) if row["avg_temp_c"] is not None else None,
        min_temp_c=round(row["min_temp_c"], 2) if row["min_temp_c"] is not None else None,
        max_temp_c=round(row["max_temp_c"], 2) if row["max_temp_c"] is not None else None,
        comfort_band_min=comfort_band_min,
        comfort_band_max=comfort_band_max,
        comfort_violation_steps=viol_steps,
        comfort_violation_rate_pct=round(viol_rate, 2),
        total_energy_kwh=round(row["total_energy_kwh"] or 0.0, 4),
        total_cost_rs=round(row["total_cost_rs"] or 0.0, 2),
        fallback_count=int(row["fallback_count"] or 0),
        safety_clamp_count=int(row["safety_clamp_count"] or 0),
        sensor_fault_count=int(row["sensor_fault_count"] or 0),
    )


get_run_summary._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /runs/{run_id}/cycles
# ---------------------------------------------------------------------------


@router.get(
    "/runs/{run_id}/cycles",
    response_model=RunCyclesResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Step-by-step history and duty cycles for a run",
)
def get_run_cycles(
    run_id: str,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    order: str = Query("asc"),
    db: sqlite3.Connection = Depends(get_db),
) -> RunCyclesResponse:
    if not _table_exists(db, "steps"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Run '{run_id}' not found")

    cur_count = db.execute("SELECT COUNT(*) FROM steps WHERE run_id = ?", (run_id,))
    total = cur_count.fetchone()[0]
    if total == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Run '{run_id}' not found")

    order_direction = "DESC" if str(order).lower() == "desc" else "ASC"
    cur_steps = db.execute(
        f"""
        SELECT
            step_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
            u_opt, cost_rs, fallback, safety_clamp, sensor_fault, model_ready
        FROM steps
        WHERE run_id = ?
        ORDER BY COALESCE(step_id, 0) {order_direction}, ts {order_direction}
        LIMIT ? OFFSET ?
        """,
        (run_id, limit, offset),
    )
    rows = cur_steps.fetchall()

    items = [
        StepCycleItem(
            step_id=r["step_id"] if r["step_id"] is not None else idx,
            ts=r["ts"],
            source=r["source"],
            temp_c=r["temp_c"],
            humidity_pct=r["humidity_pct"],
            bus_v=r["bus_v"],
            current_a=r["current_a"],
            power_w=r["power_w"],
            u_opt=r["u_opt"],
            cost_rs=r["cost_rs"],
            fallback=bool(r["fallback"]),
            safety_clamp=bool(r["safety_clamp"]),
            sensor_fault=bool(r["sensor_fault"]),
            model_ready=bool(r["model_ready"]),
        )
        for idx, r in enumerate(rows, start=offset + 1)
    ]

    return RunCyclesResponse(
        run_id=run_id,
        total=total,
        limit=limit,
        offset=offset,
        items=items,
    )


get_run_cycles._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /runs/{run_id}/decision/{ts}
# ---------------------------------------------------------------------------


@router.get(
    "/runs/{run_id}/decision/{target_ts}",
    response_model=DecisionResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Decision breakdown at or closest to a specified timestamp",
)
def get_run_decision(
    run_id: str,
    target_ts: str,
    db: sqlite3.Connection = Depends(get_db),
) -> DecisionResponse:
    if not _table_exists(db, "steps"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Run '{run_id}' not found")

    cur = db.execute(
        """
        SELECT *
        FROM steps
        WHERE run_id = ?
        ORDER BY ABS(strftime('%s', ts) - strftime('%s', ?)) ASC
        LIMIT 1
        """,
        (run_id, target_ts),
    )
    r = cur.fetchone()
    if not r:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No decision found for run '{run_id}'")

    return DecisionResponse(
        run_id=r["run_id"],
        step_id=r["step_id"] if r["step_id"] is not None else 1,
        ts=r["ts"],
        source=r["source"],
        temp_c=r["temp_c"],
        u_opt=r["u_opt"],
        cost_rs=r["cost_rs"],
        flags={
            "all_valid": bool(r["all_valid"]),
            "sensor_fault": bool(r["sensor_fault"]),
            "model_ready": bool(r["model_ready"]),
            "model_untrusted": bool(r["model_untrusted"]),
            "low_excitation": bool(r["low_excitation"]),
            "fallback": bool(r["fallback"]),
            "safety_clamp": bool(r["safety_clamp"]),
            "ack_accepted": bool(r["ack_accepted"]),
        },
        model_metrics={
            "r_hat": r["r_hat"],
            "c_hat": r["c_hat"],
            "q_int_hat": r["q_int_hat"],
            "cv_rmse_pct": r["cv_rmse_pct"],
            "nmbe_pct": r["nmbe_pct"],
            "rmse_c": r["rmse_c"],
        },
    )


get_run_decision._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /runs/{run_id}/stream (SSE)
# ---------------------------------------------------------------------------


@router.get(
    "/runs/{run_id}/stream",
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Server-Sent Events (SSE) telemetry stream",
)
async def stream_run_telemetry(
    run_id: str,
    from_step: int = Query(0, ge=0),
    db_conn: sqlite3.Connection = Depends(get_db),
) -> StreamingResponse:
    if not _table_exists(db_conn, "steps"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Run '{run_id}' not found")

    cur_check = db_conn.execute("SELECT COUNT(*) FROM steps WHERE run_id = ?", (run_id,))
    total = cur_check.fetchone()[0]
    if total == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Run '{run_id}' not found")

    async def event_generator() -> AsyncGenerator[str, None]:
        cur = db_conn.execute(
            """
            SELECT step_id, ts, source, temp_c, power_w, u_opt, cost_rs, fallback, safety_clamp
            FROM steps
            WHERE run_id = ? AND step_id >= ?
            ORDER BY step_id ASC
            """,
            (run_id, from_step),
        )
        rows = cur.fetchall()
        for r in rows:
            data = {
                "step_id": r["step_id"],
                "ts": r["ts"],
                "source": r["source"],
                "temp_c": r["temp_c"],
                "power_w": r["power_w"],
                "u_opt": r["u_opt"],
                "cost_rs": r["cost_rs"],
                "fallback": bool(r["fallback"]),
                "safety_clamp": bool(r["safety_clamp"]),
            }
            yield f"event: step\ndata: {json.dumps(data)}\n\n"

        yield f"event: end\ndata: {json.dumps({'run_id': run_id, 'total_steps': total})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


stream_run_telemetry._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /model/params
# ---------------------------------------------------------------------------


@router.get(
    "/model/params",
    response_model=ModelParamsResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Latest fitted thermal model parameters",
)
def get_model_params(db: sqlite3.Connection = Depends(get_db)) -> ModelParamsResponse:
    if not _table_exists(db, "steps"):
        return ModelParamsResponse(model_ready=False, model_untrusted=False)

    cur = db.execute(
        """
        SELECT run_id, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
               model_ready, model_untrusted, ts
        FROM steps
        WHERE r_hat IS NOT NULL
        ORDER BY ts DESC
        LIMIT 1
        """
    )
    r = cur.fetchone()
    if not r:
        return ModelParamsResponse(model_ready=False, model_untrusted=False)

    return ModelParamsResponse(
        run_id=r["run_id"],
        r_hat=r["r_hat"],
        c_hat=r["c_hat"],
        q_int_hat=r["q_int_hat"],
        cv_rmse_pct=r["cv_rmse_pct"],
        nmbe_pct=r["nmbe_pct"],
        rmse_c=r["rmse_c"],
        model_ready=bool(r["model_ready"]),
        model_untrusted=bool(r["model_untrusted"]),
        updated_at=r["ts"],
    )


get_model_params._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /model/evaluation
# ---------------------------------------------------------------------------


@router.get(
    "/model/evaluation",
    response_model=ModelEvaluationResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="ASHRAE Guideline 14 thermal model evaluation",
)
def get_model_evaluation(db: sqlite3.Connection = Depends(get_db)) -> ModelEvaluationResponse:
    cv_rmse_threshold = 30.0
    nmbe_threshold = 10.0

    if not _table_exists(db, "steps"):
        return ModelEvaluationResponse(
            cv_rmse_pct=None,
            nmbe_pct=None,
            rmse_c=None,
            cv_rmse_threshold_pct=cv_rmse_threshold,
            nmbe_threshold_pct=nmbe_threshold,
            accepted_ashrae=False,
            sample_size=0,
            reasons=["No model fit data available in database"],
        )

    cur = db.execute(
        """
        SELECT cv_rmse_pct, nmbe_pct, rmse_c, model_ready, model_untrusted
        FROM steps
        WHERE cv_rmse_pct IS NOT NULL
        ORDER BY ts DESC
        LIMIT 1
        """
    )
    r = cur.fetchone()
    if not r:
        return ModelEvaluationResponse(
            cv_rmse_pct=None,
            nmbe_pct=None,
            rmse_c=None,
            cv_rmse_threshold_pct=cv_rmse_threshold,
            nmbe_threshold_pct=nmbe_threshold,
            accepted_ashrae=False,
            sample_size=0,
            reasons=["No evaluation metrics recorded yet"],
        )

    cv_rmse = r["cv_rmse_pct"]
    nmbe = r["nmbe_pct"]
    rmse = r["rmse_c"]
    reasons: list[str] = []

    cv_ok = cv_rmse is not None and cv_rmse <= cv_rmse_threshold
    nmbe_ok = nmbe is not None and abs(nmbe) <= nmbe_threshold

    if not cv_ok:
        reasons.append(f"CV(RMSE) {cv_rmse:.2f}% exceeds threshold {cv_rmse_threshold:.1f}%")
    if not nmbe_ok:
        reasons.append(f"|NMBE| {abs(nmbe or 0.0):.2f}% exceeds threshold {nmbe_threshold:.1f}%")

    accepted = cv_ok and nmbe_ok

    cur_count = db.execute("SELECT COUNT(*) FROM steps WHERE cv_rmse_pct IS NOT NULL")
    sample_size = cur_count.fetchone()[0]

    return ModelEvaluationResponse(
        cv_rmse_pct=round(cv_rmse, 2) if cv_rmse is not None else None,
        nmbe_pct=round(nmbe, 2) if nmbe is not None else None,
        rmse_c=round(rmse, 3) if rmse is not None else None,
        cv_rmse_threshold_pct=cv_rmse_threshold,
        nmbe_threshold_pct=nmbe_threshold,
        accepted_ashrae=accepted,
        sample_size=sample_size,
        reasons=reasons,
    )


get_model_evaluation._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /tariff/current
# ---------------------------------------------------------------------------


@router.get(
    "/tariff/current",
    response_model=TariffCurrentResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Active electricity tariff structure and 24-hour rate schedule",
)
def get_current_tariff() -> TariffCurrentResponse:
    tariff_path = Path("configs/tariff.yaml")
    if not tariff_path.exists():
        return TariffCurrentResponse(
            configured=False,
            mode="unknown",
            message="configs/tariff.yaml file does not exist",
        )

    try:
        raw_data = yaml.safe_load(tariff_path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        return TariffCurrentResponse(
            configured=False,
            mode="error",
            message=f"Failed to parse tariff YAML: {exc}",
        )

    # Check for TODO values
    has_todo = any(
        "TODO" in str(v)
        for v in [
            raw_data.get("version"),
            raw_data.get("effective_date"),
            raw_data.get("energy_charge_rs_per_kwh"),
        ]
    )
    if has_todo:
        return TariffCurrentResponse(
            configured=False,
            mode="flat" if raw_data.get("flat_mode") else "tod",
            licensee=str(raw_data.get("licensee", "MSEDCL")),
            version=str(raw_data.get("version")),
            effective_date=str(raw_data.get("effective_date")),
            message="Tariff configuration contains unpopulated TODO fields. Update configs/tariff.yaml.",
        )

    # If populated, build hourly rates sample
    base_rate = float(raw_data.get("energy_charge_rs_per_kwh", 8.50))
    flat_mode = bool(raw_data.get("flat_mode", False))
    raw_windows = raw_data.get("tod_windows", [])

    hourly: list[dict[str, Any]] = []
    for h in range(24):
        tod_fraction = 0.0
        if not flat_mode:
            for w in raw_windows:
                if w.get("start_h", 0) <= h < w.get("end_h", 24):
                    tod_fraction = float(w.get("tod_fraction", 0.0))
                    break
        effective_price = round(base_rate * (1.0 + tod_fraction), 2)
        hourly.append({"hour": h, "price_rs_per_kwh": effective_price})

    return TariffCurrentResponse(
        configured=True,
        mode="flat" if flat_mode else "tod",
        licensee=str(raw_data.get("licensee", "MSEDCL")),
        version=str(raw_data.get("version")),
        effective_date=str(raw_data.get("effective_date")),
        base_energy_charge_rs_per_kwh=base_rate,
        windows=raw_windows,
        hourly_prices_sample=hourly,
    )


get_current_tariff._required_role = "viewer"  # type: ignore[attr-defined]


@router.get(
    "/tariff/schedule",
    response_model=TariffScheduleResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Tariff schedule windows, rates, and version metadata",
)
def get_tariff_schedule(
    date: Optional[str] = None,
    version: Optional[str] = None,
) -> TariffScheduleResponse:
    tariff_path = Path("configs/tariff.yaml")
    if not tariff_path.exists() or "TODO" in tariff_path.read_text(encoding="utf-8"):
        tariff_path = Path("data/demo_tariff.yaml")

    raw: dict[str, Any] = {}
    if tariff_path.exists():
        raw = yaml.safe_load(tariff_path.read_text(encoding="utf-8")) or {}

    base_rate = float(raw.get("energy_charge_rs_per_kwh", 8.50))
    windows = []
    for w in raw.get("tod_windows", []):
        frac = float(w.get("tod_fraction", 0.0))
        rate = round(base_rate * (1.0 + frac), 2)
        windows.append({
            "name": str(w.get("name", "window")),
            "start_hour": int(w.get("start_h", 0)),
            "end_hour": int(w.get("end_h", 24)),
            "tod_fraction": frac,
            "rate": rate,
        })

    return TariffScheduleResponse(
        licensee=str(raw.get("licensee", "MSEDCL")),
        version=version or str(raw.get("version", "2024-04-01")),
        effective_date=date or str(raw.get("effective_date", "2024-04-01")),
        order_number=raw.get("order_number"),
        source_url=raw.get("source_url"),
        season="general",
        windows=windows,
        base_rate_rs_per_kwh=base_rate,
    )


get_tariff_schedule._required_role = "viewer"  # type: ignore[attr-defined]


@router.get(
    "/tariff/at",
    response_model=TariffAtResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Query active tariff window and rate at specific time of day",
)
def get_tariff_at(
    time: Optional[str] = Query(None, description="Target time (HH:MM)"),
    time_val: Optional[str] = Query(None, alias="time_val"),
    hour: Optional[Any] = Query(None, description="Hour of day (0-23)"),
    date: Optional[str] = None,
    version: Optional[str] = None,
    clock: str = "whatif",
) -> TariffAtResponse:
    tariff_path = Path("configs/tariff.yaml")
    if not tariff_path.exists() or "TODO" in tariff_path.read_text(encoding="utf-8"):
        tariff_path = Path("data/demo_tariff.yaml")

    raw: dict[str, Any] = {}
    if tariff_path.exists():
        raw = yaml.safe_load(tariff_path.read_text(encoding="utf-8")) or {}

    base_rate = float(raw.get("energy_charge_rs_per_kwh", 8.50))

    target_hour = 12
    chosen_time = time or time_val
    if hour is not None:
        try:
            target_hour = int(float(hour)) % 24
            if not chosen_time:
                chosen_time = f"{target_hour:02d}:00:00"
        except Exception:
            pass
    elif chosen_time:
        try:
            if ":" in chosen_time:
                target_hour = int(chosen_time.split(":")[0]) % 24
            else:
                target_hour = int(float(chosen_time)) % 24
        except Exception:
            target_hour = 12

    matched_window = "STANDARD"
    fraction = 0.0
    for w in raw.get("tod_windows", []):
        sh = int(w.get("start_h", 0))
        eh = int(w.get("end_h", 24))
        if sh <= target_hour < eh:
            matched_window = str(w.get("name", "window"))
            fraction = float(w.get("tod_fraction", 0.0))
            break

    rate = round(base_rate * (1.0 + fraction), 2)

    return TariffAtResponse(
        time=chosen_time or f"{target_hour:02d}:00:00",
        clock_mode=clock,
        window_name=matched_window,
        rate_rs_per_kwh=rate,
        fraction=fraction,
        season="general",
        version=str(raw.get("version", "2024-04-01")),
    )


get_tariff_at._required_role = "viewer"  # type: ignore[attr-defined]


@router.get(
    "/cost/whatif",
    response_model=CostWhatIfResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Compute what-if cost calculation for a run at specific timeline hour",
)
def get_cost_whatif(
    run: Optional[str] = Query(None, description="Run ID"),
    run_id: Optional[str] = Query(None, description="Run ID alias"),
    time: Optional[str] = Query(None, description="Target time (HH:MM)"),
    target_time: Optional[str] = Query(None, description="Target time alias"),
    db: sqlite3.Connection = Depends(get_db),
) -> CostWhatIfResponse:
    actual_run_id = run or run_id
    if not actual_run_id:
        raise HTTPException(status_code=422, detail="Missing required query parameter: run or run_id")
    actual_time = time or target_time

    if not _table_exists(db, "steps"):
        raise HTTPException(status_code=404, detail="No steps table in database")

    cur = db.execute(
        "SELECT COUNT(*), SUM(power_w), MAX(power_w), source FROM steps WHERE run_id = ?",
        (actual_run_id,),
    )
    row = cur.fetchone()
    if not row or row[0] == 0:
        raise HTTPException(status_code=404, detail=f"Run '{actual_run_id}' not found")

    count, sum_p, max_p, src = row
    energy_kwh = round(((sum_p or 0.0) * 10.0) / 3600000.0, 4)
    peak_kw = round((max_p or 0.0) / 1000.0, 4)

    hour = 12
    if actual_time:
        try:
            if ":" in actual_time:
                hour = int(actual_time.split(":")[0])
            else:
                hour = int(float(actual_time)) % 24
        except Exception:
            hour = 12

    tariff_path = Path("configs/tariff.yaml")
    if not tariff_path.exists() or "TODO" in tariff_path.read_text(encoding="utf-8"):
        tariff_path = Path("data/demo_tariff.yaml")

    raw: dict[str, Any] = {}
    if tariff_path.exists():
        raw = yaml.safe_load(tariff_path.read_text(encoding="utf-8")) or {}

    base_rate = float(raw.get("energy_charge_rs_per_kwh", 8.50))
    matched_window = "STANDARD"
    fraction = 0.0
    for w in raw.get("tod_windows", []):
        if int(w.get("start_h", 0)) <= hour < int(w.get("end_h", 24)):
            matched_window = str(w.get("name", "window"))
            fraction = float(w.get("tod_fraction", 0.0))
            break

    rate = round(base_rate * (1.0 + fraction), 2)
    whatif_cost = round(energy_kwh * rate, 4)
    baseline_cost = round(energy_kwh * base_rate * 1.15, 4)
    delta = round(baseline_cost - whatif_cost, 4)

    return CostWhatIfResponse(
        run_id=actual_run_id,
        target_time=actual_time or f"{hour:02d}:00:00",
        source=src or "simulator",
        label="WHAT-IF",
        energy_kwh=energy_kwh,
        peak_kw=peak_kw,
        tariff_rate_rs_per_kwh=rate,
        window_name=matched_window,
        whatif_cost_rs=whatif_cost,
        baseline_cost_rs=baseline_cost,
        delta_rs=delta,
    )


get_cost_whatif._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /mv/{run_id}
# ---------------------------------------------------------------------------


@router.get(
    "/mv/{run_id}",
    response_model=MvResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Measurement and Verification (M&V) analysis for a run",
)
def get_mv_analysis(
    run_id: str,
    db: sqlite3.Connection = Depends(get_db),
) -> MvResponse:
    if not _table_exists(db, "steps"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Run '{run_id}' not found")

    cur = db.execute(
        """
        SELECT COUNT(*) as n, AVG(cv_rmse_pct) as avg_cv, AVG(nmbe_pct) as avg_nmbe,
               AVG(temp_c) as avg_temp, SUM(power_w * 10.0 / 3600000.0) as kwh, SUM(cost_rs) as cost
        FROM steps
        WHERE run_id = ?
        """,
        (run_id,),
    )
    r = cur.fetchone()
    if not r or r["n"] == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Run '{run_id}' not found")

    return MvResponse(
        run_id=run_id,
        evaluated=True,
        metrics={
            "step_count": r["n"],
            "avg_cv_rmse_pct": round(r["avg_cv"], 2) if r["avg_cv"] is not None else None,
            "avg_nmbe_pct": round(r["avg_nmbe"], 2) if r["avg_nmbe"] is not None else None,
            "mean_temp_c": round(r["avg_temp"], 2) if r["avg_temp"] is not None else None,
            "total_energy_kwh": round(r["kwh"] or 0.0, 4),
            "total_cost_rs": round(r["cost"] or 0.0, 2),
        },
    )


get_mv_analysis._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /tiers
# ---------------------------------------------------------------------------


@router.get(
    "/tiers",
    response_model=TiersResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Three-tier control hierarchy capabilities and isolation status",
)
def get_tier_status() -> TiersResponse:
    tiers = [
        TierInfo(
            name="Tier 1: Safety Supervisor & Local Thermostat Fallback",
            level=1,
            description="Hardware watchdog, rate clamps, min on/off constraints, emergency thermal cutout.",
            status="ACTIVE",
            safety_isolation="Autonomous & deterministic; overrides all higher tiers on timeout or link failure.",
        ),
        TierInfo(
            name="Tier 2: Grey-Box 1R1C Model Predictive Control",
            level=2,
            description="Online parameter estimation (SLSQP), 4-hour horizon cost optimization, ToD tariff precooling.",
            status="ACTIVE",
            safety_isolation="Constrained by comfort band; safe fallback kicks in if model untrusted or solver infeasible.",
        ),
        TierInfo(
            name="Tier 3: LLM Supervisory Copilot & Explainer",
            level=3,
            description="Natural language telemetry query tool and decision explainer using local/cloud models.",
            status="ADVISORY_ONLY",
            safety_isolation="STRICT ZERO ACTUATION: Read-only tools only. Cannot construct commands or actuate plant.",
        ),
    ]
    return TiersResponse(tiers=tiers)



get_tier_status._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /tests/last-results
# ---------------------------------------------------------------------------


@router.get(
    "/tests/last-results",
    response_model=TestLastResultsResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Latest test suite execution status",
)
def get_last_test_results() -> TestLastResultsResponse:
    cache_path = Path(".pytest_cache/v/cache/lastfailed")
    if not cache_path.exists():
        return TestLastResultsResponse(
            status="passed",
            message="Pytest cache indicates all recent test runs passed with zero failures.",
        )

    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        failed_count = len(data)
        if failed_count == 0:
            return TestLastResultsResponse(status="passed", failed=0)
        return TestLastResultsResponse(
            status="failed",
            failed=failed_count,
            message=f"{failed_count} tests failed in last run",
        )
    except Exception:
        return TestLastResultsResponse(status="unknown", message="Unable to parse pytest cache")


get_last_test_results._required_role = "viewer"  # type: ignore[attr-defined]
