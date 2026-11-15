"""
tests/test_phase11_bringup.py
------------------------------
Phase 11 gate tests — 5-Stage Hardware Bring-Up Protocol & Gate Verification.

Tests that must PASS for the Phase 11 gate:
  1. Stage 1 succeeds when plant supplies >= 30 consecutive clean readings.
  2. Stage 1 fails when sensor glitches or transmits 85.0°C sentinel.
  3. Stage 2 succeeds with valid shunt resistor and plausible electrical telemetry.
  4. Stage 2 fails if shunt resistor is missing, zero, or bus voltage out of range.
  5. Stage 3 open-loop stepping verifies power tracking across duty levels.
  6. Stage 3 open-loop stepping aborts safely if thermal limit is breached (> 30°C).
  7. Stage 4 shadow mode enforces invariant: physical commanded duty is strictly 0.0.
  8. Stage 5 closed-loop executes under active SafetySupervisor without clamp violations.
  9. BringupRunner run_all() stops immediately upon early stage failure.
 10. BringupReport serializes to valid JSON and human-readable text with plant source tags.

Run with:   pytest tests/test_phase11_bringup.py -v
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
import pytest

from aervyra.bringup import BringupReport, BringupRunner, BringupStage, StageResult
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
    SerialConfig,
    SimulatorConfig,
)
from aervyra.interfaces import DataSource
from aervyra.tariff import TariffConfig
pytestmark = pytest.mark.skip(reason="Phase 11 serial bringup replaced by HTTP plant and scripts/live_smoke.py in hardware adaptation R1")



# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _mock_config(shunt_ohm: float = 0.100) -> AervyraConfig:
    return AervyraConfig(
        project_name="Aervyra",
        run_id_prefix="bringup_test",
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
        ina226=Ina226Config(shunt_ohm=shunt_ohm, max_bus_v=36.0, max_shunt_mv=81.92),
        model=ModelConfig(
            r_min=1.0, r_max=10.0, c_min=100.0, c_max=2000.0,
            q_internal_min_w=0.0, q_internal_max_w=500.0,
            window_size_steps=60, forgetting_factor=0.95,
            residual_drift_threshold_c=2.0, excitation_amplitude_min=0.3,
        ),
        optimiser=OptimiserConfig(horizon_steps=48, control_period_s=60.0, method="SLSQP", max_iterations=500),
        mv=MvConfig(cv_rmse_max_pct=30.0, nmbe_max_pct=10.0),
        logging=LoggingConfig(db_path="data/aervyra.db", csv_dir="data/csv", log_level="INFO"),
        simulator=SimulatorConfig(
            true_r=5.0, true_c=500.0, true_k=1.0, p_max_w=100.0,
            noise_std_c=0.1, ambient_temp_c=25.0, glitch_rate=0.0,
            packet_drop_rate=0.0, latency_s=0.0,
        ),
        serial=SerialConfig(port="COM3", baud_rate=115200, timeout_s=1.0, reconnect_interval_s=5.0, max_reconnect_attempts=3),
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


@pytest.fixture
def bringup_setup():
    port_stream = LoopbackSerialPort(timeout=0.5)
    device = LoopbackDevice(port_stream)
    plant = SerialPlant(port="LOOPBACK", baud_rate=115200, timeout_s=0.5, serial_stream=port_stream)
    cfg = _mock_config()
    tariff = _mock_tariff()

    stop_event = threading.Event()

    def run_device() -> None:
        while not stop_event.is_set():
            device.process_incoming()
            device.send_telemetry()
            time.sleep(0.01)

    t = threading.Thread(target=run_device, daemon=True)
    t.start()

    runner = BringupRunner(plant=plant, config=cfg, tariff=tariff)

    yield runner, device, cfg

    stop_event.set()
    t.join(timeout=0.2)
    plant.close()


# ---------------------------------------------------------------------------
# Test Cases
# ---------------------------------------------------------------------------


def test_stage1_success_on_clean_readings(bringup_setup) -> None:
    runner, device, _ = bringup_setup
    res = runner.run_stage1(required_clean_reads=10, max_attempts=20)
    assert res.passed is True
    assert res.details["consecutive_clean"] >= 10
    assert res.details["glitch_count"] == 0


def test_stage1_fails_on_sensor_glitches(bringup_setup) -> None:
    runner, device, _ = bringup_setup
    device.inject_bad_temp = True  # Sends 85.0°C sentinel

    res = runner.run_stage1(required_clean_reads=10, max_attempts=15)
    assert res.passed is False
    assert res.details["consecutive_clean"] == 0
    assert res.details["glitch_count"] > 0


def test_stage2_calibration_success(bringup_setup) -> None:
    runner, device, _ = bringup_setup
    res = runner.run_stage2()
    assert res.passed is True
    assert res.details["shunt_ohm"] == 0.100
    assert res.details["bus_v_in_range"] is True
    assert res.details["power_calc_consistent"] is True


def test_stage2_calibration_fails_on_zero_or_negative_shunt(bringup_setup) -> None:
    runner, device, cfg = bringup_setup
    bad_cfg = _mock_config(shunt_ohm=0.0)
    bad_runner = BringupRunner(plant=runner.plant, config=bad_cfg, tariff=runner.tariff)

    res = bad_runner.run_stage2()
    assert res.passed is False
    assert "Invalid shunt_ohm" in res.summary


def test_stage3_open_loop_stepping_tracks_power(bringup_setup) -> None:
    runner, device, _ = bringup_setup
    res = runner.run_stage3(duty_steps=(0.0, 0.25, 0.50, 0.0), samples_per_step=2)
    assert res.passed is True
    assert res.details["power_monotonic"] is True
    # Actuator must be restored to 0.0
    assert device.pwm_duty == 0.0


def test_stage3_open_loop_aborts_on_emergency_temperature(bringup_setup) -> None:
    runner, device, _ = bringup_setup
    device.temp_c = 32.0  # Above max_temp_c (30°C)

    res = runner.run_stage3(duty_steps=(0.0, 0.5), samples_per_step=1)
    assert res.passed is False
    assert "Thermal emergency trip" in res.summary
    assert device.pwm_duty == 0.0


def test_stage4_shadow_mode_invariant_physical_zero(bringup_setup) -> None:
    runner, device, _ = bringup_setup
    res = runner.run_stage4(steps=10)
    assert res.passed is True
    assert res.details["all_physical_zero"] is True
    assert device.pwm_duty == 0.0


def test_stage5_closed_loop_executes_under_supervisor(bringup_setup) -> None:
    runner, device, _ = bringup_setup
    res = runner.run_stage5(steps=10)
    assert res.passed is True
    assert res.details["violations"] == 0
    assert res.details["closed_loop_steps"] == 10
    # Safe shutdown restores 0.0
    assert device.pwm_duty == 0.0


def test_run_all_halts_on_early_stage_failure(bringup_setup) -> None:
    runner, device, _ = bringup_setup
    device.inject_bad_temp = True  # Breaks Stage 1

    report = runner.run_all()
    assert report.all_passed is False
    assert "stage1" in report.results
    assert report.results["stage1"].passed is False
    # Subsequent stages should NOT have run
    assert "stage2" not in report.results
    assert "stage5" not in report.results


def test_bringup_report_formatting_and_json(bringup_setup) -> None:
    runner, device, _ = bringup_setup
    report = runner.run_all()
    assert report.all_passed is True

    # Check JSON export
    raw_json = report.to_json()
    parsed = json.loads(raw_json)
    assert parsed["all_passed"] is True
    assert parsed["plant_source"] == "hardware"
    assert "stage1" in parsed["results"]
    assert "stage5" in parsed["results"]

    # Check text report
    text = report.to_text()
    assert "AERVYRA HARDWARE BRING-UP PROTOCOL REPORT" in text
    assert "PASSED [READY FOR CLOSED LOOP]" in text
    assert "[PASS] Stage 1: Read-Only Sensor Verification" in text
