"""
aervyra/api/auth.py
-------------------
Authentication, Argon2 password hashing, session tokens, CSRF protection,
and role authorization logic.
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

# Argon2id password hasher instance
_hasher = PasswordHasher()


# ---------------------------------------------------------------------------
# Roles & Hierarchy
# ---------------------------------------------------------------------------


class Role(str, enum.Enum):
    VIEWER = "viewer"
    OPERATOR = "operator"
    ENGINEER = "engineer"
    ADMIN = "admin"


_ROLE_RANKS: dict[str, int] = {
    Role.VIEWER.value: 1,
    Role.OPERATOR.value: 2,
    Role.ENGINEER.value: 3,
    Role.ADMIN.value: 4,
}


def role_satisfies(user_role: str, min_role: str) -> bool:
    """True if user_role meets or exceeds min_role in the hierarchy."""
    user_rank = _ROLE_RANKS.get(user_role, 0)
    min_rank = _ROLE_RANKS.get(min_role, 999)
    return user_rank >= min_rank


# ---------------------------------------------------------------------------
# Password Management (Argon2id)
# ---------------------------------------------------------------------------


def hash_password(password: str) -> str:
    """Hash password using Argon2id with salt."""
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify plaintext password against Argon2 hash."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


# ---------------------------------------------------------------------------
# Account Lockout
# ---------------------------------------------------------------------------


def is_account_locked(user_row: sqlite3.Row, now: Optional[datetime] = None) -> bool:
    """True if user account is currently locked due to consecutive failed attempts."""
    now_dt = now or datetime.now(timezone.utc)
    locked_until_str = user_row["locked_until"]
    if not locked_until_str:
        return False
    try:
        locked_until = datetime.fromisoformat(locked_until_str)
        if locked_until.tzinfo is None:
            locked_until = locked_until.replace(tzinfo=timezone.utc)
        return now_dt < locked_until
    except (ValueError, TypeError):
        return False


def record_login_failure(
    conn: sqlite3.Connection,
    username: str,
    max_failures: int = 5,
    lockout_duration_s: int = 900,
) -> bool:
    """
    Increment failed login count. If threshold exceeded, lock account for duration.
    Returns True if account was locked by this failure.
    """
    now = datetime.now(timezone.utc)
    cursor = conn.execute("SELECT id, failed_attempts FROM users WHERE username = ?", (username,))
    row = cursor.fetchone()
    if not row:
        return False

    attempts = row["failed_attempts"] + 1
    locked = False
    locked_until_iso = None

    if attempts >= max_failures:
        locked = True
        locked_until_iso = (now + timedelta(seconds=lockout_duration_s)).isoformat()

    conn.execute(
        """
        UPDATE users
        SET failed_attempts = ?, locked_until = ?
        WHERE id = ?
        """,
        (attempts, locked_until_iso, row["id"]),
    )
    conn.commit()
    return locked


def record_login_success(conn: sqlite3.Connection, user_id: int) -> None:
    """Reset failed attempts and record login timestamp upon successful authentication."""
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        UPDATE users
        SET failed_attempts = 0, locked_until = NULL, last_login = ?
        WHERE id = ?
        """,
        (now, user_id),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Session & CSRF Token Management
# ---------------------------------------------------------------------------


def create_session(
    conn: sqlite3.Connection,
    user_id: int,
    secret_key: str,
    ttl_s: int = 86400,
) -> tuple[str, str]:
    """
    Generate new session in user_sessions table and compute paired CSRF token.
    Returns: (session_cookie_token, csrf_token).
    """
    now = datetime.now(timezone.utc)
    session_id = str(uuid.uuid4())
    expires_at = (now + timedelta(seconds=ttl_s)).isoformat()
    csrf_token = generate_csrf_token(session_id, secret_key)

    conn.execute(
        """
        INSERT INTO user_sessions (session_id, user_id, created_at, expires_at, csrf_token)
        VALUES (?, ?, ?, ?, ?)
        """,
        (session_id, user_id, now.isoformat(), expires_at, csrf_token),
    )
    conn.commit()

    serializer = URLSafeTimedSerializer(secret_key)
    cookie_token = serializer.dumps(session_id, salt="aervyra-session")
    return cookie_token, csrf_token


def validate_session(
    conn: sqlite3.Connection,
    cookie_token: str,
    secret_key: str,
    ttl_s: int = 86400,
) -> Optional[dict[str, Any]]:
    """
    Validate session token and check database store.
    Returns user dictionary with role if valid, None if invalid or expired.
    """
    serializer = URLSafeTimedSerializer(secret_key)
    try:
        session_id = serializer.loads(cookie_token, salt="aervyra-session", max_age=ttl_s)
    except (BadSignature, SignatureExpired):
        return None

    now_iso = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        """
        SELECT s.session_id, s.csrf_token, u.id as user_id, u.username, u.role, u.is_active
        FROM user_sessions s
        JOIN users u ON s.user_id = u.id
        WHERE s.session_id = ? AND s.expires_at > ? AND u.is_active = 1
        """,
        (session_id, now_iso),
    )
    row = cursor.fetchone()
    if not row:
        return None

    return {
        "session_id": row["session_id"],
        "csrf_token": row["csrf_token"],
        "user_id": row["user_id"],
        "username": row["username"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
    }


def destroy_session(conn: sqlite3.Connection, session_id: str) -> None:
    """Invalidate session in database store."""
    conn.execute("DELETE FROM user_sessions WHERE session_id = ?", (session_id,))
    conn.commit()


def generate_csrf_token(session_id: str, secret_key: str) -> str:
    """Generate HMAC-SHA256 CSRF token tied to the session ID."""
    key = secret_key.encode("utf-8")
    msg = f"csrf:{session_id}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_csrf_token(token: str, session_id: str, secret_key: str) -> bool:
    """Constant-time verification of CSRF token against session ID."""
    if not token or not session_id:
        return False
    expected = generate_csrf_token(session_id, secret_key)
    return hmac.compare_digest(token, expected)
