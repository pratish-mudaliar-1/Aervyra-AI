#!/usr/bin/env python3
"""
aervyra/api/create_admin.py
---------------------------
Interactive CLI to create the initial administrator account.
Prompts for password securely without echoing to terminal.

Usage:
    python -m aervyra.api.create_admin [--username admin] [--db-path data/aervyra.db]
"""

from __future__ import annotations

import argparse
import getpass
import sys
from datetime import datetime, timezone
from pathlib import Path

from aervyra.api.auth import Role, hash_password
from aervyra.api.config import load_api_config
from aervyra.api.db import get_db_connection, init_db


def main() -> int:
    parser = argparse.ArgumentParser(description="Create Aervyra Initial Admin Account")
    parser.add_argument("--username", type=str, default="admin", help="Admin username (default: admin)")
    parser.add_argument("--db-path", type=str, default="data/aervyra.db", help="SQLite database path")
    args = parser.parse_args()

    cfg = load_api_config()
    db_path = Path(args.db_path)
    init_db(db_path)
    conn = get_db_connection(db_path)

    # Check if admin already exists
    cur = conn.execute("SELECT id FROM users WHERE username = ?", (args.username,))
    if cur.fetchone():
        print(f"[ERROR] User '{args.username}' already exists.")
        conn.close()
        return 1

    print("==================================================")
    print("      AERVYRA INITIAL ADMIN INITIALIZATION")
    print("==================================================")
    print(f"Username: {args.username}")
    print(f"Minimum password length: {cfg.min_password_length}\n")

    try:
        pw1 = getpass.getpass("Enter administrator password: ")
        if len(pw1) < cfg.min_password_length:
            print(f"[ERROR] Password must be at least {cfg.min_password_length} characters long.")
            return 1

        pw2 = getpass.getpass("Confirm administrator password: ")
        if pw1 != pw2:
            print("[ERROR] Passwords do not match.")
            return 1
    except (KeyboardInterrupt, EOFError):
        print("\n[ABORTED] Operation cancelled by user.")
        return 1

    pw_hash = hash_password(pw1)
    now = datetime.now(timezone.utc).isoformat()

    conn.execute(
        """
        INSERT INTO users (username, password_hash, role, is_active, created_at)
        VALUES (?, ?, ?, 1, ?)
        """,
        (args.username, pw_hash, Role.ADMIN.value, now),
    )
    conn.commit()
    conn.close()

    print(f"\n[SUCCESS] Administrator '{args.username}' created successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
