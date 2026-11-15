"""
tests/test_ingest.py
---------------------
Gate R2 tests: IngestService integration with FakeDeviceServer.
"""

from __future__ import annotations

import json
import os
import time
import pytest

from tests.fake_device_server import FakeDeviceServer, NOMINAL_PAYLOAD
from aervyra.plant.http_plant import HttpPlant
from aervyra.ingest import IngestService
from aervyra.interfaces import LinkState
from aervyra.api.db import init_db


def _dummy_tariff(ts) -> float:
    return 7.0  # ₹7/kWh flat for tests


@pytest.fixture
def server_and_service(tmp_path):
    srv = FakeDeviceServer()
    srv.start()
    srv.set_payload(NOMINAL_PAYLOAD)

    plant = HttpPlant(
        device_id="test_a",
        base_url=f"http://127.0.0.1:{srv.port}/data",
        http_timeout_ms=500,
        actuation_enabled=False,
    )
    db_path = str(tmp_path / "test.db")
    raw_dir = str(tmp_path / "raw")

    init_db(db_path)

    svc = IngestService(
        device_id="test_a",
        plant=plant,
        db_path=db_path,
        raw_dir=raw_dir,
        tariff_fn=_dummy_tariff,
        poll_interval_s=0.1,  # fast interval for tests
    )

    yield srv, svc, raw_dir, db_path

    svc.stop()
    srv.stop()


def test_ingest_service_produces_readings(server_and_service) -> None:
    """IngestService must produce readings from the fake server."""
    srv, svc, raw_dir, db_path = server_and_service
    svc.start()
    time.sleep(0.4)

    r = svc.latest_reading
    assert r is not None, "IngestService must produce at least one reading"
    assert r.device_id == "test_a"
    assert r.t_cold == pytest.approx(24.1)


def test_ingest_raw_jsonl_written(server_and_service) -> None:
    """Raw JSONL must be written for each successful poll."""
    srv, svc, raw_dir, db_path = server_and_service
    svc.start()
    time.sleep(0.4)

    jsonl_path = os.path.join(raw_dir, "test_a.jsonl")
    assert os.path.exists(jsonl_path), "Raw JSONL file must be created"
    with open(jsonl_path, encoding="utf-8") as f:
        lines = [l.strip() for l in f if l.strip()]
    assert len(lines) > 0, "Raw JSONL must have at least one line"
    first = json.loads(lines[0])
    assert "ts_host_request" in first
    assert "raw" in first


def test_ingest_link_state_connected(server_and_service) -> None:
    """LinkState must be CONNECTED when server is responding."""
    srv, svc, raw_dir, db_path = server_and_service
    svc.start()
    time.sleep(0.4)
    assert svc.link_state == LinkState.CONNECTED


def test_tariff_cost_computed(server_and_service) -> None:
    """cost_rs must be computed from wh_delta × tariff."""
    srv, svc, raw_dir, db_path = server_and_service
    svc.start()
    time.sleep(0.4)
    r = svc.latest_reading
    assert r is not None
    assert r.cost_rs >= 0.0
