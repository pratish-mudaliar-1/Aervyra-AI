"""
aervyra/api/routes_model.py
---------------------------
Grey-box thermal model fitting and version management (Engineer role required).
"""

from __future__ import annotations

import math
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request, status
from scipy.optimize import minimize

from aervyra.api.audit import record_audit_entry
from aervyra.api.auth import Role
from aervyra.api.dependencies import get_current_user, get_db, require_role, verify_csrf
from aervyra.api.schemas import ModelRefitRequest, ModelRefitResponse

router = APIRouter(prefix="/model", tags=["Model"])


def _fit_1r1c(
    temps: np.ndarray,
    duties: np.ndarray,
    t_amb: float = 32.0,
    dt: float = 10.0,
    p_max: float = 36.0,
) -> tuple[float, float, float, float, float, float, bool]:
    """
    Offline SLSQP optimizer fitting 1R1C parameters (R, C, Q_int).
    Returns (r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c, accepted_ashrae).
    """
    n = len(temps)
    if n < 5:
        raise ValueError("Insufficient data points for model fitting (minimum 5 required).")

    # Objective function: mean squared error over 1-step ahead prediction
    def loss(params: tuple[float, float, float]) -> float:
        r, c, q_int = params
        tau = r * c
        alpha = math.exp(-dt / tau) if tau > 0 else 0.0

        pred = np.zeros(n - 1)
        for i in range(n - 1):
            t_curr = temps[i]
            u_curr = duties[i]
            q_cool = u_curr * p_max
            # Analytic solution over dt:
            # T(t+dt) = T_amb - R*Q_cool + R*Q_int + (T(t) - (T_amb - R*Q_cool + R*Q_int)) * exp(-dt/RC)
            t_inf = t_amb - r * q_cool + r * q_int
            pred[i] = t_inf + (t_curr - t_inf) * alpha

        residuals = pred - temps[1:]
        return float(np.mean(residuals ** 2))

    # Initial guess & bounds: R in [1, 20], C in [100, 50000], Q_int in [0, 50]
    x0 = [5.0, 500.0, 5.0]
    bounds = [(0.5, 50.0), (50.0, 100000.0), (0.0, 100.0)]

    res = minimize(loss, x0=x0, bounds=bounds, method="SLSQP")
    r_hat, c_hat, q_int_hat = [float(x) for x in res.x]

    # Evaluate predictions on full set
    tau = r_hat * c_hat
    alpha = math.exp(-dt / tau) if tau > 0 else 0.0
    pred = np.zeros(n - 1)
    for i in range(n - 1):
        t_curr = temps[i]
        u_curr = duties[i]
        q_cool = u_curr * p_max
        t_inf = t_amb - r_hat * q_cool + r_hat * q_int_hat
        pred[i] = t_inf + (t_curr - t_inf) * alpha

    meas = temps[1:]
    residuals = pred - meas
    rmse = float(np.sqrt(np.mean(residuals ** 2)))
    mean_meas = float(np.mean(meas))
    bias = float(np.mean(residuals))

    cv_rmse_pct = float((rmse / abs(mean_meas)) * 100.0) if abs(mean_meas) > 1e-6 else 0.0
    nmbe_pct = float((bias / abs(mean_meas)) * 100.0) if abs(mean_meas) > 1e-6 else 0.0

    accepted = cv_rmse_pct <= 30.0 and abs(nmbe_pct) <= 10.0
    return r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse, accepted


# ---------------------------------------------------------------------------
# POST /model/refit
# ---------------------------------------------------------------------------


@router.post(
    "/refit",
    response_model=ModelRefitResponse,
    dependencies=[Depends(require_role(Role.ENGINEER)), Depends(verify_csrf)],
    summary="Refit 1R1C thermal model parameters on a logged run or import batch",
)
def refit_model(
    req: ModelRefitRequest,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> ModelRefitResponse:
    username = current_user.get("username", "unknown")
    ip = request.client.host if request.client else None
    target_id = req.target_dataset_id

    # Retrieve data from steps or import_rows
    temps: list[float] = []
    duties: list[float] = []

    # 1. Check steps table
    cur = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steps'")
    if cur.fetchone():
        rows = db.execute(
            """
            SELECT temp_c, u_opt
            FROM steps
            WHERE run_id = ? AND temp_c IS NOT NULL
            ORDER BY step_id ASC
            """,
            (target_id,),
        ).fetchall()
        for r in rows:
            temps.append(r["temp_c"])
            duties.append(r["u_opt"])

    # 2. Check import_rows if steps was empty
    if len(temps) < 5:
        cur2 = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_rows'")
        if cur2.fetchone():
            rows2 = db.execute(
                """
                SELECT temp_c, power_w
                FROM import_rows
                WHERE batch_id = ? AND temp_c IS NOT NULL
                ORDER BY row_index ASC
                """,
                (target_id,),
            ).fetchall()
            for r in rows2:
                temps.append(r["temp_c"])
                # Estimate duty from power (approx power_w / 36.0 clamped to [0, 1])
                pw = r["power_w"] or 0.0
                duties.append(min(1.0, max(0.0, pw / 36.0)))

    if len(temps) < 5:
        record_audit_entry(
            db,
            action="model_refit_insufficient_data",
            target=target_id,
            details={"dataset_id": target_id, "samples": len(temps)},
            user=current_user,
            ip=ip,
            success=False,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Dataset '{target_id}' contains fewer than 5 valid samples ({len(temps)} found).",
        )

    try:
        r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse, accepted = _fit_1r1c(
            np.array(temps, dtype=float),
            np.array(duties, dtype=float),
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Model fitting failed: {exc}")

    version_id = f"mv-{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now(timezone.utc).isoformat()

    db.execute(
        """
        INSERT INTO model_versions (
            version_id, created_at, created_by, dataset_id,
            r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c, is_active
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        """,
        (
            version_id,
            now_iso,
            username,
            target_id,
            round(r_hat, 4),
            round(c_hat, 2),
            round(q_int_hat, 2),
            round(cv_rmse_pct, 2),
            round(nmbe_pct, 2),
            round(rmse, 4),
        ),
    )
    db.commit()

    record_audit_entry(
        db,
        action="model_refit_success",
        target=version_id,
        details={
            "version_id": version_id,
            "dataset_id": target_id,
            "r_hat": round(r_hat, 4),
            "c_hat": round(c_hat, 2),
            "cv_rmse_pct": round(cv_rmse_pct, 2),
            "accepted_ashrae": accepted,
        },
        user=current_user,
        ip=ip,
        success=True,
    )


    return ModelRefitResponse(
        version_id=version_id,
        created_at=now_iso,
        dataset_id=target_id,
        r_hat=round(r_hat, 4),
        c_hat=round(c_hat, 2),
        q_int_hat=round(q_int_hat, 2),
        cv_rmse_pct=round(cv_rmse_pct, 2),
        nmbe_pct=round(nmbe_pct, 2),
        rmse_c=round(rmse, 4),
        accepted_ashrae=accepted,
        is_active=True,
    )


refit_model._required_role = "engineer"  # type: ignore[attr-defined]
