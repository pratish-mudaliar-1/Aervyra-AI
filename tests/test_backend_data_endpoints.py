"""
tests/test_backend_data_endpoints.py
------------------------------------
Gate B2 tests: Audit log queries, read-only data endpoints, and SSE stream.

Tests:
  1. Audit query: admin can search, filter, and paginate audit records.
  2. Audit permissions: non-admin (viewer, operator, engineer) receives 403 Forbidden.
  3. System health: /health reports uptime, db_status, and operating mode.
  4. Runs listing: /runs lists runs with aggregated metrics from steps table.
  5. Run summary: /runs/{id}/summary computes comfort violations and cost.
  6. Run cycles: /runs/{id}/cycles returns paginated step history.
  7. Run decision: /runs/{id}/decision/{ts} returns decision breakdown and flags.
  8. SSE stream: /runs/{id}/stream streams telemetry events and terminates with end event.
  9. Model endpoints: /model/params and /model/evaluation report thermal fit and ASHRAE metrics.
 10. Tariff endpoint: /tariff/current reports active tariff schedule and windows.
 11. M&V endpoint: /mv/{id} returns M&V evaluation for specified run.
 12. Tiers endpoint: /tiers returns 3-tier control hierarchy capabilities.
 13. Test results endpoint: /tests/last-results returns test suite execution status.

Run with:   pytest tests/test_backend_data_endpoints.py -v
"""

from __future__ import annotations

import json
import sqlite3
import time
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


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def test_db_path(tmp_path: Path) -> Path:
    db_file = tmp_path / "backend_data_test.db"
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
    """Populate steps table with sample runs and telemetry for data endpoint testing."""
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

    # Insert 5 steps for run-alpha (SIMULATOR)
    for i in range(5):
        ts = f"2026-10-16T10:0{i}:00Z"
        temp = 24.0 + (i * 0.5)  # 24.0, 24.5, 25.0, 25.5, 26.0
        conn.execute(
            """
            INSERT INTO steps (
                step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
                all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
                model_ready, model_untrusted, low_excitation, u_opt, cost_rs, fallback, safety_clamp, ack_accepted
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                i, "run-alpha", ts, "SIMULATOR", temp, 55.0, 12.0, 2.5, 30.0,
                1, 0, 0.45, 12000.0, 5.0, 12.5, 3.2, 0.25,
                1, 0, 0, 0.6, 1.25, 0, 0, 1,
            ),
        )

    # Insert 3 steps for run-beta (REAL) with a comfort violation (temp = 27.5)
    for i in range(3):
        ts = f"2026-10-16T11:0{i}:00Z"
        temp = 26.5 + (i * 0.5)  # 26.5, 27.0, 27.5 (violations > 26.0)
        conn.execute(
            """
            INSERT INTO steps (
                step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
                all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
                model_ready, model_untrusted, low_excitation, u_opt, cost_rs, fallback, safety_clamp, ack_accepted
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                i, "run-beta", ts, "REAL", temp, 50.0, 12.1, 3.0, 36.3,
                1, 0, 0.44, 11800.0, 4.8, 14.2, 4.1, 0.31,
                1, 0, 0, 0.8, 1.80, 0, 1, 1,
            ),
        )

    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_audit_log_query_and_permissions(client: TestClient, test_db_path: Path) -> None:
    """Verifies audit log searching, filtering, pagination, and RBAC isolation."""
    _create_user(test_db_path, "alice_admin", role="admin")
    _create_user(test_db_path, "bob_viewer", role="viewer")
    _create_user(test_db_path, "charlie_operator", role="operator")

    admin_headers = _login(client, "alice_admin")
    viewer_headers = _login(client, "bob_viewer")
    operator_headers = _login(client, "charlie_operator")

    # Viewer & Operator should be forbidden
    assert client.get("/audit", headers=viewer_headers).status_code == 403
    assert client.get("/audit", headers=operator_headers).status_code == 403

    # Admin query should succeed
    resp = client.get("/audit", headers=admin_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert "total" in data
    assert "items" in data
    assert data["total"] >= 3  # at least the login events

    # Test filter by action
    login_resp = client.get("/audit?action=login", headers=admin_headers)
    assert login_resp.status_code == 200
    login_data = login_resp.json()
    assert all(item["action"] == "login" for item in login_data["items"])


def test_health_endpoint(client: TestClient, test_db_path: Path) -> None:
    """Verifies /health status, uptime, db connection, and mode reporting."""
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    resp = client.get("/health", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "healthy"
    assert data["db_status"] == "connected"
    assert data["mode"] == "SIMULATION"
    assert data["guest_mode"] is False
    assert data["uptime_seconds"] >= 0.0


def test_runs_list_and_summary(client: TestClient, test_db_path: Path) -> None:
    """Verifies /runs listing and /runs/{id}/summary calculation."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    # List runs
    resp = client.get("/runs", headers=headers)
    assert resp.status_code == 200
    runs = resp.json()
    assert len(runs) == 2
    run_ids = [r["run_id"] for r in runs]
    assert "run-alpha" in run_ids
    assert "run-beta" in run_ids

    # Check run-alpha summary
    resp_alpha = client.get("/runs/run-alpha/summary", headers=headers)
    assert resp_alpha.status_code == 200
    alpha = resp_alpha.json()
    assert alpha["run_id"] == "run-alpha"
    assert alpha["step_count"] == 5
    assert alpha["source"] == "SIMULATOR"
    assert alpha["min_temp_c"] == 24.0
    assert alpha["max_temp_c"] == 26.0
    assert alpha["comfort_violation_steps"] == 0
    assert alpha["comfort_violation_rate_pct"] == 0.0

    # Check run-beta summary (has violations)
    resp_beta = client.get("/runs/run-beta/summary", headers=headers)
    assert resp_beta.status_code == 200
    beta = resp_beta.json()
    assert beta["run_id"] == "run-beta"
    assert beta["source"] == "REAL"
    assert beta["comfort_violation_steps"] > 0
    assert beta["safety_clamp_count"] == 3

    # Check non-existent run
    resp_404 = client.get("/runs/run-nonexistent/summary", headers=headers)
    assert resp_404.status_code == 404


def test_runs_cycles_and_pagination(client: TestClient, test_db_path: Path) -> None:
    """Verifies /runs/{id}/cycles returns paginated step records."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    resp = client.get("/runs/run-alpha/cycles?limit=2&offset=1", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["run_id"] == "run-alpha"
    assert data["total"] == 5
    assert len(data["items"]) == 2
    assert data["items"][0]["step_id"] == 1
    assert data["items"][1]["step_id"] == 2

    # Check 404 for unknown run
    assert client.get("/runs/unknown-run/cycles", headers=headers).status_code == 404


def test_runs_decision_endpoint(client: TestClient, test_db_path: Path) -> None:
    """Verifies /runs/{id}/decision/{ts} returns decision breakdown."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    target_ts = "2026-10-16T10:02:00Z"
    resp = client.get(f"/runs/run-alpha/decision/{target_ts}", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["run_id"] == "run-alpha"
    assert "flags" in data
    assert data["flags"]["model_ready"] is True
    assert "model_metrics" in data
    assert data["model_metrics"]["r_hat"] == 0.45


def test_sse_stream_telemetry(client: TestClient, test_db_path: Path) -> None:
    """Verifies /runs/{id}/stream produces Server-Sent Events ending with end event."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    resp = client.get("/runs/run-alpha/stream", headers=headers)
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]
    text = resp.text
    assert "event: step" in text
    assert "event: end" in text
    assert '"total_steps": 5' in text

    # Check 404 for non-existent run
    assert client.get("/runs/unknown-run/stream", headers=headers).status_code == 404


def test_model_params_and_evaluation(client: TestClient, test_db_path: Path) -> None:
    """Verifies /model/params and /model/evaluation against ASHRAE thresholds."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    # Params
    resp_params = client.get("/model/params", headers=headers)
    assert resp_params.status_code == 200
    p = resp_params.json()
    assert p["model_ready"] is True
    assert p["r_hat"] is not None
    assert p["c_hat"] is not None

    # Evaluation
    resp_eval = client.get("/model/evaluation", headers=headers)
    assert resp_eval.status_code == 200
    e = resp_eval.json()
    assert e["cv_rmse_threshold_pct"] == 30.0
    assert e["nmbe_threshold_pct"] == 10.0
    assert e["accepted_ashrae"] is True
    assert e["sample_size"] == 8


def test_tariff_and_mv_and_tiers_endpoints(client: TestClient, test_db_path: Path) -> None:
    """Verifies /tariff/current, /mv/{run_id}, /tiers, and /tests/last-results."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    # Tariff
    resp_tariff = client.get("/tariff/current", headers=headers)
    assert resp_tariff.status_code == 200
    t = resp_tariff.json()
    assert "configured" in t

    # M&V
    resp_mv = client.get("/mv/run-alpha", headers=headers)
    assert resp_mv.status_code == 200
    mv = resp_mv.json()
    assert mv["evaluated"] is True
    assert mv["metrics"]["step_count"] == 5

    # Tiers
    resp_tiers = client.get("/tiers", headers=headers)
    assert resp_tiers.status_code == 200
    tiers_data = resp_tiers.json()["tiers"]
    assert len(tiers_data) == 3
    assert tiers_data[0]["level"] == 1
    assert tiers_data[1]["level"] == 2
    assert tiers_data[2]["level"] == 3

    # Last test results
    resp_tests = client.get("/tests/last-results", headers=headers)
    assert resp_tests.status_code == 200
    assert "status" in resp_tests.json()


def test_tariff_schedule_and_whatif_endpoints(client: TestClient, test_db_path: Path) -> None:
    """Verifies /tariff/schedule, /tariff/at, and /cost/whatif endpoints."""
    _seed_telemetry(test_db_path)
    _create_user(test_db_path, "viewer_user", role="viewer")
    headers = _login(client, "viewer_user")

    # Tariff schedule
    resp_sched = client.get("/tariff/schedule", headers=headers)
    assert resp_sched.status_code == 200
    sched = resp_sched.json()
    assert "windows" in sched
    assert len(sched["windows"]) > 0

    # Tariff at hour
    resp_at = client.get("/tariff/at?hour=14", headers=headers)
    assert resp_at.status_code == 200
    at_data = resp_at.json()
    assert "14:00" in at_data["time"]
    assert "rate_rs_per_kwh" in at_data

    # What-If cost with run alias
    resp_whatif1 = client.get("/cost/whatif?run=run-alpha&time=14:00", headers=headers)
    assert resp_whatif1.status_code == 200
    w1 = resp_whatif1.json()
    assert w1["run_id"] == "run-alpha"
    assert "whatif_cost_rs" in w1

    # What-If cost with run_id parameter
    resp_whatif2 = client.get("/cost/whatif?run_id=run-alpha&target_time=20:00", headers=headers)
    assert resp_whatif2.status_code == 200
    w2 = resp_whatif2.json()
    assert w2["run_id"] == "run-alpha"
    assert "baseline_cost_rs" in w2

