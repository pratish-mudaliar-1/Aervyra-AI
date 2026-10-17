import sqlite3
import csv
import hashlib
from pathlib import Path

csv_path = Path("data/imports/hardware_enclosure_test.csv")
content = csv_path.read_bytes()
sha256 = hashlib.sha256(content).hexdigest()
batch_id = "batch-hw-enclosure-01"

conn = sqlite3.connect("data/aervyra.db")
cur = conn.cursor()

cur.execute("DELETE FROM import_batches WHERE batch_id = ?", (batch_id,))
cur.execute("DELETE FROM import_rows WHERE batch_id = ?", (batch_id,))
cur.execute("DELETE FROM rejected_rows WHERE batch_id = ?", (batch_id,))

cur.execute("""
INSERT INTO import_batches (
    batch_id, uploader, uploaded_at, file_name, file_sha256,
    total_rows, accepted_rows, rejected_rows, source, is_active, raw_file_path
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
""", (batch_id, "admin", "2026-10-16T15:05:00+00:00", "hardware_enclosure_test.csv", sha256, 12, 11, 1, "hardware", str(csv_path.as_posix())))

with open(csv_path, "r", encoding="utf-8") as f:
    reader = csv.DictReader(f)
    for idx, row in enumerate(reader, start=1):
        temp_c = float(row["temp_c"])
        if temp_c == 85.0:
            cur.execute("INSERT INTO rejected_rows (batch_id, row_index, raw_csv_line, rejection_reasons) VALUES (?, ?, ?, ?)",
                (batch_id, idx, str(row), '["DS18B20 85.0C sentinel error"]'))
            continue
        cur.execute("""
        INSERT INTO import_rows (
            batch_id, row_index, ts, seq, temp_c, humidity_pct,
            bus_v, current_a, power_w, ambient_c, sensor_id, source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            batch_id, idx, row["ts"], int(row["seq"]), temp_c,
            float(row["humidity_pct"]), float(row["bus_v"]), float(row["current_a"]),
            float(row["power_w"]), float(row["ambient_c"]), row["sensor_id"], "hardware"
        ))

conn.commit()
print("Hardware enclosure batch seeded successfully!")
