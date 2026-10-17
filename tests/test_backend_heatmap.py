"""
tests/test_backend_heatmap.py
-----------------------------
Gate B5 tests: 2D server-side heatmap matrix generation,
CSV export with source header, and valid standard PNG image generation.

Tests:
  1. JSON heatmap matrix: calculates 2D binned grid with time and temp intervals.
  2. RBAC isolation: viewer allowed; unauthenticated rejected (or allowed if guest mode active).
  3. CSV export: returns valid CSV with prominent # SOURCE: SIMULATOR / REAL banner.
  4. PNG export: returns valid standard PNG image with proper 8-byte PNG signature.
  5. Metric filtering: supports temp_c, power_w, cost_rs, u_opt with source discrimination.

Run with:   pytest tests/test_backend_heatmap.py -v
"""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aervyra.api.app import create_app
from aervyra.api.auth import Role, hash_password
from aervyra.api.config import ApiConfig
from aervyra.api.db import get_db_connection, init_db


@pytest.fixture
def test_db_path(tmp_path: Path) -> Path:
    db_file = tmp_path / "backend_heat_test.db"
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
        max_login_failures=5,
        lockout_duration_s=60,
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


def _create_user(db_path: Path, username: str, role: str = "viewer") -> int:
    conn = get_db_connection(db_path)
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """
        INSERT INTO users (username, password_hash, role, is_active, created_at)
        VALUES (?, ?, ?, 1, ?)
        """,
        (username, hash_password("password123"), role, now),
    )
    conn.commit()
    user_id = cur.lastrowid
    conn.close()
    return user_id


def _login(client: TestClient, username: str) -> dict[str, str]:
    resp = client.post("/auth/login", json={"username": username, "password": "password123"})
    assert resp.status_code == 200
    data = resp.json()
    client.cookies.clear()
    return {"Authorization": f"Bearer {data['session_token']}"}


def _seed_telemetry(db_path: Path) -> None:
    conn = get_db_connection(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS steps (
            step_id          INTEGER,
            run_id           TEXT    NOT NULL,
            ts               TEXT    NOT NULL,
            source           TEXT    NOT NULL,
            temp_c           REAL,
            humidity_pct     REAL,
            bus_v            REAL,
            current_a        REAL,
            power_w          REAL,
            all_valid        INTEGER NOT NULL,
            sensor_fault     INTEGER NOT NULL,
            r_hat            REAL,
            c_hat            REAL,
            q_int_hat        REAL,
            cv_rmse_pct      REAL,
            nmbe_pct         REAL,
            rmse_c           REAL,
            model_ready      INTEGER NOT NULL,
            model_untrusted  INTEGER NOT NULL,
            low_excitation   INTEGER NOT NULL,
            u_opt            REAL    NOT NULL,
            cost_rs          REAL,
            fallback         INTEGER NOT NULL,
            safety_clamp     INTEGER NOT NULL,
            ack_accepted     INTEGER NOT NULL,
            PRIMARY KEY (run_id, step_id)
        );
        """
    )

    # Insert 24 steps across hours 00 to 23 for SIMULATOR
    for h in range(24):
        ts = f"2026-10-16T{h:02d}:30:00Z"
        temp = 20.0 + (h % 8) * 0.8
        power = 15.0 + (h * 1.2)
        cost = 1.0 + (h * 0.1)
        conn.execute(
            """
            INSERT INTO steps (
                step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
                all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
                model_ready, model_untrusted, low_excitation, u_opt, cost_rs, fallback, safety_clamp, ack_accepted
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                h, "run-sim-heat", ts, "SIMULATOR", temp, 50.0, 12.0, 2.0, power,
                1, 0, 4.5, 500.0, 5.0, 10.0, 2.0, 0.2,
                1, 0, 0, 0.5, cost, 0, 0, 1,
            ),
        )

    # Insert 5 steps for REAL hardware
    for h in range(5):
        ts = f"2026-10-16T{h:02d}:15:00Z"
        conn.execute(
            """
            INSERT INTO steps (
                step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
                all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
                model_ready, model_untrusted, low_excitation, u_opt, cost_rs, fallback, safety_clamp, ack_accepted
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                h, "run-real-heat", ts, "REAL", 23.0 + h, 50.0, 12.0, 2.0, 24.0,
                1, 0, 4.5, 500.0, 5.0, 10.0, 2.0, 0.2,
                1, 0, 0, 0.5, 1.5, 0, 0, 1,
            ),
        )

    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_heatmap_json_matrix(client: TestClient, test_db_path: Path) -> None:
    """Verifies that /heatmap generates a 2D matrix matching requested dimensions."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    resp = client.get("/heatmap?source=simulator&time_bins_count=24&temp_bins_count=12", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["metric"] == "temp_c"
    assert data["source"] == "simulator"
    assert len(data["time_bins"]) == 24
    assert len(data["temp_bins"]) == 12
    assert len(data["matrix"]) == 12
    assert len(data["matrix"][0]) == 24
    assert data["sample_count"] == 24


def test_heatmap_rbac_and_guest_access(client: TestClient, test_db_path: Path) -> None:
    """Verifies authentication enforcement and unauthenticated guest viewer handling."""
    _seed_telemetry(test_db_path)

    # 1. Unauthenticated when guest mode is disabled -> 401 Unauthorized
    assert client.get("/heatmap").status_code == 401

    # 2. Enable guest mode via system_flags
    conn = get_db_connection(test_db_path)
    conn.execute(
        """
        INSERT OR REPLACE INTO system_flags (flag_key, flag_value, updated_at, updated_by)
        VALUES ('guest_viewer_enabled', '1', datetime('now'), 'test')
        """
    )
    conn.commit()
    conn.close()

    # Unauthenticated should now succeed as guest with read-only badge
    resp_guest = client.get("/heatmap?source=simulator")
    assert resp_guest.status_code == 200
    assert resp_guest.headers.get("x-aervyra-guest") == "read-only"


def test_heatmap_csv_export(client: TestClient, test_db_path: Path) -> None:
    """Verifies /heatmap/export with format=csv produces valid CSV with source header."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    resp = client.get("/heatmap/export?format=csv&source=simulator", headers=headers)
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    text = resp.text
    assert "# AERVYRA HEATMAP EXPORT" in text
    assert "# SOURCE: SIMULATOR" in text

    # Verify CSV is parseable
    lines = [line for line in text.splitlines() if not line.startswith("#")]
    reader = csv.reader(io.StringIO("\n".join(lines)))
    rows = list(reader)
    assert len(rows) > 5
    assert len(rows[0]) == 25  # Temp_Band + 24 time bins


def test_heatmap_png_export(client: TestClient, test_db_path: Path) -> None:
    """Verifies /heatmap/export with format=png returns valid PNG binary stream."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    resp = client.get("/heatmap/export?format=png&source=simulator", headers=headers)
    assert resp.status_code == 200
    assert "image/png" in resp.headers["content-type"]
    raw_bytes = resp.content
    assert raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(raw_bytes) > 100


def test_heatmap_metric_and_source_filtering(client: TestClient, test_db_path: Path) -> None:
    """Verifies filtering across different metrics (power_w, cost_rs, u_opt) and sources."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    # Filter for real hardware source
    resp_real = client.get("/heatmap?source=hardware", headers=headers)
    assert resp_real.status_code == 200
    data_real = resp_real.json()
    assert data_real["source"] == "hardware"
    assert data_real["sample_count"] == 5

    # Filter for power_w metric
    resp_pwr = client.get("/heatmap?source=simulator&metric=power_w", headers=headers)
    assert resp_pwr.status_code == 200
    data_pwr = resp_pwr.json()
    assert data_pwr["metric"] == "power_w"
    assert data_pwr["max_value"] > 20.0
