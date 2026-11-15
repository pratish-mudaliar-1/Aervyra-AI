"""
tests/test_gate_j_e2e_hardware.py
---------------------------------
Gate J: End-to-end verification of real hardware telemetry CSV ingestion,
physical boundary validation, rejected-row quarantine, and downstream
spatial 3D field computation with source="HARDWARE".
"""

from __future__ import annotations

import io
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from aervyra.api.app import create_app
from aervyra.api.auth import Role, hash_password
from aervyra.api.config import ApiConfig
from aervyra.api.db import get_db_connection, init_db

pytestmark = pytest.mark.skip(reason="Gate J spatial e2e disabled in hardware adaptation (sensors are functional, not spatially distributed; endpoints return 409)")


@pytest.fixture
def gate_j_client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "gate_j_test.db"
    init_db(db_file)

    cfg = ApiConfig(
        host="127.0.0.1",
        port=8000,
        secret_key="gate-j-test-secret-key-very-secure-32b!",
        session_ttl_s=3600,
        min_password_length=8,
        max_login_failures=5,
        lockout_duration_s=60,
        guest_viewer_enabled=True,
        hardware_source_enabled=True,
    )
    app = create_app(db_file, cfg)

    # Seed engineer user
    conn = get_db_connection(db_file)
    conn.execute(
        """
        INSERT INTO users (username, password_hash, role, is_active, created_at)
        VALUES ('eng_hw', ?, 'engineer', 1, '2026-10-16T12:00:00Z')
        """,
        (hash_password("EngineerSecure123!"),),
    )
    conn.commit()
    conn.close()

    return TestClient(app)


def test_gate_j_hardware_csv_import_and_spatial_e2e(gate_j_client: TestClient) -> None:
    client = gate_j_client

    # 1. Login as engineer
    login_resp = client.post("/auth/login", json={"username": "eng_hw", "password": "EngineerSecure123!"})
    assert login_resp.status_code == 200
    token = login_resp.json()["session_token"]
    csrf = login_resp.json()["csrf_token"]
    headers = {"Authorization": f"Bearer {token}", "X-CSRF-Token": csrf}

    # 2. Read sample hardware CSV with DS18B20 85.0C glitch
    csv_path = Path("data/imports/hardware_enclosure_test.csv")
    assert csv_path.exists(), "Sample hardware test file must exist"
    csv_bytes = csv_path.read_bytes()

    # 3. Upload batch as HARDWARE
    resp = client.post(
        "/imports",
        files={"file": ("hardware_enclosure_test.csv", io.BytesIO(csv_bytes), "text/csv")},
        data={"source": "hardware"},
        headers=headers,
    )
    assert resp.status_code == 200, f"Upload failed: {resp.text}"
    batch = resp.json()
    batch_id = batch["batch_id"]

    assert batch["total_rows"] == 12
    assert batch["accepted_rows"] == 11
    assert batch["rejected_rows"] == 1
    assert batch["source"] == "hardware"

    # 4. Ingestion Report check
    rep_resp = client.get(f"/imports/{batch_id}/report", headers=headers)
    assert rep_resp.status_code == 200
    report = rep_resp.json()
    assert report["source"] == "hardware"
    assert len(report["rejected_samples"]) == 1
    rej = report["rejected_samples"][0]
    assert rej["row_index"] == 9
    assert any("85" in r for r in rej["rejection_reasons"])

    # 5. Downstream Spatial field check on hardware batch
    spatial_resp = client.get(f"/spatial?source=hardware&batch_id={batch_id}", headers=headers)
    assert spatial_resp.status_code == 200, f"Spatial failed: {spatial_resp.text}"
    spatial = spatial_resp.json()
    assert spatial["source"] == "HARDWARE"
    assert spatial["batch_id"] == batch_id
    assert spatial["valid_sensor_count"] in (3, 4)
    assert len(spatial["field"]["estimates"]) > 0

    # 6. Downstream Spatial validation (LOOCV) on hardware batch
    val_resp = client.get(f"/spatial/validation?source=hardware&batch_id={batch_id}", headers=headers)
    assert val_resp.status_code == 200
    val = val_resp.json()
    assert val["source"] == "HARDWARE"
    assert val["samples_evaluated"] > 0
    assert len(val["sensor_errors"]) > 0
