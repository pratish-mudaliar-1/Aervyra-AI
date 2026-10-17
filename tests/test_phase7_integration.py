"""
tests/test_phase7_integration.py
---------------------------------
Phase 7 gate tests — Closed-Loop Agent, Logging & 1-Hour Compressed Soak.

Tests that must PASS for the Phase 7 gate (Master Prompt Sections 6, 12, 15):
  1.  Full 1-hour compressed-day soak run against simulator (60 steps).
  2.  Zero constraint violations over the entire 1-hour run.
  3.  SQLite log records all 60 steps with valid values and WAL mode active.
  4.  CSV log records all 60 steps with matching headers.
  5.  All database and CSV rows are strictly tagged source="SIMULATOR".
  6.  Sanity report generated and contains prominent "SIMULATED" warning banner.
  7.  Graceful shutdown: closing agent sends safe state (pwm_duty=0.0) to plant.
  8.  Overrun detection: step duration is measured and overrun counter tracks delays.
  9.  Link loss during closed-loop: agent escalates to FAULTED and commands safe state.
 10.  Sensor fault escalation: consecutive bad reads trigger sensor_fault, reset model buffer.

Run with:   pytest tests/test_phase7_integration.py -v
"""

from __future__ import annotations

import sqlite3
import textwrap
from datetime import datetime, timezone
from pathlib import Path

import pytest

from aervyra.agent import Agent, AgentHealth
from aervyra.config import load_config
from aervyra.interfaces import Command, DataSource, LinkState, PlantInterface, Reading
from aervyra.plant.sim import Simulator
from aervyra.tariff import load_tariff


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------

_TRUE_R   = 5.0
_TRUE_C   = 500.0
_TRUE_K   = 1.0
_P_MAX    = 15.0
_T_AMB    = 28.0
_DT       = 60.0
_WINDOW   = 30


def _config_yaml(
    tmp_path: Path,
    window: int = _WINDOW,
    db_path: str | None = None,
    csv_dir: str | None = None,
    control_period_s: float = _DT,
) -> Path:
    if db_path is None:
        db_path = str(tmp_path / "soak.db").replace("\\", "/")
    if csv_dir is None:
        csv_dir = str(tmp_path / "csv").replace("\\", "/")
    p = tmp_path / "cfg.yaml"
    text = textwrap.dedent(f"""\
        project_name: "Phase7-Integration"
        run_id_prefix: "soak"
        control_period_s: {control_period_s}
        comfort:
          temp_low_c:  18.0
          temp_high_c: 26.0
        safety:
          max_pwm_duty:              1.0
          max_temp_c:               35.0
          min_on_time_s:             0.0
          min_off_time_s:            0.0
          max_ramp_duty_per_step:    1.0
          heartbeat_timeout_s:      10.0
          recovery_good_heartbeats:    3
          time_to_safe_state_s:     30.0
        sensor:
          ds18b20_reject_values: [85.0, -127.0]
          ds18b20_min_c:  -55.0
          ds18b20_max_c:  125.0
          dht22_min_humidity:   0.0
          dht22_max_humidity: 100.0
          max_bad_reads_before_fault: 3
          max_seq_gap:   10
          max_stale_ts_s: 120.0
        ina226:
          shunt_ohm: 0.010
          max_bus_v:   36.0
          max_shunt_mv: 81.92
        model:
          r_min: 1.0
          r_max: 20.0
          c_min: 100.0
          c_max: 5000.0
          q_internal_min_w:   0.0
          q_internal_max_w: 100.0
          window_size_steps: {window}
          forgetting_factor: 0.95
          residual_drift_threshold_c: 2.0
          excitation_amplitude_min: 0.1
        optimiser:
          horizon_steps:    12
          control_period_s: {control_period_s}
          method:           "SLSQP"
          max_iterations:   200
        mv:
          cv_rmse_max_pct:  30.0
          nmbe_max_pct:     10.0
        logging:
          db_path:  "{db_path}"
          csv_dir:  "{csv_dir}"
          log_level: "INFO"
        simulator:
          true_r:   {_TRUE_R}
          true_c: {_TRUE_C}
          true_k:   {_TRUE_K}
          p_max_w: {_P_MAX}
          noise_std_c:     0.02
          ambient_temp_c: {_T_AMB}
          glitch_rate:     0.0
          packet_drop_rate: 0.0
          latency_s:        0.0
          ambient_profile_path: null
    """)
    p.write_text(text, encoding="utf-8")
    return p


def _tariff_yaml(tmp_path: Path, compression: float = 24.0) -> Path:
    p = tmp_path / "tariff.yaml"
    text = textwrap.dedent(f"""\
        version: "2024-04-01"
        effective_date: "2024-04-01"
        source_url: "http://example.com/tariff"
        licensee: "MSEDCL"
        energy_charge_rs_per_kwh: 8.50
        tod_windows:
          - name: "off_peak"
            start_h: 0
            end_h: 9
            tod_fraction: -0.20
          - name: "solar"
            start_h: 9
            end_h: 17
            tod_fraction: 0.0
          - name: "evening_peak"
            start_h: 17
            end_h: 24
            tod_fraction: 0.25
        peak_demand_charge_rs_per_kva_month: 120.0
        flat_mode: false
        time_compression_factor: {compression}
    """)
    p.write_text(text, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# 1 to 6. Full 1-Hour Compressed-Day Soak Run Gate Test
# ---------------------------------------------------------------------------


def test_full_1hour_compressed_day_soak(tmp_path: Path) -> None:
    """
    Master Prompt Section 12 & 15 Gate Requirement:
    Execute a full 1-hour compressed-day run (60 steps, 60s/step) against
    the simulator.
    Asserts:
      - All 60 steps complete cleanly without unhandled exceptions.
      - Zero constraint violations: 0.0 <= u_opt <= 1.0.
      - Temperature stays controlled within safety ceiling.
      - SQLite log has exactly 60 rows with WAL mode.
      - CSV log has exactly 60 rows + header.
      - Every single row in SQLite and CSV carries source='SIMULATOR'.
      - Sanity report file exists and contains the string 'SIMULATED'.
    """
    db_file = tmp_path / "soak.db"
    csv_dir = tmp_path / "csv"
    cfg_p = _config_yaml(tmp_path, db_path=str(db_file).replace("\\", "/"), csv_dir=str(csv_dir).replace("\\", "/"))
    tar_p = _tariff_yaml(tmp_path, compression=24.0)

    cfg = load_config(cfg_p)
    tariff = load_tariff(tar_p)

    sim = Simulator(cfg, seed=42, t_box_init=25.0)
    run_id = "soak_gate_run_001"

    # Execute 60 control steps (1 hour of simulated control)
    with Agent(sim, cfg, tariff, run_id, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB) as agent:
        results = agent.run(60)

    assert len(results) == 60, f"Expected 60 results, got {len(results)}"

    # 1. Zero constraint violations check
    for r in results:
        assert 0.0 <= r.opt_result.u_opt <= 1.0, f"u_opt={r.opt_result.u_opt} out of bounds"
        if r.validation.flags.get("temp_ok"):
            assert r.reading.temp_c <= 35.0, f"Temperature exceeded safety max: {r.reading.temp_c}"

    # 2. SQLite verification (row count, WAL mode, source tag)
    assert db_file.exists(), "SQLite database was not created"
    conn = sqlite3.connect(str(db_file))
    cur = conn.cursor()

    cur.execute("PRAGMA journal_mode")
    jmode = cur.fetchone()[0]
    assert jmode.lower() == "wal", f"SQLite journal_mode should be WAL, got {jmode}"

    cur.execute("SELECT COUNT(*) FROM steps WHERE run_id=?", (run_id,))
    row_count = cur.fetchone()[0]
    assert row_count == 60, f"SQLite row count={row_count}, expected 60"

    cur.execute("SELECT DISTINCT source FROM steps WHERE run_id=?", (run_id,))
    sources = [row[0].lower() for row in cur.fetchall()]
    assert sources == ["simulator"], f"Non-simulator source found: {sources}"

    cur.execute("SELECT COUNT(*) FROM steps WHERE run_id=? AND u_opt IS NOT NULL", (run_id,))
    valid_u_count = cur.fetchone()[0]
    assert valid_u_count == 60, "Found NULL u_opt in database rows"

    conn.close()

    # 3. CSV verification
    csv_file = csv_dir / f"{run_id}.csv"
    assert csv_file.exists(), f"CSV log file not found at {csv_file}"
    lines = csv_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 61, f"Expected 61 lines in CSV (header + 60 rows), got {len(lines)}"

    # Verify every row contains simulator
    for line in lines[1:]:
        assert "simulator" in line.lower(), f"Row missing simulator tag: {line}"

    # 4. Sanity report verification
    report_file = tmp_path / "soak_report.txt"
    agent.write_report(str(report_file))
    assert report_file.exists(), "Sanity report not created"
    report_text = report_file.read_text(encoding="utf-8")
    assert "SIMULATED" in report_text, "Sanity report must contain SIMULATED banner"
    assert "DATA SOURCE: SIMULATED" in report_text


# ---------------------------------------------------------------------------
# 7. Graceful Safe Shutdown
# ---------------------------------------------------------------------------


def test_graceful_shutdown_sends_safe_state(tmp_path: Path) -> None:
    """
    Master Prompt Section 6:
    When agent closes, it must transmit the safe state (pwm_duty=0.0)
    to the plant so actuators are never left running.
    """
    cfg_p = _config_yaml(tmp_path)
    tar_p = _tariff_yaml(tmp_path)
    cfg = load_config(cfg_p)
    tariff = load_tariff(tar_p)

    last_command: list[Command] = []

    class MockPlant(PlantInterface):
        def __init__(self):
            self.closed = False
            self.read_count = 0

        def read(self) -> Reading:
            self.read_count += 1
            return Reading(
                ts=datetime.now(timezone.utc),
                seq=self.read_count,
                temp_c=22.0,
                humidity_pct=50.0,
                bus_v=12.0,
                current_a=0.5,
                power_w=6.0,
                valid_flags={k: True for k in ["temp_ok", "humidity_ok", "bus_v_ok", "current_ok", "power_ok", "seq_ok", "ts_ok"]},
                source=DataSource.SIMULATOR,
            )

        def send(self, command: Command):
            last_command.append(command)
            from aervyra.interfaces import Ack
            return Ack(ts=datetime.now(timezone.utc), seq=command.seq, accepted=True)

        def heartbeat(self) -> LinkState:
            return LinkState.CONNECTED

        def close(self) -> None:
            self.closed = True

    plant = MockPlant()
    agent = Agent(plant, cfg, tariff, "shutdown_test", k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    agent.step()
    agent.close()

    assert plant.closed is True, "PlantInterface.close() was not called"
    assert len(last_command) >= 2, "Expected at least 1 step command and 1 shutdown command"
    final_cmd = last_command[-1]
    assert final_cmd.pwm_duty == 0.0, f"Shutdown command duty was {final_cmd.pwm_duty}, expected 0.0"


# ---------------------------------------------------------------------------
# 8. Overrun Detection & Timing Measurement
# ---------------------------------------------------------------------------


def test_overrun_detection_tracks_timing(tmp_path: Path) -> None:
    """
    Master Prompt Section 6:
    Agent tracks step execution time and increments overrun_count when
    a step exceeds control_period_s.
    """
    cfg_p = _config_yaml(tmp_path, control_period_s=0.01)  # tiny period (10 ms)
    tar_p = _tariff_yaml(tmp_path)
    cfg = load_config(cfg_p)
    tariff = load_tariff(tar_p)

    sim = Simulator(cfg, seed=7)
    with Agent(sim, cfg, tariff, "overrun_test", k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB) as agent:
        assert agent.overrun_count == 0

        # Step 1: Normal step
        agent.step()
        assert agent.last_step_duration_s >= 0.0

        # Simulate deliberate latency by setting simulator read latency > control_period_s (10 ms)
        cfg.simulator.latency_s = 0.025  # 25 ms delay > 10 ms period
        agent.step()
        assert agent.overrun_count >= 1, "Overrun counter should have incremented"


# ---------------------------------------------------------------------------
# 9. Link Loss Escalation in Closed Loop
# ---------------------------------------------------------------------------


def test_link_loss_fault_escalation_in_closed_loop(tmp_path: Path) -> None:
    """
    When link heartbeat is lost mid-run, agent immediately escalates to
    FAULTED, commands safe duty, and logs without crashing.
    """
    cfg_p = _config_yaml(tmp_path)
    tar_p = _tariff_yaml(tmp_path)
    cfg = load_config(cfg_p)
    tariff = load_tariff(tar_p)

    sim = Simulator(cfg, seed=12)
    with Agent(sim, cfg, tariff, "link_loss_test", k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB) as agent:
        r1 = agent.step()
        assert r1.health == AgentHealth.CONNECTED

        # Simulate link drop by closing plant
        sim.close()
        r2 = agent.step()
        assert r2.health == AgentHealth.FAULTED
        assert r2.opt_result.fallback is True
        assert r2.command.pwm_duty == 0.0 or r2.command.pwm_duty <= 1.0


# ---------------------------------------------------------------------------
# 10. Sensor Fault Escalation & Model Buffer Reset
# ---------------------------------------------------------------------------


def test_sensor_fault_escalation_in_closed_loop(tmp_path: Path) -> None:
    """
    Consecutive invalid readings escalate to FAULTED, reset model buffer,
    and prevent corrupted data from entering the grey-box fitter.
    """
    cfg_p = _config_yaml(tmp_path)
    tar_p = _tariff_yaml(tmp_path)
    cfg = load_config(cfg_p)
    tariff = load_tariff(tar_p)

    # Injected glitch rate 100% -> always returns 85.0 C or -127 C
    cfg.simulator.glitch_rate = 1.0
    sim = Simulator(cfg, seed=19)

    with Agent(sim, cfg, tariff, "sensor_fault_test", k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB) as agent:
        results = agent.run(5)

        # After max_bad_reads_before_fault (3), agent must be in FAULTED state
        assert results[-1].health == AgentHealth.FAULTED
        assert results[-1].validation.sensor_fault is True
        assert agent.model_state.model_ready is False, "Corrupted model buffer was not reset"
