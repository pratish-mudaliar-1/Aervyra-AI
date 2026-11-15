import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from aervyra.api.auth import hash_password

src_path = Path("data/demo.db")
dst_path = Path("data/aervyra.db")

src_conn = sqlite3.connect(src_path)
dst_conn = sqlite3.connect(dst_path)

cur = src_conn.cursor()
cur.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='steps'")
create_sql = cur.fetchone()[0]
if "CREATE TABLE IF NOT EXISTS" not in create_sql:
    create_sql = create_sql.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS")
dst_conn.execute(create_sql)

cur.execute("SELECT * FROM steps")
rows = cur.fetchall()
col_count = len(rows[0])
placeholders = ','.join(['?'] * col_count)
dst_conn.executemany(f"INSERT INTO steps VALUES ({placeholders})", rows)
dst_conn.commit()

now = datetime.now(timezone.utc).isoformat()
cur2 = dst_conn.cursor()
cur2.execute("SELECT id FROM users WHERE username='admin'")
if not cur2.fetchone():
    cur2.execute(
        "INSERT INTO users (username, password_hash, role, is_active, created_at) VALUES ('admin', ?, 'admin', 1, ?)",
        (hash_password("AdminSecure123!"), now)
    )
    dst_conn.commit()
    print("Created admin user: admin / AdminSecure123!")

cur2.execute(
    "INSERT OR REPLACE INTO system_flags (flag_key, flag_value, updated_at, updated_by) VALUES ('guest_viewer_enabled', 'true', ?, 'system')",
    (now,)
)
dst_conn.commit()

src_conn.close()
dst_conn.close()
print(f"Successfully seeded data/aervyra.db with {len(rows)} steps from demo.db.")
