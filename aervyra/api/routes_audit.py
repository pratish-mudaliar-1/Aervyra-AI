"""
aervyra/api/routes_audit.py
--------------------------
Audit log query endpoints (Admin role required).
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query, Request

from aervyra.api.auth import Role
from aervyra.api.dependencies import get_db, require_role
from aervyra.api.schemas import AuditLogEntry, AuditLogResponse

router = APIRouter(prefix="/audit", tags=["Audit"])


@router.get(
    "",
    response_model=AuditLogResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
    summary="Query audit log entries",
)
def get_audit_log(
    user_id: Optional[int] = Query(None, description="Filter by user ID"),
    action: Optional[str] = Query(None, description="Filter by action name"),
    success: Optional[bool] = Query(None, description="Filter by success status"),
    from_ts: Optional[str] = Query(None, description="ISO-8601 start timestamp"),
    to_ts: Optional[str] = Query(None, description="ISO-8601 end timestamp"),
    limit: int = Query(50, ge=1, le=500, description="Items per page"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    db: sqlite3.Connection = Depends(get_db),
) -> AuditLogResponse:
    """
    Search and paginate append-only audit log events.
    Strictly restricted to Admin role.
    """
    conditions: list[str] = []
    params: list[Any] = []

    if user_id is not None:
        conditions.append("user_id = ?")
        params.append(user_id)
    if action is not None:
        conditions.append("action = ?")
        params.append(action)
    if success is not None:
        conditions.append("success = ?")
        params.append(1 if success else 0)
    if from_ts is not None:
        conditions.append("ts >= ?")
        params.append(from_ts)
    if to_ts is not None:
        conditions.append("ts <= ?")
        params.append(to_ts)

    where_clause = ""
    if conditions:
        where_clause = "WHERE " + " AND ".join(conditions)

    count_cursor = db.execute(f"SELECT COUNT(*) FROM audit_log {where_clause}", params)
    total = count_cursor.fetchone()[0]

    query = f"""
        SELECT id, ts, user_id, username, role, action, target, details_json, source_context, ip, success
        FROM audit_log
        {where_clause}
        ORDER BY id DESC
        LIMIT ? OFFSET ?
    """
    rows = db.execute(query, params + [limit, offset]).fetchall()

    items: list[AuditLogEntry] = []
    for r in rows:
        details_val = None
        if r["details_json"]:
            try:
                details_val = json.loads(r["details_json"])
            except Exception:
                details_val = {"raw": r["details_json"]}

        items.append(
            AuditLogEntry(
                id=r["id"],
                ts=r["ts"],
                user_id=r["user_id"],
                username=r["username"],
                role=r["role"],
                action=r["action"],
                target=r["target"],
                details=details_val,
                source_context=r["source_context"],
                ip=r["ip"],
                success=bool(r["success"]),
            )
        )

    return AuditLogResponse(total=total, limit=limit, offset=offset, items=items)



get_audit_log._required_role = "admin"  # type: ignore[attr-defined]

