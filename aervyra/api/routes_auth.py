"""
aervyra/api/routes_auth.py
--------------------------
Authentication routes: login, logout, me, and csrf token issuance.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Optional

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response, status

from aervyra.api.audit import record_audit_entry
from aervyra.api.auth import (
    Role,
    create_session,
    destroy_session,
    is_account_locked,
    record_login_failure,
    record_login_success,
    verify_password,
)
from aervyra.api.config import ApiConfig
from aervyra.api.dependencies import (
    get_config,
    get_current_user,
    get_db,
    require_role,
    verify_csrf,
)
from aervyra.api.schemas import (
    CsrfResponse,
    LoginRequest,
    LoginResponse,
    MessageResponse,
    UserProfileResponse,
)

router = APIRouter(prefix="/auth", tags=["auth"])


# ---------------------------------------------------------------------------
# POST /auth/login
# ---------------------------------------------------------------------------


@router.post("/login", response_model=LoginResponse, dependencies=[Depends(require_role("public"))])
async def login(
    req: LoginRequest,
    request: Request,
    response: Response,
    db: sqlite3.Connection = Depends(get_db),
    cfg: ApiConfig = Depends(get_config),
) -> LoginResponse:
    ip = request.client.host if request.client else None

    # Fetch user by username
    cursor = db.execute("SELECT * FROM users WHERE username = ?", (req.username,))
    user = cursor.fetchone()

    # Check if account is locked
    if user and is_account_locked(user):
        record_audit_entry(
            db, action="lockout_rejected", target=req.username,
            details={"reason": "account_temporarily_locked"},
            ip=ip, success=False,
        )
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Account is temporarily locked due to failed attempts. Try again later.",
        )

    # Validate user credentials
    if not user or not user["is_active"] or not verify_password(req.password, user["password_hash"]):
        # Increment failed attempts on existing user
        if user:
            was_locked = record_login_failure(
                db, req.username,
                max_failures=cfg.max_login_failures,
                lockout_duration_s=cfg.lockout_duration_s,
            )
            if was_locked:
                record_audit_entry(
                    db, action="account_locked", target=req.username,
                    details={"failures": cfg.max_login_failures},
                    ip=ip, success=False,
                )

        record_audit_entry(
            db, action="login_failure", target=req.username,
            details={"username": req.username}, ip=ip, success=False,
        )
        # Generic error message to prevent username enumeration
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    # Credentials valid: record success and create session
    record_login_success(db, user["id"])
    cookie_token, csrf_token = create_session(
        db, user_id=user["id"], secret_key=cfg.secret_key, ttl_s=cfg.session_ttl_s,
    )

    # Set HttpOnly session cookie
    response.set_cookie(
        key="aervyra_session",
        value=cookie_token,
        max_age=cfg.session_ttl_s,
        httponly=True,
        samesite="lax",
        secure=False,  # Set True in HTTPS production
    )

    user_dict = {"user_id": user["id"], "username": user["username"], "role": user["role"]}
    record_audit_entry(
        db, action="login_success", target=user["username"],
        user=user_dict, ip=ip, success=True,
    )

    return LoginResponse(
        user_id=user["id"],
        username=user["username"],
        role=user["role"],
        csrf_token=csrf_token,
        session_token=cookie_token,
    )

login._required_role = "public"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# POST /auth/logout
# ---------------------------------------------------------------------------


@router.post(
    "/logout",
    response_model=MessageResponse,
    dependencies=[Depends(require_role("viewer")), Depends(verify_csrf)],
)
async def logout(
    request: Request,
    response: Response,
    db: sqlite3.Connection = Depends(get_db),
    current_user: Optional[dict[str, Any]] = Depends(get_current_user),
) -> MessageResponse:
    ip = request.client.host if request.client else None
    if current_user and current_user.get("session_id"):
        destroy_session(db, current_user["session_id"])
        record_audit_entry(
            db, action="logout", target=current_user["username"],
            user=current_user, ip=ip, success=True,
        )

    response.delete_cookie(key="aervyra_session")
    return MessageResponse(message="Logged out successfully")

logout._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /auth/me
# ---------------------------------------------------------------------------


@router.get(
    "/me",
    response_model=UserProfileResponse,
    dependencies=[Depends(require_role("viewer"))],
)
async def get_me(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> UserProfileResponse:
    return UserProfileResponse(
        user_id=current_user.get("user_id"),
        username=current_user.get("username", "guest"),
        role=current_user.get("role", Role.VIEWER.value),
        is_active=current_user.get("is_active", True),
        is_guest=current_user.get("is_guest", False),
        csrf_token=current_user.get("csrf_token"),
    )

get_me._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /auth/csrf
# ---------------------------------------------------------------------------


@router.get(
    "/csrf",
    response_model=CsrfResponse,
    dependencies=[Depends(require_role("public"))],
)
async def get_csrf(
    current_user: Optional[dict[str, Any]] = Depends(get_current_user),
    cfg: ApiConfig = Depends(get_config),
) -> CsrfResponse:
    # If user has an active session, return paired token, else return empty or guest token
    csrf_token = current_user.get("csrf_token") if current_user else "guest-csrf-token"
    return CsrfResponse(csrf_token=csrf_token or "guest-csrf-token")

get_csrf._required_role = "public"  # type: ignore[attr-defined]
