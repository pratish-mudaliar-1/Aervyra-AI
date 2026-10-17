"""
aervyra/api/routes_users.py
---------------------------
User management routes: list, create, change role, and deactivate.
Protected strictly for admin role.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status

from aervyra.api.audit import record_audit_entry
from aervyra.api.auth import Role, hash_password, is_account_locked
from aervyra.api.dependencies import (
    get_config,
    get_current_user,
    get_db,
    require_role,
    verify_csrf,
)
from aervyra.api.schemas import (
    MessageResponse,
    RoleUpdateRequest,
    UserCreateRequest,
    UserResponse,
)

router = APIRouter(prefix="/users", tags=["users"])


# ---------------------------------------------------------------------------
# GET /users (admin)
# ---------------------------------------------------------------------------


@router.get(
    "",
    response_model=list[UserResponse],
    dependencies=[Depends(require_role("admin"))],
)
async def list_users(
    db: sqlite3.Connection = Depends(get_db),
) -> list[UserResponse]:
    cursor = db.execute(
        """
        SELECT id, username, role, is_active, created_at, last_login, locked_until
        FROM users
        ORDER BY id ASC
        """
    )
    rows = cursor.fetchall()
    now = datetime.now(timezone.utc)
    return [
        UserResponse(
            id=r["id"],
            username=r["username"],
            role=r["role"],
            is_active=bool(r["is_active"]),
            created_at=r["created_at"],
            last_login=r["last_login"],
            is_locked=is_account_locked(r, now),
        )
        for r in rows
    ]

list_users._required_role = "admin"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# POST /users (admin)
# ---------------------------------------------------------------------------


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role("admin")), Depends(verify_csrf)],
)
async def create_user(
    req: UserCreateRequest,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> UserResponse:
    ip = request.client.host if request.client else None

    # Check if username already exists
    cursor = db.execute("SELECT id FROM users WHERE username = ?", (req.username,))
    if cursor.fetchone():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Username '{req.username}' already exists",
        )

    pw_hash = hash_password(req.password)
    now = datetime.now(timezone.utc).isoformat()

    cursor = db.execute(
        """
        INSERT INTO users (username, password_hash, role, is_active, created_at)
        VALUES (?, ?, ?, 1, ?)
        """,
        (req.username, pw_hash, req.role.value, now),
    )
    db.commit()
    new_id = cursor.lastrowid

    record_audit_entry(
        db, action="user_create", target=req.username,
        details={"user_id": new_id, "role": req.role.value},
        user=current_user, ip=ip, success=True,
    )

    return UserResponse(
        id=new_id,
        username=req.username,
        role=req.role.value,
        is_active=True,
        created_at=now,
        last_login=None,
        is_locked=False,
    )

create_user._required_role = "admin"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# PUT /users/{id}/role (admin)
# ---------------------------------------------------------------------------


@router.put(
    "/{user_id}/role",
    response_model=MessageResponse,
    dependencies=[Depends(require_role("admin")), Depends(verify_csrf)],
)
async def update_user_role(
    user_id: int,
    req: RoleUpdateRequest,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> MessageResponse:
    ip = request.client.host if request.client else None

    cursor = db.execute("SELECT id, username, role, is_active FROM users WHERE id = ?", (user_id,))
    target = cursor.fetchone()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Protection: Cannot demote the last active administrator
    if target["role"] == Role.ADMIN.value and req.role.value != Role.ADMIN.value and target["is_active"]:
        cur = db.execute("SELECT COUNT(*) as count FROM users WHERE role = 'admin' AND is_active = 1")
        admin_count = cur.fetchone()["count"]
        if admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot demote the last active administrator",
            )

    old_role = target["role"]
    db.execute("UPDATE users SET role = ? WHERE id = ?", (req.role.value, user_id))
    db.commit()

    record_audit_entry(
        db, action="role_change", target=target["username"],
        details={"user_id": user_id, "old_role": old_role, "new_role": req.role.value},
        user=current_user, ip=ip, success=True,
    )

    return MessageResponse(
        message=f"User '{target['username']}' role updated from {old_role} to {req.role.value}"
    )

update_user_role._required_role = "admin"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# POST /users/{id}/deactivate (admin)
# ---------------------------------------------------------------------------


@router.post(
    "/{user_id}/deactivate",
    response_model=MessageResponse,
    dependencies=[Depends(require_role("admin")), Depends(verify_csrf)],
)
async def deactivate_user(
    user_id: int,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> MessageResponse:
    ip = request.client.host if request.client else None

    cursor = db.execute("SELECT id, username, role, is_active FROM users WHERE id = ?", (user_id,))
    target = cursor.fetchone()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Protection: Cannot deactivate the last active administrator
    if target["role"] == Role.ADMIN.value and target["is_active"]:
        cur = db.execute("SELECT COUNT(*) as count FROM users WHERE role = 'admin' AND is_active = 1")
        admin_count = cur.fetchone()["count"]
        if admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot deactivate the last active administrator",
            )

    db.execute("UPDATE users SET is_active = 0 WHERE id = ?", (user_id,))
    # Immediate session revocation
    db.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
    db.commit()

    record_audit_entry(
        db, action="user_deactivate", target=target["username"],
        details={"user_id": user_id, "role": target["role"]},
        user=current_user, ip=ip, success=True,
    )

    return MessageResponse(message=f"User '{target['username']}' deactivated successfully")

deactivate_user._required_role = "admin"  # type: ignore[attr-defined]
