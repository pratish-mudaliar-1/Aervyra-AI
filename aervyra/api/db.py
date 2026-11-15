"""
aervyra/api/db.py
-----------------
SQLite database initialization and connection management for the Aervyra backend.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

_BACKEND_DDL = """
-- Users table
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT UNIQUE NOT NULL,
    password_hash   TEXT NOT NULL,
    role            TEXT NOT NULL CHECK(role IN ('viewer', 'operator', 'engineer', 'admin')),
    is_active       INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    last_login      TEXT,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT
);

-- User sessions table
CREATE TABLE IF NOT EXISTS user_sessions (
    session_id      TEXT PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    created_at      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    csrf_token      TEXT NOT NULL
);

-- Append-only audit log
CREATE TABLE IF NOT EXISTS audit_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT NOT NULL,
    user_id         INTEGER,
    username        TEXT NOT NULL,
    role            TEXT NOT NULL,
    action          TEXT NOT NULL,
    target          TEXT NOT NULL,
    details_json    TEXT NOT NULL,
    source_context  TEXT NOT NULL CHECK(source_context IN ('simulator', 'hardware', 'none')),
    ip              TEXT,
    success         INTEGER NOT NULL
);

-- Audit log append-only triggers
CREATE TRIGGER IF NOT EXISTS audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(FAIL, 'audit_log is append-only: UPDATE prohibited');
END;

CREATE TRIGGER IF NOT EXISTS audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(FAIL, 'audit_log is append-only: DELETE prohibited');
END;

-- Import batches
CREATE TABLE IF NOT EXISTS import_batches (
    batch_id        TEXT PRIMARY KEY,
    uploader        TEXT NOT NULL,
    uploaded_at     TEXT NOT NULL,
    file_name       TEXT NOT NULL,
    file_sha256     TEXT NOT NULL,
    total_rows      INTEGER NOT NULL,
    accepted_rows   INTEGER NOT NULL,
    rejected_rows   INTEGER NOT NULL,
    source          TEXT NOT NULL CHECK(source IN ('simulator', 'hardware')),
    is_active       INTEGER NOT NULL DEFAULT 1,
    raw_file_path   TEXT NOT NULL
);

-- Validated import rows
CREATE TABLE IF NOT EXISTS import_rows (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id        TEXT NOT NULL REFERENCES import_batches(batch_id),
    row_index       INTEGER NOT NULL,
    ts              TEXT NOT NULL,
    seq             INTEGER,
    temp_c          REAL,
    humidity_pct    REAL,
    bus_v           REAL,
    current_a       REAL,
    power_w         REAL,
    ambient_c       REAL,
    sensor_id       TEXT,
    source          TEXT NOT NULL
);

-- Retained rejected rows with validation reasons
CREATE TABLE IF NOT EXISTS rejected_rows (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id           TEXT NOT NULL REFERENCES import_batches(batch_id),
    row_index          INTEGER NOT NULL,
    raw_csv_line       TEXT NOT NULL,
    rejection_reasons  TEXT NOT NULL
);

-- Versioned grey-box model fits
CREATE TABLE IF NOT EXISTS model_versions (
    version_id      TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    created_by      TEXT NOT NULL,
    dataset_id      TEXT NOT NULL,
    r_hat           REAL NOT NULL,
    c_hat           REAL NOT NULL,
    q_int_hat       REAL NOT NULL,
    cv_rmse_pct     REAL NOT NULL,
    nmbe_pct        REAL NOT NULL,
    rmse_c          REAL NOT NULL,
    is_active       INTEGER NOT NULL DEFAULT 0
);

-- Dynamic system flags
CREATE TABLE IF NOT EXISTS system_flags (
    flag_key        TEXT PRIMARY KEY,
    flag_value      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    updated_by      TEXT NOT NULL
);

-- Single-use experiment confirmation tokens
CREATE TABLE IF NOT EXISTS experiment_tokens (
    token           TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    created_by      TEXT NOT NULL,
    used            INTEGER NOT NULL DEFAULT 0
);

-- Readings v2 table for Peltier bench telemetry (R1/R2)
CREATE TABLE IF NOT EXISTS readings_v2 (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           TEXT NOT NULL,
    segment_id          TEXT NOT NULL,
    source              TEXT NOT NULL CHECK(source IN ('hardware', 'simulator')),
    ts                  TEXT NOT NULL,
    ts_host_request     TEXT NOT NULL,
    ts_host_response    TEXT NOT NULL,
    poll_latency_ms     REAL NOT NULL,
    up                  INTEGER NOT NULL,
    t_cold              REAL,
    t_hot               REAL,
    t_amb               REAL,
    rh                  REAL,
    rh_age_s            REAL,
    v                   REAL,
    i                   REAL,
    p                   REAL,
    wh                  REAL,
    wh_delta_corrected  REAL,
    duty                INTEGER,
    mode                INTEGER,
    on_flag             INTEGER,
    fault               INTEGER,
    fault_name          TEXT,
    rpm                 INTEGER,
    delta_t             REAL,
    cost_rs             REAL,
    valid_t_cold        INTEGER,
    valid_t_hot         INTEGER,
    valid_t_amb         INTEGER,
    valid_rh            INTEGER,
    valid_v             INTEGER,
    valid_i             INTEGER,
    valid_p             INTEGER,
    valid_fault         INTEGER,
    valid_up            INTEGER,
    is_stale            INTEGER NOT NULL DEFAULT 0,
    rejection_reasons   TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_readings_v2_device_ts ON readings_v2 (device_id, ts);
CREATE INDEX IF NOT EXISTS idx_readings_v2_segment ON readings_v2 (segment_id);
"""


def get_db_connection(
    db_path: Path | str = "data/aervyra.db",
    read_only: bool = False,
) -> sqlite3.Connection:
    """
    Establish a connection to the SQLite database.
    If read_only=True, opens via URI mode=ro to prevent accidental writes.
    """
    path = Path(db_path).resolve()
    if not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)

    if read_only:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, check_same_thread=False)
    else:
        conn = sqlite3.connect(str(path), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")

    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path | str = "data/aervyra.db") -> None:
    """Initialize database tables, triggers, and indices."""
    conn = get_db_connection(db_path, read_only=False)
    try:
        conn.executescript(_BACKEND_DDL)
        conn.commit()
    finally:
        conn.close()
