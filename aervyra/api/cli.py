#!/usr/bin/env python3
"""
aervyra/api/cli.py
------------------
Administrative CLI tools:
  - reset password
  - deactivate user

Usage:
    python -m aervyra.api.cli reset-password --username john
    python -m aervyra.api.cli deactivate --username john
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from aervyra.api.auth import hash_password
from aervyra.api.config import load_api_config
from aervyra.api.db import get_db_connection


def reset_password(username: str, db_path: str = "data/aervyra.db") -> int:
    cfg = load_api_config()
    conn = get_db_connection(db_path)
    cur = conn.execute("SELECT id FROM users WHERE username = ?", (username,))
    row = cur.fetchone()
    if not row:
        print(f"[ERROR] User '{username}' not found.")
        conn.close()
        return 1

    try:
        pw1 = getpass.getpass(f"Enter new password for '{username}': ")
        if len(pw1) < cfg.min_password_length:
            print(f"[ERROR] Password must be at least {cfg.min_password_length} characters long.")
            return 1
        pw2 = getpass.getpass("Confirm new password: ")
        if pw1 != pw2:
            print("[ERROR] Passwords do not match.")
            return 1
    except (KeyboardInterrupt, EOFError):
        print("\n[ABORTED] Operation cancelled.")
        return 1

    pw_hash = hash_password(pw1)
    conn.execute(
        """
        UPDATE users
        SET password_hash = ?, failed_attempts = 0, locked_until = NULL
        WHERE id = ?
        """,
        (pw_hash, row["id"]),
    )
    # Revoke active sessions
    conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (row["id"],))
    conn.commit()
    conn.close()

    print(f"[SUCCESS] Password for '{username}' updated and sessions revoked.")
    return 0


def deactivate_user(username: str, db_path: str = "data/aervyra.db") -> int:
    conn = get_db_connection(db_path)
    cur = conn.execute("SELECT id, role, is_active FROM users WHERE username = ?", (username,))
    row = cur.fetchone()
    if not row:
        print(f"[ERROR] User '{username}' not found.")
        conn.close()
        return 1

    if row["role"] == "admin" and row["is_active"]:
        c = conn.execute("SELECT COUNT(*) as count FROM users WHERE role = 'admin' AND is_active = 1")
        if c.fetchone()["count"] <= 1:
            print("[ERROR] Cannot deactivate the last active administrator.")
            conn.close()
            return 1

    conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (row["id"],))
    conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (row["id"],))
    conn.commit()
    conn.close()

    print(f"[SUCCESS] User '{username}' has been deactivated.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Aervyra Administrative CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # reset-password
    p_reset = subparsers.add_parser("reset-password", help="Reset a user password")
    p_reset.add_argument("--username", required=True, help="Target username")
    p_reset.add_argument("--db-path", default="data/aervyra.db", help="SQLite database path")

    # deactivate
    p_deact = subparsers.add_parser("deactivate", help="Deactivate a user account")
    p_deact.add_argument("--username", required=True, help="Target username")
    p_deact.add_argument("--db-path", default="data/aervyra.db", help="SQLite database path")

    args = parser.parse_args()

    if args.command == "reset-password":
        return reset_password(args.username, args.db_path)
    elif args.command == "deactivate":
        return deactivate_user(args.username, args.db_path)
    return 1


if __name__ == "__main__":
    sys.exit(main())
