#!/usr/bin/env python3
"""Initialize data/aervyra.db and ensure the admin user exists."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from aervyra.api.auth import hash_password
from aervyra.api.db import get_db_connection, init_db


def main() -> None:
    db_path = Path("data/aervyra.db")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(str(db_path))

    conn = get_db_connection(str(db_path))
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE username='admin'")
    if not cur.fetchone():
        now = datetime.now(timezone.utc).isoformat()
        cur.execute(
            "INSERT INTO users (username, password_hash, role, is_active, created_at) VALUES (?, ?, 'admin', 1, ?)",
            ("admin", hash_password("AdminSecure123!"), now),
        )
        conn.commit()
        print("Created admin user (admin / AdminSecure123!)")
    else:
        print("Admin user already exists.")
    conn.close()


if __name__ == "__main__":
    main()
