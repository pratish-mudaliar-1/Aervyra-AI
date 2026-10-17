"""
aervyra/api/routes_system.py
----------------------------
System flags and administrative runtime toggles.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request

from aervyra.api.audit import record_audit_entry
from aervyra.api.config import ApiConfig
from aervyra.api.dependencies import (
    get_config,
    get_current_user,
    get_db,
    require_role,
    verify_csrf,
)
from aervyra.api.schemas import (
    FlagUpdateRequest,
    MessageResponse,
    SystemFlagsResponse,
)

router = APIRouter(prefix="/system", tags=["system"])


def _get_flag(db: sqlite3.Connection, key: str, default: bool) -> bool:
    cur = db.execute("SELECT flag_value FROM system_flags WHERE flag_key = ?", (key,))
    row = cur.fetchone()
    if row is None:
        return default
    return row["flag_value"].lower() == "true"


def _set_flag(db: sqlite3.Connection, key: str, value: bool, updated_by: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT INTO system_flags (flag_key, flag_value, updated_at, updated_by)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(flag_key) DO UPDATE SET
            flag_value = excluded.flag_value,
            updated_at = excluded.updated_at,
            updated_by = excluded.updated_by
        """,
        (key, str(value).lower(), now, updated_by),
    )
    db.commit()


# ---------------------------------------------------------------------------
# GET /system/flags (viewer)
# ---------------------------------------------------------------------------


@router.get(
    "/flags",
    response_model=SystemFlagsResponse,
    dependencies=[Depends(require_role("viewer"))],
)
async def get_system_flags(
    db: sqlite3.Connection = Depends(get_db),
    cfg: ApiConfig = Depends(get_config),
) -> SystemFlagsResponse:
    guest_val = _get_flag(db, "guest_viewer_enabled", cfg.guest_viewer_enabled)
    hardware_val = _get_flag(db, "hardware_source_enabled", cfg.hardware_source_enabled)
    return SystemFlagsResponse(
        guest_viewer_enabled=guest_val,
        hardware_source_enabled=hardware_val,
    )

get_system_flags._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# POST /system/flags/guest (admin)
# ---------------------------------------------------------------------------


@router.post(
    "/flags/guest",
    response_model=MessageResponse,
    dependencies=[Depends(require_role("admin")), Depends(verify_csrf)],
)
async def toggle_guest_flag(
    req: FlagUpdateRequest,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> MessageResponse:
    ip = request.client.host if request.client else None
    _set_flag(db, "guest_viewer_enabled", req.enabled, current_user.get("username", "admin"))

    record_audit_entry(
        db, action="guest_toggle", target="guest_viewer_enabled",
        details={"enabled": req.enabled},
        user=current_user, ip=ip, success=True,
    )

    return MessageResponse(message=f"Guest viewer access set to {req.enabled}")

toggle_guest_flag._required_role = "admin"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# POST /system/flags/hardware (admin)
# ---------------------------------------------------------------------------


@router.post(
    "/flags/hardware",
    response_model=MessageResponse,
    dependencies=[Depends(require_role("admin")), Depends(verify_csrf)],
)
async def toggle_hardware_flag(
    req: FlagUpdateRequest,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> MessageResponse:
    ip = request.client.host if request.client else None
    _set_flag(db, "hardware_source_enabled", req.enabled, current_user.get("username", "admin"))

    record_audit_entry(
        db, action="hardware_toggle", target="hardware_source_enabled",
        details={"enabled": req.enabled},
        user=current_user, ip=ip, success=True,
    )

    return MessageResponse(message=f"Hardware data source access set to {req.enabled}")

toggle_hardware_flag._required_role = "admin"  # type: ignore[attr-defined]
