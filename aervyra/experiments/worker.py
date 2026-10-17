"""
aervyra/experiments/worker.py
-----------------------------
Detached background runner for simulated experiment execution.
Isolated in the experiments package so API route modules never directly
reference plant or actuation symbols.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

from aervyra.agent import Agent
from aervyra.config import AervyraConfig, load_config
from aervyra.plant.sim import Simulator

logger = logging.getLogger(__name__)

_stop_events: dict[str, threading.Event] = {}
_threads: dict[str, threading.Thread] = {}
_lock = threading.Lock()


def run_simulation_job(
    db_path: str,
    run_id: str,
    steps: int = 50,
    ambient_temp_c: float = 32.0,
    config_path: str = "configs/default.yaml",
) -> None:
    """Synchronous simulation execution loop."""
    stop_event = _stop_events.get(run_id)

    try:
        cfg = load_config(config_path)
    except Exception:
        from aervyra.config import (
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

        cfg = AervyraConfig(
            project_name="Aervyra-Sim",
            run_id_prefix="sim",
            control_period_s=10.0,
            comfort=ComfortConfig(temp_low_c=18.0, temp_high_c=26.0),
            safety=SafetyConfig(
                max_pwm_duty=1.0,
                max_temp_c=35.0,
                min_on_time_s=0.0,
                min_off_time_s=0.0,
                max_ramp_duty_per_step=1.0,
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
            ina226=Ina226Config(shunt_ohm=0.1, max_bus_v=36.0, max_shunt_mv=81.92),
            simulator=SimulatorConfig(
                ambient_temp_c=ambient_temp_c,
                initial_temp_c=24.0,
                true_r=5.0,
                true_c=500.0,
                true_k=1.0,
                p_max_w=36.0,
            ),
            model=ModelConfig(
                r_min=0.5,
                r_max=20.0,
                c_min=100.0,
                c_max=50000.0,
                window_size_steps=20,
            ),
            optimiser=OptimiserConfig(),
            mv=MvConfig(),
            logging=LoggingConfig(db_path=db_path),
        )



    # Override db_path and ambient temp
    cfg.logging.db_path = db_path
    cfg.simulator.ambient_temp_c = ambient_temp_c

    plant = Simulator(cfg)

    from aervyra.tariff import TariffConfig
    tariff = TariffConfig({
        "version": "sim-2026",
        "effective_date": "2026-01-01",
        "source_url": "http://example.com/sim",
        "licensee": "MSEDCL",
        "energy_charge_rs_per_kwh": 8.50,
        "tod_windows": [
            {"name": "off_peak", "start_h": 0, "end_h": 9, "tod_fraction": -0.20},
            {"name": "solar", "start_h": 9, "end_h": 17, "tod_fraction": 0.0},
            {"name": "evening_peak", "start_h": 17, "end_h": 24, "tod_fraction": 0.25},
        ],
        "peak_demand_charge_rs_per_kva_month": 100.0,
        "flat_mode": True,
    })

    with Agent(plant, cfg, tariff, run_id=run_id) as agent:
        for _ in range(steps):
            if stop_event and stop_event.is_set():
                logger.info("Experiment '%s' received stop signal.", run_id)
                break
            agent.step()



def start_simulated_run(
    db_path: str,
    run_id: str,
    steps: int = 50,
    ambient_temp_c: float = 32.0,
    config_path: str = "configs/default.yaml",
) -> None:
    """Launch simulation in a dedicated background worker thread."""
    with _lock:
        stop_event = threading.Event()
        _stop_events[run_id] = stop_event
        thread = threading.Thread(
            target=run_simulation_job,
            args=(db_path, run_id, steps, ambient_temp_c, config_path),
            daemon=True,
            name=f"sim-worker-{run_id}",
        )
        _threads[run_id] = thread
        thread.start()


def stop_simulated_run(run_id: str) -> bool:
    """Signal a running simulated experiment to halt gracefully."""
    with _lock:
        stop_event = _stop_events.get(run_id)
        if stop_event:
            stop_event.set()
            return True
        return False


def is_run_active(run_id: str) -> bool:
    """Check if simulation thread is still active."""
    with _lock:
        thread = _threads.get(run_id)
        return thread is not None and thread.is_alive()
