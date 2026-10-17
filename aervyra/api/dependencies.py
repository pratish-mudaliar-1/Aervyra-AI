"""
aervyra/api/dependencies.py
----------------------------
FastAPI dependencies for database access, authentication, RBAC authorization,
and CSRF verification.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Callable, Generator, Optional

from fastapi import Cookie, Depends, Header, HTTPException, Request, status

from aervyra.api.auth import (
    Role,
    destroy_session,
    role_satisfies,
    validate_session,
    verify_csrf_token,
)
from aervyra.api.config import ApiConfig, load_api_config
from aervyra.api.db import get_db_connection


# ---------------------------------------------------------------------------
# Global Config Cache & DB Dependency
# ---------------------------------------------------------------------------

_cfg_cache: Optional[ApiConfig] = None


def get_config(request: Request) -> ApiConfig:
    if hasattr(request.app.state, "config") and request.app.state.config is not None:
        return request.app.state.config
    global _cfg_cache
    if _cfg_cache is None:
        _cfg_cache = load_api_config()
    return _cfg_cache


def get_db(request: Request) -> Generator[sqlite3.Connection, None, None]:
    """Yield database connection from request state or default location."""
    db_path = getattr(request.app.state, "db_path", "data/aervyra.db")
    conn = get_db_connection(db_path, read_only=False)
    try:
        yield conn
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Authentication Dependency
# ---------------------------------------------------------------------------


def get_current_user(
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    aervyra_session: Optional[str] = Cookie(None),
    authorization: Optional[str] = Header(None),
) -> Optional[dict[str, Any]]:
    """
    Extract user from signed session cookie or Bearer header.
    Re-checks database on every request so role updates or deactivations take effect immediately.
    """
    cfg = get_config(request)

    # Extract token: explicit Authorization header takes priority over cookie
    token = None
    if authorization:
        parts = authorization.split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            token = parts[1]
    if not token:
        token = aervyra_session

    user_info = None
    if token:
        user_info = validate_session(db, token, cfg.secret_key, ttl_s=cfg.session_ttl_s)

    if user_info is not None:
        user_info["is_guest"] = False
        request.state.user = user_info
        return user_info

    # Check guest viewer fallback
    guest_enabled = cfg.guest_viewer_enabled
    # Also check dynamic flag in DB
    try:
        cur = db.execute("SELECT flag_value FROM system_flags WHERE flag_key = 'guest_viewer_enabled'")
        row = cur.fetchone()
        if row is not None:
            val_str = str(row["flag_value"]).strip().lower()
            guest_enabled = val_str in ("1", "true")
    except Exception:
        pass

    if guest_enabled:
        guest_dict = {
            "user_id": None,
            "username": "guest",
            "role": Role.VIEWER.value,
            "is_active": True,
            "session_id": None,
            "csrf_token": None,
            "is_guest": True,
        }
        request.state.user = guest_dict
        return guest_dict

    request.state.user = None
    return None



# ---------------------------------------------------------------------------
# Role Enforcement Dependency
# ---------------------------------------------------------------------------


def require_role(min_role: str) -> Callable[..., Any]:
    """
    Factory creating a FastAPI dependency that verifies the user meets min_role.
    Decorates the dependency function with _required_role for route startup inspection.
    """

    async def _role_checker(
        request: Request,
        current_user: Optional[dict[str, Any]] = Depends(get_current_user),
    ) -> Optional[dict[str, Any]]:
        if min_role == "public":
            return current_user

        if current_user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            )

        if not role_satisfies(current_user["role"], min_role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Forbidden: '{current_user['role']}' role lacks required '{min_role}' privileges",
            )

        return current_user

    # Attach metadata for startup introspection
    _role_checker._required_role = min_role  # type: ignore[attr-defined]
    return _role_checker


# ---------------------------------------------------------------------------
# CSRF Verification Dependency
# ---------------------------------------------------------------------------


async def verify_csrf(
    request: Request,
    current_user: Optional[dict[str, Any]] = Depends(get_current_user),
    cfg: ApiConfig = Depends(get_config),
    x_csrf_token: Optional[str] = Header(None, alias="X-CSRF-Token"),
) -> None:
    """
    Verify CSRF token on state-changing methods (POST, PUT, DELETE, PATCH).
    Exempts public endpoints and unauthenticated guest sessions.
    """
    if request.method not in ("POST", "PUT", "DELETE", "PATCH"):
        return

    # Check if route is marked public
    route_endpoint = getattr(request.scope.get("endpoint"), "_required_role", None)
    if route_endpoint == "public":
        return

    if current_user and not current_user.get("is_guest", False):
        session_id = current_user.get("session_id")
        if not session_id or not verify_csrf_token(x_csrf_token or "", session_id, cfg.secret_key):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid or missing CSRF token",
            )

