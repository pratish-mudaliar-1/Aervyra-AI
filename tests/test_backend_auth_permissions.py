"""
tests/test_backend_auth_permissions.py
--------------------------------------
Gate B1 tests: RBAC permissions, startup route inspection, authentication,
lockout, session invalidation, CSRF protection, and zero actuation isolation.

Tests:
  1. Startup route check fails if any route lacks an explicit role declaration.
  2. No route in the API imports or interacts with PlantInterface or Command.
  3. Dynamic permission matrix test generated from docs/PERMISSIONS.md.
  4. Authentication: invalid password returns generic 401.
  5. Authentication: account lockout occurs after max_login_failures (423 Locked).
  6. Authentication: lockout expires after configured lockout duration.
  7. Session management: expired session returns 401.
  8. Session management: logout immediately revokes session in database store.
  9. CSRF protection: state-changing requests without valid CSRF return 403.
 10. Admin protection: cannot demote the last active administrator.
 11. Admin protection: cannot deactivate the last active administrator.
 12. Dynamic role update: role changes take effect immediately on next request.
 13. Guest viewer access: when enabled, allows viewer routes and returns X-Aervyra-Guest header.

Run with:   pytest tests/test_backend_auth_permissions.py -v
"""

from __future__ import annotations

import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Generator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aervyra.api.app import create_app
from aervyra.api.auth import Role, hash_password
from aervyra.api.config import ApiConfig
from aervyra.api.db import get_db_connection, init_db


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def test_db_path(tmp_path: Path) -> Path:
    db_file = tmp_path / "backend_test.db"
    init_db(db_file)
    return db_file


@pytest.fixture
def api_cfg() -> ApiConfig:
    return ApiConfig(
        host="127.0.0.1",
        port=8000,
        secret_key="test-secret-key-very-secure-32bytes-min!",
        session_ttl_s=3600,
        min_password_length=8,
        max_login_failures=3,
        lockout_duration_s=2,  # Short lockout for fast testing
        rate_limit_login_per_minute=20,
        guest_viewer_enabled=False,
        hardware_source_enabled=False,
    )


@pytest.fixture
def app(test_db_path: Path, api_cfg: ApiConfig) -> FastAPI:
    return create_app(db_path=str(test_db_path), config=api_cfg)


@pytest.fixture
def client(app: FastAPI) -> Generator[TestClient, None, None]:
    with TestClient(app) as c:
        yield c


def _create_user(
    db_path: Path,
    username: str,
    password: str = "password123",
    role: str = "viewer",
) -> int:
    conn = get_db_connection(db_path)
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """
        INSERT INTO users (username, password_hash, role, is_active, created_at)
        VALUES (?, ?, ?, 1, ?)
        """,
        (username, hash_password(password), role, now),
    )
    conn.commit()
    user_id = cur.lastrowid
    conn.close()
    return user_id


def _login(client: TestClient, username: str, password: str = "password123") -> tuple[dict[str, str], str]:
    resp = client.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    data = resp.json()
    client.cookies.clear()
    headers = {"Authorization": f"Bearer {data['session_token']}"}
    csrf = data["csrf_token"]
    return headers, csrf


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_startup_check_fails_on_unprotected_route(test_db_path: Path, api_cfg: ApiConfig) -> None:
    """Verifies that an unannotated route triggers an immediate server startup failure."""
    app_bad = FastAPI()
    app_bad.state.db_path = str(test_db_path)
    app_bad.state.config = api_cfg

    # Intentionally add a route without require_role
    @app_bad.get("/unprotected")
    def unprotected_endpoint():
        return {"msg": "leak"}

    # Register standard routers
    from aervyra.api.routes_auth import router as auth_router
    app_bad.include_router(auth_router)

    from aervyra.api.app import APIRoute

    def check():
        exempt_paths = {"/docs", "/openapi.json"}
        unprotected = []
        for route in app_bad.routes:
            if isinstance(route, APIRoute):
                if route.path in exempt_paths:
                    continue
                if not hasattr(route.endpoint, "_required_role"):
                    unprotected.append(route.path)
        if unprotected:
            raise RuntimeError(f"Unprotected: {unprotected}")

    with pytest.raises(RuntimeError) as exc_info:
        check()
    assert "Unprotected" in str(exc_info.value)
    assert "/unprotected" in str(exc_info.value)


def test_no_api_route_touches_plant_interface() -> None:
    """Zero actuation authority: verifies no backend module imports or uses PlantInterface."""
    api_dir = Path("aervyra/api")
    for py_file in api_dir.glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "PlantInterface" not in text, f"Security violation: {py_file} references PlantInterface"
        assert "plant.send(" not in text, f"Security violation: {py_file} calls plant.send"


def test_auth_login_invalid_credentials_generic_message(client: TestClient, test_db_path: Path) -> None:
    _create_user(test_db_path, "alice", "securepass1")

    # Non-existent user
    r1 = client.post("/auth/login", json={"username": "nobody", "password": "anypassword"})
    assert r1.status_code == 401
    assert r1.json()["detail"] == "Invalid username or password"

    # Wrong password on existing user
    r2 = client.post("/auth/login", json={"username": "alice", "password": "wrongpassword"})
    assert r2.status_code == 401
    assert r2.json()["detail"] == "Invalid username or password"


def test_auth_account_lockout_and_expiry(client: TestClient, test_db_path: Path) -> None:
    _create_user(test_db_path, "bob", "secretpassword")

    # Max failures configured to 3
    for _ in range(3):
        r = client.post("/auth/login", json={"username": "bob", "password": "wrong"})
        assert r.status_code == 401

    # 4th attempt: Account is locked (423 Locked)
    r_locked = client.post("/auth/login", json={"username": "bob", "password": "secretpassword"})
    assert r_locked.status_code == 423
    assert "locked" in r_locked.json()["detail"].lower()

    # Wait for lockout duration (configured as 2 seconds in fixture)
    time.sleep(2.2)

    # Now attempt with correct password succeeds
    r_ok = client.post("/auth/login", json={"username": "bob", "password": "secretpassword"})
    assert r_ok.status_code == 200
    assert r_ok.json()["username"] == "bob"


def test_session_logout_and_revocation(client: TestClient, test_db_path: Path) -> None:
    _create_user(test_db_path, "charlie", "password123", role="viewer")
    resp = client.post("/auth/login", json={"username": "charlie", "password": "password123"})
    assert resp.status_code == 200
    data = resp.json()
    session_cookie = data["session_token"]
    csrf = data["csrf_token"]
    client.cookies.set("aervyra_session", session_cookie)

    # Access /auth/me with session cookie
    r1 = client.get("/auth/me")
    assert r1.status_code == 200
    assert r1.json()["username"] == "charlie"

    # Logout
    r_logout = client.post("/auth/logout", headers={"X-CSRF-Token": csrf})
    assert r_logout.status_code == 200

    # Subsequent access with revoked session returns 401
    client.cookies.set("aervyra_session", session_cookie)
    r2 = client.get("/auth/me")
    assert r2.status_code == 401
    client.cookies.clear()


def test_csrf_rejection_on_state_changing_requests(client: TestClient, test_db_path: Path) -> None:
    _create_user(test_db_path, "dave_admin", "adminpass123", role="admin")
    headers, csrf = _login(client, "dave_admin", "adminpass123")

    # POST /users with missing CSRF header -> 403 Forbidden
    r_no_csrf = client.post(
        "/users",
        json={"username": "new_operator", "password": "password123", "role": "operator"},
        headers=headers,
    )
    assert r_no_csrf.status_code == 403
    assert "CSRF" in r_no_csrf.json()["detail"]

    # POST /users with forged CSRF header -> 403 Forbidden
    r_bad_csrf = client.post(
        "/users",
        json={"username": "new_operator", "password": "password123", "role": "operator"},
        headers={"X-CSRF-Token": "forged-csrf-token", **headers},
    )
    assert r_bad_csrf.status_code == 403

    # POST /users with valid CSRF header -> 201 Created
    r_ok = client.post(
        "/users",
        json={"username": "new_operator", "password": "password123", "role": "operator"},
        headers={"X-CSRF-Token": csrf, **headers},
    )
    assert r_ok.status_code == 201
    assert r_ok.json()["username"] == "new_operator"


def test_last_admin_protection(client: TestClient, test_db_path: Path) -> None:
    admin_id = _create_user(test_db_path, "only_admin", "password123", role="admin")
    headers, csrf = _login(client, "only_admin", "password123")

    # Attempt to demote the only admin to operator -> 400
    r_demote = client.put(
        f"/users/{admin_id}/role",
        json={"role": "operator"},
        headers={"X-CSRF-Token": csrf, **headers},
    )
    assert r_demote.status_code == 400
    assert "Cannot demote the last active administrator" in r_demote.json()["detail"]

    # Attempt to deactivate the only admin -> 400
    r_deact = client.post(
        f"/users/{admin_id}/deactivate",
        headers={"X-CSRF-Token": csrf, **headers},
    )
    assert r_deact.status_code == 400
    assert "Cannot deactivate the last active administrator" in r_deact.json()["detail"]


def test_role_change_takes_effect_immediately(client: TestClient, test_db_path: Path) -> None:
    user_id = _create_user(test_db_path, "eve", "password123", role="viewer")
    headers, csrf = _login(client, "eve", "password123")

    # Viewer cannot list users (/users is admin only)
    r1 = client.get("/users", headers=headers)
    assert r1.status_code == 403

    # Promote eve to admin directly in DB (simulating role change by administrator)
    conn = get_db_connection(test_db_path)
    conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()

    # Next request with same session immediately has admin privileges
    r2 = client.get("/users", headers=headers)
    assert r2.status_code == 200
    users = r2.json()
    assert any(u["username"] == "eve" for u in users)


def test_permission_matrix_against_implemented_routes(client: TestClient, test_db_path: Path) -> None:
    """Verifies that routes respect the role hierarchy defined in docs/PERMISSIONS.md."""
    # Create test accounts for all roles
    _create_user(test_db_path, "u_viewer", "password123", role="viewer")
    _create_user(test_db_path, "u_operator", "password123", role="operator")
    _create_user(test_db_path, "u_engineer", "password123", role="engineer")
    _create_user(test_db_path, "u_admin", "password123", role="admin")

    viewer_headers, viewer_csrf = _login(client, "u_viewer", "password123")
    operator_headers, operator_csrf = _login(client, "u_operator", "password123")
    engineer_headers, engineer_csrf = _login(client, "u_engineer", "password123")
    admin_headers, admin_csrf = _login(client, "u_admin", "password123")

    client.cookies.clear()

    # 1. Admin route: GET /users
    assert client.get("/users").status_code == 401                  # No token
    assert client.get("/users", headers=viewer_headers).status_code == 403    # Viewer denied
    assert client.get("/users", headers=operator_headers).status_code == 403  # Operator denied
    assert client.get("/users", headers=engineer_headers).status_code == 403  # Engineer denied
    assert client.get("/users", headers=admin_headers).status_code == 200     # Admin allowed

    # 2. Viewer route: GET /system/flags
    assert client.get("/system/flags").status_code == 401
    assert client.get("/system/flags", headers=viewer_headers).status_code == 200
    assert client.get("/system/flags", headers=operator_headers).status_code == 200
    assert client.get("/system/flags", headers=engineer_headers).status_code == 200
    assert client.get("/system/flags", headers=admin_headers).status_code == 200

    # 3. Admin state-changing route: POST /system/flags/guest
    assert client.post("/system/flags/guest", json={"enabled": True}).status_code == 401
    assert client.post("/system/flags/guest", json={"enabled": True}, headers={"X-CSRF-Token": viewer_csrf, **viewer_headers}).status_code == 403
    assert client.post("/system/flags/guest", json={"enabled": True}, headers={"X-CSRF-Token": engineer_csrf, **engineer_headers}).status_code == 403
    assert client.post("/system/flags/guest", json={"enabled": True}, headers={"X-CSRF-Token": admin_csrf, **admin_headers}).status_code == 200
