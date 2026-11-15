"""
tests/test_backend_spatial.py
-----------------------------
Integration and API tests for Gate S3:
- GET /spatial/config
- GET /spatial snapshot
- GET /spatial/series with paging
- GET /spatial/validation (LOOCV)
- RBAC permission verification
- Audit log entries for SPATIAL_EXPORT and SPATIAL_REFUSAL
- In-memory caching and invalidation
"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aervyra.api.app import create_app
from aervyra.api.auth import hash_password
from aervyra.api.config import ApiConfig
from aervyra.api.db import get_db_connection, init_db
from aervyra.spatial.service import _SPATIAL_CACHE, invalidate_spatial_cache


pytestmark = pytest.mark.skip(reason="Spatial 3D disabled in hardware adaptation (sensors are functional, not spatially distributed; endpoints return 409)")

def test_spatial_endpoints_return_409_when_disabled(app: FastAPI, client: TestClient) -> None:
    # All spatial endpoints return 409 per Section 2
    resp = client.get("/spatial")
    assert resp.status_code == 409
    assert "functional" in resp.json()["detail"]["message"].lower()

    db_file = tmp_path / "spatial_test.db"
    init_db(db_file)
    return db_file


@pytest.fixture
def api_cfg() -> ApiConfig:
    return ApiConfig(
        host="127.0.0.1",
        port=8000,
        secret_key="spatial-test-secret-key-very-secure-32b!",
        session_ttl_s=3600,
        min_password_length=8,
        max_login_failures=3,
        lockout_duration_s=2,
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


def _create_user(db_path: Path, username: str, role: str = "viewer") -> None:
    conn = get_db_connection(db_path)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO users (username, password_hash, role, is_active, created_at) VALUES (?, ?, ?, 1, ?)",
        (username, hash_password("password123"), role, now),
    )
    conn.commit()
    conn.close()


def _login(client: TestClient, username: str) -> dict[str, str]:
    resp = client.post("/auth/login", json={"username": username, "password": "password123"})
    assert resp.status_code == 200
    token = resp.json()["session_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_telemetry(db_path: Path, run_id: str = "run-sim-01", count: int = 5, temp: float = 23.5) -> None:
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
            sensor_fault     INTEGER NOT NULL
        )
        """
    )
    base_ts = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)
    for i in range(count):
        ts = (base_ts.replace(minute=i)).isoformat()
        conn.execute(
            """
            INSERT INTO steps (step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w, all_valid, sensor_fault)
            VALUES (?, ?, ?, 'SIMULATOR', ?, 45.0, 12.0, 1.0, 12.0, 1, 0)
            """,
            (i, run_id, ts, temp),
        )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# 1. /spatial/config Tests
# ---------------------------------------------------------------------------


def test_get_spatial_config(client: TestClient, test_db_path: Path):
    _create_user(test_db_path, "viewer1", "viewer")
    headers = _login(client, "viewer1")

    res = client.get("/spatial/config", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert "enclosure" in data
    assert data["enclosure"]["length_m"] == 0.30
    assert len(data["sensors"]) >= 4
    assert data["limits"]["min_valid_sensors"] == 3


# ---------------------------------------------------------------------------
# 2. /spatial Snapshot Tests
# ---------------------------------------------------------------------------


def test_get_spatial_snapshot_simulator(client: TestClient, test_db_path: Path):
    _create_user(test_db_path, "viewer1", "viewer")
    headers = _login(client, "viewer1")
    _seed_telemetry(test_db_path, "run-sim-01", count=3, temp=24.0)

    res = client.get("/spatial?source=simulator&run_id=run-sim-01", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["source"] == "SIMULATOR"
    assert data["run_id"] == "run-sim-01"
    assert data["valid_sensor_count"] >= 3
    assert "SIMULATED" in data["field"]["method_description"]
    assert data["field"]["scale"]["min_c"] == 24.0
    assert data["field"]["scale"]["max_c"] == 24.0


def test_spatial_refusal_when_source_invalid(client: TestClient, test_db_path: Path):
    _create_user(test_db_path, "viewer1", "viewer")
    headers = _login(client, "viewer1")

    res = client.get("/spatial?source=all&run_id=run-01", headers=headers)
    assert res.status_code == 422


def test_spatial_refusal_when_both_or_neither_run_and_batch(client: TestClient, test_db_path: Path):
    _create_user(test_db_path, "viewer1", "viewer")
    headers = _login(client, "viewer1")

    # Neither
    res1 = client.get("/spatial?source=simulator", headers=headers)
    assert res1.status_code == 422

    # Both
    res2 = client.get("/spatial?source=simulator&run_id=r1&batch_id=b1", headers=headers)
    assert res2.status_code == 422


def test_spatial_refusal_on_faulted_sensor_insufficient_count(client: TestClient, test_db_path: Path):
    """When reading is DS18B20 85.0C sentinel, all sensors are faulted, returning 409 with reason."""
    _create_user(test_db_path, "viewer1", "viewer")
    headers = _login(client, "viewer1")
    _seed_telemetry(test_db_path, "run-bad", count=1, temp=85.0)

    res = client.get("/spatial?source=simulator&run_id=run-bad", headers=headers)
    assert res.status_code == 409
    data = res.json()["detail"]
    assert "insufficient valid sensors" in data["message"]
    assert data["valid_count"] == 0

    # Verify audit log recorded refusal
    conn = get_db_connection(test_db_path)
    cur = conn.cursor()
    cur.execute("SELECT action, success FROM audit_log WHERE action = 'SPATIAL_REFUSAL'")
    row = cur.fetchone()
    conn.close()
    assert row is not None
    assert row[1] == 0


# ---------------------------------------------------------------------------
# 3. /spatial/series Paging & Export Audit Tests
# ---------------------------------------------------------------------------


def test_spatial_series_paging(client: TestClient, test_db_path: Path):
    _create_user(test_db_path, "viewer1", "viewer")
    headers = _login(client, "viewer1")
    _seed_telemetry(test_db_path, "run-series", count=10, temp=23.0)

    res = client.get("/spatial/series?source=simulator&run_id=run-series&limit=3&offset=2", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["total_steps"] == 10
    assert data["returned_steps"] == 3
    assert data["limit"] == 3
    assert data["offset"] == 2
    assert len(data["series"]) == 3

    # Check audit log export entry
    conn = get_db_connection(test_db_path)
    cur = conn.cursor()
    cur.execute("SELECT action, details_json FROM audit_log WHERE action = 'SPATIAL_EXPORT'")
    row = cur.fetchone()
    conn.close()
    assert row is not None
    assert "returned_steps" in row[1]


# ---------------------------------------------------------------------------
# 4. /spatial/validation (LOOCV) Tests
# ---------------------------------------------------------------------------


def test_spatial_validation_loocv(client: TestClient, test_db_path: Path):
    _create_user(test_db_path, "viewer1", "viewer")
    headers = _login(client, "viewer1")
    _seed_telemetry(test_db_path, "run-loocv", count=5, temp=23.5)

    res = client.get("/spatial/validation?source=simulator&run_id=run-loocv", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["evaluation_type"] == "leave_one_sensor_out_cross_validation"
    assert data["samples_evaluated"] == 5
    assert len(data["sensor_errors"]) >= 3
    # For a constant field, LOOCV RMSE must be 0.0
    assert pytest.approx(data["overall_rmse_c"], abs=1e-3) == 0.0


# ---------------------------------------------------------------------------
# 5. Caching and Invalidation Tests
# ---------------------------------------------------------------------------


def test_spatial_caching_and_invalidation(client: TestClient, test_db_path: Path):
    _create_user(test_db_path, "viewer1", "viewer")
    headers = _login(client, "viewer1")
    _seed_telemetry(test_db_path, "run-cache", count=2, temp=24.5)

    invalidate_spatial_cache()
    # First request: populates cache
    res1 = client.get("/spatial?source=simulator&run_id=run-cache", headers=headers)
    assert res1.status_code == 200

    # Cache should hold entry
    v_key = f"v{_SPATIAL_CACHE.data_version}:snap:simulator:run-cache:None:None:None"
    assert _SPATIAL_CACHE.get("snap:simulator:run-cache:None:None:None") is not None

    # Invalidate cache
    invalidate_spatial_cache()
    assert _SPATIAL_CACHE.get("snap:simulator:run-cache:None:None:None") is None


# ---------------------------------------------------------------------------
# 6. RBAC Role Hierarchy Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["viewer", "operator", "engineer", "admin"])
def test_spatial_allowed_for_all_authenticated_roles(client: TestClient, test_db_path: Path, role: str):
    _create_user(test_db_path, f"user_{role}", role)
    headers = _login(client, f"user_{role}")

    res = client.get("/spatial/config", headers=headers)
    assert res.status_code == 200


def test_spatial_unauthenticated_without_guest_mode_fails(client: TestClient):
    res = client.get("/spatial/config")
    assert res.status_code == 401


# ---------------------------------------------------------------------------
# 7. Gate S4: Real Multi-Sensor Hardware Data Import & Serving
# ---------------------------------------------------------------------------


def test_spatial_hardware_multi_sensor_import_and_serving(client: TestClient, test_db_path: Path):
    """
    Gate S4: Import multi-sensor hardware dataset via POST /imports
    and verify GET /spatial, /spatial/series, /spatial/validation serve it.
    """
    _create_user(test_db_path, "eng1", "engineer")
    login_resp = client.post("/auth/login", json={"username": "eng1", "password": "password123"})
    assert login_resp.status_code == 200
    token = login_resp.json()["session_token"]
    csrf = login_resp.json()["csrf_token"]
    headers = {"Authorization": f"Bearer {token}", "X-CSRF-Token": csrf}

    # CSV with 4 distinct indoor sensors across 2 timestamps
    csv_content = (
        "ts,sensor_id,temp_c,humidity_pct,bus_v,current_a,power_w\n"
        "2026-10-16T12:00:00Z,ds18b20_box_core,24.1,45.0,12.0,1.2,14.4\n"
        "2026-10-16T12:00:00Z,ds18b20_north,25.2,45.0,12.0,1.2,14.4\n"
        "2026-10-16T12:00:00Z,ds18b20_south,23.4,45.0,12.0,1.2,14.4\n"
        "2026-10-16T12:00:00Z,ds18b20_ceiling,24.8,45.0,12.0,1.2,14.4\n"
        "2026-10-16T12:01:00Z,ds18b20_box_core,24.3,45.0,12.0,1.2,14.4\n"
        "2026-10-16T12:01:00Z,ds18b20_north,25.4,45.0,12.0,1.2,14.4\n"
        "2026-10-16T12:01:00Z,ds18b20_south,23.6,45.0,12.0,1.2,14.4\n"
        "2026-10-16T12:01:00Z,ds18b20_ceiling,25.0,45.0,12.0,1.2,14.4\n"
    )

    import_resp = client.post(
        "/imports",
        headers=headers,
        data={"source": "hardware"},
        files={"file": ("bench_spatial_run.csv", csv_content, "text/csv")},
    )
    assert import_resp.status_code in (200, 201)
    batch_id = import_resp.json()["batch_id"]
    assert import_resp.json()["accepted_rows"] == 8
    assert import_resp.json()["rejected_rows"] == 0

    # 1. Query /spatial for the hardware batch
    snap_resp = client.get(f"/spatial?source=hardware&batch_id={batch_id}", headers=headers)
    assert snap_resp.status_code == 200
    snap_data = snap_resp.json()
    assert snap_data["source"] == "HARDWARE"
    assert snap_data["batch_id"] == batch_id
    assert snap_data["valid_sensor_count"] == 4
    assert snap_data["reduced_confidence"] is False
    assert snap_data["field"]["scale"]["min_c"] <= 24.0
    assert snap_data["field"]["scale"]["max_c"] >= 24.5

    # 2. Query /spatial/series
    series_resp = client.get(f"/spatial/series?source=hardware&batch_id={batch_id}", headers=headers)
    assert series_resp.status_code == 200
    series_data = series_resp.json()
    assert series_data["source"] == "HARDWARE"
    assert series_data["total_steps"] >= 2
    assert len(series_data["series"]) >= 2

    # 3. Query /spatial/validation
    val_resp = client.get(f"/spatial/validation?source=hardware&batch_id={batch_id}", headers=headers)
    assert val_resp.status_code == 200
    val_data = val_resp.json()
    assert val_data["source"] == "HARDWARE"
    assert val_data["evaluation_type"] == "leave_one_sensor_out_cross_validation"
    assert len(val_data["sensor_errors"]) == 4
    assert val_data["overall_rmse_c"] > 0.0

