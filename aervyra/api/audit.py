"""
aervyra/api/audit.py
--------------------
Append-only audit log recorder.
Sanitizes details to ensure passwords, tokens, and secrets are NEVER recorded.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

_SENSITIVE_KEYS = {
    "password", "password_hash", "token", "csrf_token",
    "secret", "secret_key", "authorization", "cookie", "session_id",
}


def sanitize_details(details: dict[str, Any]) -> dict[str, Any]:
    """Recursively redact any sensitive fields from details dictionary."""
    clean: dict[str, Any] = {}
    for k, v in details.items():
        if any(sens in k.lower() for sens in _SENSITIVE_KEYS):
            clean[k] = "[REDACTED]"
        elif isinstance(v, dict):
            clean[k] = sanitize_details(v)
        elif isinstance(v, list):
            clean[k] = [
                sanitize_details(item) if isinstance(item, dict) else item
                for item in v
            ]
        else:
            clean[k] = v
    return clean


def record_audit_entry(
    conn: sqlite3.Connection,
    action: str,
    target: str,
    details: Optional[dict[str, Any]] = None,
    user: Optional[dict[str, Any]] = None,
    source_context: str = "none",
    ip: Optional[str] = None,
    success: bool = True,
) -> None:
    """
    Insert an immutable entry into the audit_log table.
    Enforces SQLite append-only trigger protection.
    """
    now = datetime.now(timezone.utc).isoformat()
    clean_details = sanitize_details(details or {})
    details_json = json.dumps(clean_details, sort_keys=True)

    user_id = user.get("user_id") if user else None
    username = user.get("username", "anonymous") if user else "anonymous"
    role = user.get("role", "none") if user else "none"

    if source_context not in ("simulator", "hardware", "none"):
        source_context = "none"

    try:
        conn.execute(
            """
            INSERT INTO audit_log (
                ts, user_id, username, role, action, target,
                details_json, source_context, ip, success
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                user_id,
                username,
                role,
                action,
                target,
                details_json,
                source_context,
                ip,
                int(success),
            ),
        )
        conn.commit()
    except Exception as exc:
        logger.error("Failed to write audit log entry: %s", exc)
