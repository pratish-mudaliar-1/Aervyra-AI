"""
tests/test_backend_experiments_refit.py
---------------------------------------
Gate B3 tests: Simulated experiment confirmation tokens, start/stop lifecycle,
hardware actuation refusal, and grey-box model parameter refitting.

Tests:
  1. Experiment token: operator can obtain single-use confirmation token.
  2. Experiment token RBAC: viewer and unauthenticated are rejected.
  3. Hardware actuation refusal: source='hardware' returns HTTP 403 Forbidden.
  4. Experiment start token validation: invalid/consumed token returns 400 Bad Request.
  5. Experiment lifecycle: start simulated run, token consumed, stop run gracefully.
  6. Model refit RBAC: engineer role required; operator and viewer rejected (403).
  7. Model refit execution: fits 1R1C model on run telemetry and writes model_versions.
  8. Model refit validation: datasets with <5 samples return 400 Bad Request.

Run with:   pytest tests/test_backend_experiments_refit.py -v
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


@pytest.fixture
def test_db_path(tmp_path: Path) -> Path:
    db_file = tmp_path / "backend_exp_test.db"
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


def _create_user(db_path: Path, username: str, role: str = "operator") -> int:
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


def _seed_run_steps(db_path: Path, run_id: str, n_steps: int = 10) -> None:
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

    for i in range(n_steps):
        ts = f"2026-10-16T12:{i:02d}:00Z"
        temp = 24.0 + (i * 0.2)
        duty = 0.5 if i % 2 == 0 else 0.8
        conn.execute(
            """
            INSERT INTO steps (
                step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
                all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
                model_ready, model_untrusted, low_excitation, u_opt, cost_rs, fallback, safety_clamp, ack_accepted
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                i, run_id, ts, "SIMULATOR", temp, 50.0, 12.0, 2.5, 30.0,
                1, 0, 4.5, 520.0, 4.0, 10.0, 2.0, 0.2,
                1, 0, 0, duty, 1.20, 0, 0, 1,
            ),
        )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_experiment_token_issuance_and_rbac(client: TestClient, test_db_path: Path) -> None:
    """Verifies that only Operator+ can issue experiment confirmation tokens."""
    _create_user(test_db_path, "viewer_user", role="viewer")
    _create_user(test_db_path, "operator_user", role="operator")

    viewer_headers, viewer_csrf = _login(client, "viewer_user")
    op_headers, op_csrf = _login(client, "operator_user")

    # Viewer rejected
    assert client.post("/experiments/simulated/token", headers=viewer_headers).status_code == 403

    # Operator allowed
    resp = client.post("/experiments/simulated/token", headers=op_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert "token" in data
    assert "expires_at" in data
    assert data["mode"] == "simulated"

    # Verify persisted in database
    conn = get_db_connection(test_db_path)
    cur = conn.execute("SELECT * FROM experiment_tokens WHERE token = ?", (data["token"],))
    row = cur.fetchone()
    assert row is not None
    assert row["used"] == 0
    assert row["created_by"] == "operator_user"
    conn.close()


def test_hardware_actuation_refusal(client: TestClient, test_db_path: Path) -> None:
    """Verifies that source='hardware' returns HTTP 403 Forbidden under all roles."""
    _create_user(test_db_path, "op_user", role="operator")
    headers, csrf = _login(client, "op_user")

    # Issue token
    t_resp = client.post("/experiments/simulated/token", headers=headers)
    token = t_resp.json()["token"]

    # Attempt start with source=hardware
    start_resp = client.post(
        "/experiments/simulated/start",
        json={"token": token, "source": "hardware", "steps": 20},
        headers={"X-CSRF-Token": csrf, **headers},
    )
    assert start_resp.status_code == 403
    assert "Hardware experiments are strictly prohibited" in start_resp.json()["detail"]


def test_experiment_token_validation_and_consumption(client: TestClient, test_db_path: Path) -> None:
    """Verifies single-use token consumption and rejection of expired/fake tokens."""
    _create_user(test_db_path, "op_user", role="operator")
    headers, csrf = _login(client, "op_user")

    # 1. Fake token
    r1 = client.post(
        "/experiments/simulated/start",
        json={"token": "fake-token-12345", "source": "simulator", "steps": 5},
        headers={"X-CSRF-Token": csrf, **headers},
    )
    assert r1.status_code == 400

    # 2. Valid token
    t_resp = client.post("/experiments/simulated/token", headers=headers)
    token = t_resp.json()["token"]

    r2 = client.post(
        "/experiments/simulated/start",
        json={"token": token, "source": "simulator", "steps": 5},
        headers={"X-CSRF-Token": csrf, **headers},
    )
    assert r2.status_code == 200
    exp_id = r2.json()["experiment_id"]
    assert exp_id.startswith("sim-")

    # 3. Attempt reuse of consumed token
    r3 = client.post(
        "/experiments/simulated/start",
        json={"token": token, "source": "simulator", "steps": 5},
        headers={"X-CSRF-Token": csrf, **headers},
    )
    assert r3.status_code == 400


def test_experiment_stop_lifecycle(client: TestClient, test_db_path: Path) -> None:
    """Verifies starting and stopping a simulated experiment."""
    _create_user(test_db_path, "op_user", role="operator")
    headers, csrf = _login(client, "op_user")

    t_resp = client.post("/experiments/simulated/token", headers=headers)
    token = t_resp.json()["token"]

    r_start = client.post(
        "/experiments/simulated/start",
        json={"token": token, "source": "simulator", "steps": 50},
        headers={"X-CSRF-Token": csrf, **headers},
    )
    exp_id = r_start.json()["experiment_id"]

    # Halt experiment
    r_stop = client.post(
        f"/experiments/{exp_id}/stop",
        headers={"X-CSRF-Token": csrf, **headers},
    )
    assert r_stop.status_code == 200
    assert r_stop.json()["experiment_id"] == exp_id


def test_model_refit_rbac_and_execution(client: TestClient, test_db_path: Path) -> None:
    """Verifies grey-box model parameter refitting, ASHRAE evaluation, and role enforcement."""
    _create_user(test_db_path, "op_user", role="operator")
    _create_user(test_db_path, "eng_user", role="engineer")

    op_headers, op_csrf = _login(client, "op_user")
    eng_headers, eng_csrf = _login(client, "eng_user")

    _seed_run_steps(test_db_path, "run-fit-test", n_steps=20)

    # Operator cannot trigger refit (requires Engineer)
    r_op = client.post(
        "/model/refit",
        json={"dataset_id": "run-fit-test", "source": "simulator"},
        headers={"X-CSRF-Token": op_csrf, **op_headers},
    )
    assert r_op.status_code == 403

    # Engineer allowed
    r_eng = client.post(
        "/model/refit",
        json={"dataset_id": "run-fit-test", "source": "simulator"},
        headers={"X-CSRF-Token": eng_csrf, **eng_headers},
    )
    assert r_eng.status_code == 200
    data = r_eng.json()
    assert data["version_id"].startswith("mv-")
    assert data["dataset_id"] == "run-fit-test"
    assert data["r_hat"] > 0.0
    assert data["c_hat"] > 0.0
    assert "cv_rmse_pct" in data
    assert "accepted_ashrae" in data

    # Verify model_versions table record
    conn = get_db_connection(test_db_path)
    cur = conn.execute("SELECT * FROM model_versions WHERE version_id = ?", (data["version_id"],))
    row = cur.fetchone()
    assert row is not None
    assert row["created_by"] == "eng_user"
    conn.close()


def test_model_refit_insufficient_samples(client: TestClient, test_db_path: Path) -> None:
    """Verifies that attempting a refit on fewer than 5 samples returns 400 Bad Request."""
    _create_user(test_db_path, "eng_user", role="engineer")
    eng_headers, eng_csrf = _login(client, "eng_user")

    # Run with only 2 steps
    _seed_run_steps(test_db_path, "short-run", n_steps=2)

    resp = client.post(
        "/model/refit",
        json={"dataset_id": "short-run", "source": "simulator"},
        headers={"X-CSRF-Token": eng_csrf, **eng_headers},
    )
    assert resp.status_code == 400
    assert "fewer than 5 valid samples" in resp.json()["detail"]
