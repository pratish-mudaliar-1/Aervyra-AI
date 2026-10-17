#!/usr/bin/env python3
"""
scripts/bringup.py
------------------
Interactive CLI runner for the Aervyra 5-Stage Hardware Bring-Up Protocol.

Usage:
    # Dry run using software loopback emulator:
    python scripts/bringup.py --loopback

    # Physical hardware bring-up on COM3:
    python scripts/bringup.py --port COM3 --baud 115200

    # Run specific stage only:
    python scripts/bringup.py --loopback --stage 1
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

# Add project root to sys.path
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from aervyra.bringup import BringupRunner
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
from aervyra.plant.loopback import LoopbackDevice, LoopbackSerialPort
from aervyra.plant.serial_plant import SerialPlant
from aervyra.tariff import TariffConfig, load_tariff


def _create_default_config() -> AervyraConfig:
    return AervyraConfig(
        project_name="Aervyra",
        run_id_prefix="bringup",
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
        serial=SerialConfig(port="COM3", baud_rate=115200, timeout_s=2.0, reconnect_interval_s=5.0, max_reconnect_attempts=3),
    )


def _create_mock_tariff() -> TariffConfig:
    tariff_path = _REPO_ROOT / "configs" / "tariff.yaml"
    if tariff_path.exists():
        try:
            return load_tariff(tariff_path)
        except Exception:
            pass
    # Minimal fallback TariffConfig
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Aervyra 5-Stage Hardware Bring-Up CLI")
    parser.add_argument("--port", type=str, default="COM3", help="Serial port (e.g. COM3 or /dev/ttyUSB0)")
    parser.add_argument("--baud", type=int, default=115200, help="Baud rate (default: 115200)")
    parser.add_argument("--loopback", action="store_true", help="Run with software loopback device instead of physical port")
    parser.add_argument("--stage", type=str, default="all", help="Stage to execute: 1, 2, 3, 4, 5, or all (default: all)")
    parser.add_argument("--output-dir", type=str, default="data/bringup", help="Directory to save report artifacts")
    args = parser.parse_args()

    cfg = _create_default_config()
    tariff = _create_mock_tariff()

    loopback_stop_event = threading.Event()

    if args.loopback:
        port_stream = LoopbackSerialPort(timeout=1.0)
        device = LoopbackDevice(port_stream)
        plant = SerialPlant(port="LOOPBACK", baud_rate=args.baud, timeout_s=1.0, serial_stream=port_stream)

        # Background thread to simulate ESP32 loop
        def device_loop() -> None:
            while not loopback_stop_event.is_set():
                device.process_incoming()
                device.send_telemetry()
                time.sleep(0.05)

        t = threading.Thread(target=device_loop, daemon=True)
        t.start()
    else:
        plant = SerialPlant(port=args.port, baud_rate=args.baud, timeout_s=2.0)
        if not plant.connect():
            print(f"[ERROR] Failed to connect to serial port {args.port} at {args.baud} baud.")
            return 1

    runner = BringupRunner(plant=plant, config=cfg, tariff=tariff)

    print("\n=======================================================")
    print("       AERVYRA HARDWARE BRING-UP PROTOCOL")
    print("=======================================================")
    print(f"Target: {'Software Loopback Device' if args.loopback else f'Serial Port {args.port}'}")
    print(f"Stage:  {args.stage.upper()}\n")

    try:
        if args.stage == "1":
            res = runner.run_stage1()
            print(f"[{'PASS' if res.passed else 'FAIL'}] {res.stage.value}: {res.summary}")
            return 0 if res.passed else 1
        elif args.stage == "2":
            res = runner.run_stage2()
            print(f"[{'PASS' if res.passed else 'FAIL'}] {res.stage.value}: {res.summary}")
            return 0 if res.passed else 1
        elif args.stage == "3":
            res = runner.run_stage3()
            print(f"[{'PASS' if res.passed else 'FAIL'}] {res.stage.value}: {res.summary}")
            return 0 if res.passed else 1
        elif args.stage == "4":
            res = runner.run_stage4()
            print(f"[{'PASS' if res.passed else 'FAIL'}] {res.stage.value}: {res.summary}")
            return 0 if res.passed else 1
        elif args.stage == "5":
            res = runner.run_stage5()
            print(f"[{'PASS' if res.passed else 'FAIL'}] {res.stage.value}: {res.summary}")
            return 0 if res.passed else 1
        else:
            report = runner.run_all()
            print(report.to_text())

            out_dir = Path(args.output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            report_txt = out_dir / "bringup_report.txt"
            report_json = out_dir / "bringup_report.json"
            report_txt.write_text(report.to_text(), encoding="utf-8")
            report_json.write_text(report.to_json(), encoding="utf-8")
            print(f"\n[REPORT SAVED] {report_txt.resolve()}")

            return 0 if report.all_passed else 1
    finally:
        loopback_stop_event.set()
        plant.close()


if __name__ == "__main__":
    sys.exit(main())
