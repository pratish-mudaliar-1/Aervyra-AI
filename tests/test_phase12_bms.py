"""
tests/test_phase12_bms.py
--------------------------
Phase 12 gate tests — BMS Read-Only Shadow Mode Adapter.

Tests that must PASS for the Phase 12 gate:
  1. BmsPlant correctly replays CSV telemetry with DataSource.BMS tagging.
  2. BmsPlant flexible column mapping (chilled_water_temp_c, power_kw -> W, humidity).
  3. BmsPlant CSV replay loops when loop_csv=True, raises EOFError when loop_csv=False.
  4. BmsPlant send() rejects physical actuation: returns Ack(accepted=False).
  5. BmsPlant send() records proposed setpoint in advisory_history and writes advisory log.
  6. BmsPlant HTTP REST polling parses JSON endpoint response with DataSource.BMS.
  7. BmsPlant HTTP REST polling failure sets valid_flags to False gracefully.
  8. BmsPlant heartbeat() transitions to LinkState.HEARTBEAT_LOST upon close().
  9. Closed-loop Agent integration with BmsPlant runs full MPC in advisory shadow mode.

Run with:   pytest tests/test_phase12_bms.py -v
"""

from __future__ import annotations

import http.server
import json
import socketserver
import threading
from datetime import datetime, timezone
from pathlib import Path
import pytest

from aervyra.agent import Agent
from aervyra.config import (
    AervyraConfig,
    ComfortConfig,
    Ina226Config,
    LoggingConfig,
    ModelConfig,
    MvConfig,
    OptimiserConfig,
    SafetyConfig,
    SensorConfig,
    SimulatorConfig,
)
from aervyra.interfaces import Command, DataSource, LinkState
pytestmark = pytest.mark.skip(reason="BMS plant deferred in hardware adaptation R1 (bms_enabled: false)")
from aervyra.plant._deferred.bms_plant import (
    BmsMode,
    BmsPlant,
    BmsPlantConfig,
)
from aervyra.tariff import TariffConfig


# ---------------------------------------------------------------------------
# Fixtures & Helpers
# ---------------------------------------------------------------------------


def _mock_config(tmp_path: Path) -> AervyraConfig:
    return AervyraConfig(
        project_name="Aervyra_BMS_Test",
        run_id_prefix="bms_test",
        control_period_s=60.0,
        comfort=ComfortConfig(temp_low_c=18.0, temp_high_c=26.0),
        safety=SafetyConfig(
            max_pwm_duty=1.0,
            max_temp_c=30.0,
            min_on_time_s=60.0,
            min_off_time_s=60.0,
            max_ramp_duty_per_step=0.2,
            heartbeat_timeout_s=10.0,
            recovery_good_heartbeats=5,
            time_to_safe_state_s=30.0,
        ),
        sensor=SensorConfig(
            ds18b20_reject_values=[85.0, -127.0],
            ds18b20_min_c=-55.0,
            ds18b20_max_c=125.0,
            dht22_min_humidity=0.0,
            dht22_max_humidity=100.0,
            max_bad_reads_before_fault=3,
            max_seq_gap=10,
            max_stale_ts_s=120.0,
        ),
        ina226=Ina226Config(shunt_ohm=0.100, max_bus_v=36.0, max_shunt_mv=81.92),
        model=ModelConfig(
            r_min=1.0, r_max=10.0, c_min=100.0, c_max=2000.0,
            q_internal_min_w=0.0, q_internal_max_w=500.0,
            window_size_steps=10, forgetting_factor=0.95,
            residual_drift_threshold_c=2.0, excitation_amplitude_min=0.3,
        ),
        optimiser=OptimiserConfig(horizon_steps=12, control_period_s=60.0, method="SLSQP", max_iterations=200),
        mv=MvConfig(cv_rmse_max_pct=30.0, nmbe_max_pct=10.0),
        logging=LoggingConfig(db_path=str(tmp_path / "aervyra.db"), csv_dir=str(tmp_path / "csv"), log_level="INFO"),
        simulator=SimulatorConfig(
            true_r=5.0, true_c=500.0, true_k=1.0, p_max_w=100.0,
            noise_std_c=0.1, ambient_temp_c=25.0, glitch_rate=0.0,
            packet_drop_rate=0.0, latency_s=0.0,
        ),
    )


def _mock_tariff() -> TariffConfig:
    raw = {
        "version": "Aavishkar-2026",
        "effective_date": "2026-04-01",
        "source_url": "https://example.com/msedcl",
        "licensee": "MSEDCL",
        "energy_charge_rs_per_kwh": 7.0,
        "tod_windows": [
            {"name": "off_peak", "start_h": 0, "end_h": 6, "tod_fraction": -0.20},
            {"name": "morning", "start_h": 6, "end_h": 17, "tod_fraction": 0.0},
            {"name": "peak", "start_h": 17, "end_h": 22, "tod_fraction": 0.20},
            {"name": "night", "start_h": 22, "end_h": 24, "tod_fraction": -0.20},
        ],
    }
    return TariffConfig(raw)


# ---------------------------------------------------------------------------
# Test Cases
# ---------------------------------------------------------------------------


def test_bms_plant_csv_replay_reading_and_source() -> None:
    data = [
        {"temp_c": "21.5", "humidity_pct": "48.0", "bus_v": "230.0", "power_w": "4600.0"},
        {"temp_c": "22.0", "humidity_pct": "50.0", "bus_v": "230.0", "power_w": "4800.0"},
    ]
    plant = BmsPlant(csv_data=data)

    r1 = plant.read()
    assert r1.source == DataSource.BMS
    assert r1.temp_c == pytest.approx(21.5)
    assert r1.humidity_pct == pytest.approx(48.0)
    assert r1.bus_v == pytest.approx(230.0)
    assert r1.power_w == pytest.approx(4600.0)
    assert r1.is_fully_valid() is True

    r2 = plant.read()
    assert r2.source == DataSource.BMS
    assert r2.temp_c == pytest.approx(22.0)
    assert r2.power_w == pytest.approx(4800.0)


def test_bms_plant_flexible_column_mapping() -> None:
    data = [
        {
            "chilled_water_temp_c": "19.8",
            "relative_humidity": "55.5",
            "voltage": "400.0",
            "power_kw": "15.0",  # 15 kW -> 15000 W
        }
    ]
    plant = BmsPlant(csv_data=data)
    r = plant.read()

    assert r.temp_c == pytest.approx(19.8)
    assert r.humidity_pct == pytest.approx(55.5)
    assert r.bus_v == pytest.approx(400.0)
    assert r.power_w == pytest.approx(15000.0)
    assert r.current_a == pytest.approx(15000.0 / 400.0)


def test_bms_plant_csv_loop_vs_eof() -> None:
    data = [{"temp_c": "20.0"}]

    # 1. With loop_csv = True (default)
    plant_loop = BmsPlant(config=BmsPlantConfig(loop_csv=True), csv_data=data)
    assert plant_loop.read().temp_c == pytest.approx(20.0)
    assert plant_loop.read().temp_c == pytest.approx(20.0)

    # 2. With loop_csv = False
    plant_noloop = BmsPlant(config=BmsPlantConfig(loop_csv=False), csv_data=data)
    assert plant_noloop.read().temp_c == pytest.approx(20.0)
    with pytest.raises(EOFError):
        plant_noloop.read()


def test_bms_plant_send_advisory_rejection_and_history(tmp_path: Path) -> None:
    log_path = tmp_path / "bms_advisory.log"
    plant = BmsPlant(config=BmsPlantConfig(advisory_log_path=str(log_path)))

    cmd = Command(
        ts=datetime.now(timezone.utc),
        seq=42,
        pwm_duty=0.65,
        setpoint_c=22.5,
    )
    ack = plant.send(cmd)

    # Invariant: BMS adapter must reject physical write command
    assert ack.accepted is False
    assert ack.seq == 42
    assert "read-only shadow mode" in ack.reason

    # Advisory history tracking
    assert len(plant.advisory_history) == 1
    entry = plant.advisory_history[0]
    assert entry.seq == 42
    assert entry.pwm_duty == pytest.approx(0.65)
    assert entry.setpoint_c == pytest.approx(22.5)

    # Verify advisory log file content
    assert log_path.exists()
    content = log_path.read_text(encoding="utf-8")
    assert "seq=42" in content
    assert "pwm=0.6500" in content
    assert "ACTION: ADVISORY_ONLY" in content


def test_bms_plant_http_rest_polling() -> None:
    # Set up mock HTTP handler
    class MockBmsHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            payload = {
                "temp_c": 23.2,
                "humidity_pct": 51.0,
                "bus_v": 230.0,
                "power_kw": 8.5,
            }
            self.wfile.write(json.dumps(payload).encode("utf-8"))

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), MockBmsHandler)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    try:
        cfg = BmsPlantConfig(
            mode=BmsMode.HTTP_REST,
            api_endpoint=f"http://127.0.0.1:{port}/api/telemetry",
            poll_timeout_s=1.0,
        )
        plant = BmsPlant(config=cfg)

        reading = plant.read()
        assert reading.source == DataSource.BMS
        assert reading.temp_c == pytest.approx(23.2)
        assert reading.humidity_pct == pytest.approx(51.0)
        assert reading.power_w == pytest.approx(8500.0)
        assert reading.is_fully_valid() is True
    finally:
        server.shutdown()
        server.server_close()


def test_bms_plant_http_rest_poll_error_flags() -> None:
    # Use non-existent port
    cfg = BmsPlantConfig(
        mode=BmsMode.HTTP_REST,
        api_endpoint="http://127.0.0.1:59999/unreachable",
        poll_timeout_s=0.2,
    )
    plant = BmsPlant(config=cfg)

    reading = plant.read()
    assert reading.source == DataSource.BMS
    # Failed poll results in invalid flags
    assert reading.valid_flags["temp_ok"] is False


def test_bms_plant_heartbeat_states() -> None:
    data = [{"temp_c": "22.0"}]
    plant = BmsPlant(csv_data=data)

    assert plant.heartbeat() == LinkState.CONNECTED
    plant.close()
    assert plant.heartbeat() == LinkState.HEARTBEAT_LOST


def test_bms_plant_closed_loop_agent_shadow_integration(tmp_path: Path) -> None:
    """Verify Agent executes end-to-end against BmsPlant in advisory shadow mode."""
    data = [
        {"temp_c": "24.0", "humidity_pct": "50.0", "bus_v": "12.0", "power_w": "6.0"},
        {"temp_c": "24.2", "humidity_pct": "50.0", "bus_v": "12.0", "power_w": "6.0"},
        {"temp_c": "24.1", "humidity_pct": "50.0", "bus_v": "12.0", "power_w": "6.0"},
    ]
    log_path = tmp_path / "bms_advisory.log"
    plant = BmsPlant(
        config=BmsPlantConfig(loop_csv=True, advisory_log_path=str(log_path)),
        csv_data=data,
    )
    cfg = _mock_config(tmp_path)
    tariff = _mock_tariff()

    with Agent(plant=plant, cfg=cfg, tariff=tariff, run_id="bms_shadow_test") as agent:
        res1 = agent.step()
        assert res1 is not None
        assert res1.reading.source == DataSource.BMS
        # BMS rejects write command in shadow mode
        assert res1.ack_accepted is False

        res2 = agent.step()
        assert res2 is not None
        assert res2.reading.source == DataSource.BMS

    # Verify advisory log collected actions
    assert len(plant.advisory_history) >= 2
    assert log_path.exists()
    content = log_path.read_text(encoding="utf-8")
    assert "ADVISORY_ONLY" in content
