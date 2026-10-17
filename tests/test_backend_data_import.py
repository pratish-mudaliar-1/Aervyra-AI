"""
tests/test_backend_data_import.py
---------------------------------
Gate B4 tests: Sensor data import engine, Validator integration,
immutable batch storage, rejected-row retention, and deactivation permissions.

Tests:
  1. Valid upload: engineer uploads clean CSV; verified sha256 and import_rows.
  2. Rejected-row retention: bad rows (DS18B20 85C sentinel, negative humidity, corrupt text)
     are preserved in rejected_rows with exact validation reasons.
  3. RBAC isolation: viewer and operator receive 403 Forbidden on import endpoints.
  4. Reporting: GET /imports and GET /imports/{id}/report return summary and rejected samples.
  5. Deactivation access control: engineers can deactivate only their own batches; admins can deactivate any batch.

Run with:   pytest tests/test_backend_data_import.py -v
"""

from __future__ import annotations

import hashlib
import io
import json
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
    db_file = tmp_path / "backend_import_test.db"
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


def _create_user(db_path: Path, username: str, role: str = "engineer") -> int:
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


def _login(client: TestClient, username: str) -> tuple[dict[str, str], str]:
    resp = client.post("/auth/login", json={"username": username, "password": "password123"})
    assert resp.status_code == 200
    data = resp.json()
    client.cookies.clear()
    headers = {"Authorization": f"Bearer {data['session_token']}"}
    csrf = data["csrf_token"]
    return headers, csrf


def test_import_upload_and_validation(client: TestClient, test_db_path: Path) -> None:
    """Verifies that clean CSV rows are validated and stored into import_rows and import_batches."""
    _create_user(test_db_path, "eng_user", role="engineer")
    headers, csrf = _login(client, "eng_user")

    csv_data = (
        "ts,seq,temp_c,humidity_pct,bus_v,current_a,power_w\n"
        "2026-10-16T14:00:00Z,1,24.5,50.0,12.0,2.5,30.0\n"
        "2026-10-16T14:00:10Z,2,24.6,50.2,12.0,2.5,30.0\n"
        "2026-10-16T14:00:20Z,3,24.7,50.1,12.0,2.5,30.0\n"
    )
    expected_sha256 = hashlib.sha256(csv_data.encode("utf-8")).hexdigest()

    resp = client.post(
        "/imports",
        files={"file": ("sensors.csv", io.BytesIO(csv_data.encode("utf-8")), "text/csv")},
        data={"source": "simulator"},
        headers={"X-CSRF-Token": csrf, **headers},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["batch_id"].startswith("batch-")
    assert data["total_rows"] == 3
    assert data["accepted_rows"] == 3
    assert data["rejected_rows"] == 0
    assert data["file_sha256"] == expected_sha256
    assert data["uploader"] == "eng_user"

    # Verify rows in database
    conn = get_db_connection(test_db_path)
    cur = conn.execute("SELECT COUNT(*) FROM import_rows WHERE batch_id = ?", (data["batch_id"],))
    assert cur.fetchone()[0] == 3
    conn.close()


def test_import_rejected_row_retention(client: TestClient, test_db_path: Path) -> None:
    """Verifies invalid rows are preserved in rejected_rows with explicit diagnostic reasons."""
    _create_user(test_db_path, "eng_user", role="engineer")
    headers, csrf = _login(client, "eng_user")

    csv_data = (
        "ts,seq,temp_c,humidity_pct,bus_v,current_a,power_w\n"
        "2026-10-16T14:00:00Z,1,24.0,50.0,12.0,2.0,24.0\n"        # Row 1: Valid
        "2026-10-16T14:00:10Z,2,85.0,50.0,12.0,2.0,24.0\n"        # Row 2: Rejected (DS18B20 sentinel 85.0C)
        "2026-10-16T14:00:20Z,3,24.5,-15.0,12.0,2.0,24.0\n"       # Row 3: Rejected (Negative humidity)
        "2026-10-16T14:00:30Z,4,corrupt,50.0,12.0,2.0,24.0\n"     # Row 4: Rejected (Non-numeric temperature)
        "2026-10-16T14:00:40Z,5,25.0,55.0,12.0,2.0,24.0\n"        # Row 5: Valid
    )

    resp = client.post(
        "/imports",
        files={"file": ("mixed.csv", io.BytesIO(csv_data.encode("utf-8")), "text/csv")},
        data={"source": "simulator"},
        headers={"X-CSRF-Token": csrf, **headers},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_rows"] == 5
    assert data["accepted_rows"] == 2
    assert data["rejected_rows"] == 3

    # Check rejected_rows table in database
    conn = get_db_connection(test_db_path)
    cur = conn.execute(
        "SELECT row_index, raw_csv_line, rejection_reasons FROM rejected_rows WHERE batch_id = ? ORDER BY row_index",
        (data["batch_id"],),
    )
    rejections = cur.fetchall()
    assert len(rejections) == 3

    # Check that sentinel 85.0C was flagged
    assert rejections[0]["row_index"] == 2
    assert "85.0" in rejections[0]["raw_csv_line"]

    # Check corrupt text flagged
    assert rejections[2]["row_index"] == 4
    assert "Non-numeric" in rejections[2]["rejection_reasons"]
    conn.close()


def test_import_rbac_enforcement(client: TestClient, test_db_path: Path) -> None:
    """Verifies that viewer and operator are blocked with 403 Forbidden on import routes."""
    _create_user(test_db_path, "viewer_user", role="viewer")
    _create_user(test_db_path, "operator_user", role="operator")

    viewer_headers, viewer_csrf = _login(client, "viewer_user")
    op_headers, op_csrf = _login(client, "operator_user")

    csv_data = "ts,seq,temp_c,humidity_pct,bus_v,current_a,power_w\n2026-10-16T14:00:00Z,1,24.0,50.0,12.0,2.0,24.0\n"

    # Viewer denied
    r1 = client.post(
        "/imports",
        files={"file": ("test.csv", io.BytesIO(csv_data.encode("utf-8")), "text/csv")},
        data={"source": "simulator"},
        headers={"X-CSRF-Token": viewer_csrf, **viewer_headers},
    )
    assert r1.status_code == 403

    # Operator denied
    r2 = client.post(
        "/imports",
        files={"file": ("test.csv", io.BytesIO(csv_data.encode("utf-8")), "text/csv")},
        data={"source": "simulator"},
        headers={"X-CSRF-Token": op_csrf, **op_headers},
    )
    assert r2.status_code == 403


def test_import_listing_and_report(client: TestClient, test_db_path: Path) -> None:
    """Verifies listing import batches and fetching batch validation reports."""
    _create_user(test_db_path, "eng_user", role="engineer")
    headers, csrf = _login(client, "eng_user")

    csv_data = (
        "ts,seq,temp_c,humidity_pct,bus_v,current_a,power_w\n"
        "2026-10-16T14:00:00Z,1,24.0,50.0,12.0,2.0,24.0\n"
        "2026-10-16T14:00:10Z,2,85.0,50.0,12.0,2.0,24.0\n"
    )
    up_resp = client.post(
        "/imports",
        files={"file": ("batch_report_test.csv", io.BytesIO(csv_data.encode("utf-8")), "text/csv")},
        data={"source": "simulator"},
        headers={"X-CSRF-Token": csrf, **headers},
    )
    batch_id = up_resp.json()["batch_id"]

    # List batches
    list_resp = client.get("/imports", headers=headers)
    assert list_resp.status_code == 200
    batches = list_resp.json()
    assert any(b["batch_id"] == batch_id for b in batches)

    # Get report
    rep_resp = client.get(f"/imports/{batch_id}/report", headers=headers)
    assert rep_resp.status_code == 200
    report = rep_resp.json()
    assert report["batch_id"] == batch_id
    assert report["total_rows"] == 2
    assert report["accepted_rows"] == 1
    assert report["rejected_rows"] == 1
    assert report["rejection_rate_pct"] == 50.0
    assert len(report["rejected_samples"]) == 1
    assert report["rejected_samples"][0]["row_index"] == 2


def test_import_deactivation_permissions(client: TestClient, test_db_path: Path) -> None:
    """Verifies that engineers can deactivate only their own batches, and admins can deactivate any."""
    _create_user(test_db_path, "eng_alice", role="engineer")
    _create_user(test_db_path, "eng_bob", role="engineer")
    _create_user(test_db_path, "admin_carol", role="admin")

    alice_headers, alice_csrf = _login(client, "eng_alice")
    bob_headers, bob_csrf = _login(client, "eng_bob")
    admin_headers, admin_csrf = _login(client, "admin_carol")

    csv_data = "ts,seq,temp_c,humidity_pct,bus_v,current_a,power_w\n2026-10-16T14:00:00Z,1,24.0,50.0,12.0,2.0,24.0\n"

    # Alice uploads batch
    up_resp = client.post(
        "/imports",
        files={"file": ("alice.csv", io.BytesIO(csv_data.encode("utf-8")), "text/csv")},
        data={"source": "simulator"},
        headers={"X-CSRF-Token": alice_csrf, **alice_headers},
    )
    batch_id = up_resp.json()["batch_id"]

    # Bob tries to deactivate Alice's batch -> 403 Forbidden
    r_bob = client.post(
        f"/imports/{batch_id}/deactivate",
        headers={"X-CSRF-Token": bob_csrf, **bob_headers},
    )
    assert r_bob.status_code == 403

    # Alice deactivates her own batch -> 200 OK
    r_alice = client.post(
        f"/imports/{batch_id}/deactivate",
        headers={"X-CSRF-Token": alice_csrf, **alice_headers},
    )
    assert r_alice.status_code == 200
    assert r_alice.json()["details"]["is_active"] is False

    # Alice uploads another batch
    up_resp2 = client.post(
        "/imports",
        files={"file": ("alice2.csv", io.BytesIO(csv_data.encode("utf-8")), "text/csv")},
        data={"source": "simulator"},
        headers={"X-CSRF-Token": alice_csrf, **alice_headers},
    )
    batch_id2 = up_resp2.json()["batch_id"]

    # Admin deactivates Alice's second batch -> 200 OK
    r_admin = client.post(
        f"/imports/{batch_id2}/deactivate",
        headers={"X-CSRF-Token": admin_csrf, **admin_headers},
    )
    assert r_admin.status_code == 200
    assert r_admin.json()["details"]["is_active"] is False
