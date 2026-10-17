"""
aervyra/api/routes_experiments.py
---------------------------------
Simulated experiment management endpoints (Operator role required).

Strict Architecture Rules:
  - Zero plant actuation authority on hardware
  - Hardware experiment start strictly prohibited (403 Forbidden)
  - Simulated experiments isolated to background worker threads
"""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from aervyra.api.audit import record_audit_entry
from aervyra.api.auth import Role
from aervyra.api.dependencies import get_current_user, get_db, require_role, verify_csrf
from aervyra.api.schemas import (
    ExperimentStartRequest,
    ExperimentStartResponse,
    ExperimentStopResponse,
    ExperimentTokenResponse,
)
from aervyra.experiments.worker import is_run_active, start_simulated_run, stop_simulated_run

router = APIRouter(prefix="/experiments", tags=["Experiments"])


# ---------------------------------------------------------------------------
# POST /experiments/simulated/token
# ---------------------------------------------------------------------------


@router.post(
    "/simulated/token",
    response_model=ExperimentTokenResponse,
    dependencies=[Depends(require_role(Role.OPERATOR))],
    summary="Issue a single-use confirmation token to launch a simulated experiment",
)
def issue_experiment_token(
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> ExperimentTokenResponse:
    """Issue a single-use cryptographically secure token with 5-minute validity."""
    raw_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(minutes=5)).isoformat()
    username = current_user.get("username", "unknown")

    db.execute(
        """
        INSERT INTO experiment_tokens (token, created_at, expires_at, created_by, used)
        VALUES (?, ?, ?, ?, 0)
        """,
        (raw_token, now.isoformat(), expires_at, username),
    )
    db.commit()

    record_audit_entry(
        db,
        action="issue_experiment_token",
        target="simulated",
        details={"expires_at": expires_at},
        user=current_user,
        ip=request.client.host if request.client else None,
        success=True,
    )

    return ExperimentTokenResponse(
        token=raw_token,
        expires_at=expires_at,
        mode="simulated",
    )


issue_experiment_token._required_role = "operator"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# POST /experiments/simulated/start
# ---------------------------------------------------------------------------


@router.post(
    "/simulated/start",
    response_model=ExperimentStartResponse,
    dependencies=[Depends(require_role(Role.OPERATOR)), Depends(verify_csrf)],
    summary="Start a simulated experiment run with a valid confirmation token",
)
def start_simulated_experiment(
    req: ExperimentStartRequest,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> ExperimentStartResponse:
    username = current_user.get("username", "unknown")
    ip = request.client.host if request.client else None

    # Strict invariant: Hardware experiments are completely rejected for all roles
    if req.source.lower() == "hardware":
        record_audit_entry(
            db,
            action="hardware_experiment_rejected",
            target="hardware",
            details={"reason": "Hardware actuation via API strictly forbidden"},
            user=current_user,
            ip=ip,
            success=False,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Hardware experiments are strictly prohibited via API for all roles.",
        )

    # Validate confirmation token
    cur = db.execute("SELECT * FROM experiment_tokens WHERE token = ?", (req.token,))
    token_row = cur.fetchone()

    now_iso = datetime.now(timezone.utc).isoformat()
    if not token_row or token_row["used"] != 0 or token_row["expires_at"] < now_iso:
        record_audit_entry(
            db,
            action="experiment_start_invalid_token",
            target="simulated",
            details={"token": req.token[:8] + "..."},
            user=current_user,
            ip=ip,
            success=False,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid, expired, or already consumed experiment confirmation token.",
        )

    # Consume token
    db.execute("UPDATE experiment_tokens SET used = 1 WHERE token = ?", (req.token,))
    db.commit()

    experiment_id = f"sim-{uuid.uuid4().hex[:8]}"
    db_path = getattr(request.app.state, "db_path", "data/aervyra.db")

    # Start simulation job in background
    start_simulated_run(
        db_path=db_path,
        run_id=experiment_id,
        steps=req.steps,
        ambient_temp_c=req.ambient_temp_c,
    )

    record_audit_entry(
        db,
        action="start_simulated_experiment",
        target=experiment_id,
        details={"steps": req.steps, "ambient_c": req.ambient_temp_c},
        user=current_user,
        source_context="simulator",
        ip=ip,
        success=True,
    )

    return ExperimentStartResponse(
        experiment_id=experiment_id,
        status="running",
        source="SIMULATOR",
        steps=req.steps,
        started_at=now_iso,
    )


start_simulated_experiment._required_role = "operator"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# POST /experiments/{experiment_id}/stop
# ---------------------------------------------------------------------------


@router.post(
    "/{experiment_id}/stop",
    response_model=ExperimentStopResponse,
    dependencies=[Depends(require_role(Role.OPERATOR)), Depends(verify_csrf)],
    summary="Halt an active simulated experiment",
)
def stop_experiment(
    experiment_id: str,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> ExperimentStopResponse:
    ip = request.client.host if request.client else None

    stopped = stop_simulated_run(experiment_id)
    now_iso = datetime.now(timezone.utc).isoformat()

    record_audit_entry(
        db,
        action="stop_simulated_experiment",
        target=experiment_id,
        details={"halted": stopped},
        user=current_user,
        source_context="simulator",
        ip=ip,
        success=True,
    )


    return ExperimentStopResponse(
        experiment_id=experiment_id,
        status="stopped" if stopped else "not_running",
        stopped_at=now_iso,
        message=f"Experiment '{experiment_id}' stop signal dispatched.",
    )


stop_experiment._required_role = "operator"  # type: ignore[attr-defined]
