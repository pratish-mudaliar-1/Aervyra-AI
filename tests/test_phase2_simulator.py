"""
tests/test_phase2_simulator.py
------------------------------
Phase 2 gate tests — Simulator (plant/sim.py).

Tests that must PASS for the Phase 2 gate (simulator half):
  1.  Simulator implements PlantInterface (isinstance check).
  2.  Every Reading carries source = DataSource.SIMULATOR.
  3.  Step response matches the analytic solution within Euler-error tolerance.
  4.  DS18B20 quantisation: temperature values are multiples of 0.0625 °C.
  5.  Glitch rate is respected (binomial bounds, 2000-step run).
  6.  Packet drop rate is respected (binomial bounds, 2000-step run).
  7.  Dropped packets have all valid_flags False (except ts_ok).
  8.  Command duty stored: after send(), the next read uses the new duty.
  9.  Min ON-time enforced: turning OFF too early returns Ack(accepted=False).
 10.  Min OFF-time enforced: turning ON too early returns Ack(accepted=False).
 11.  Closed simulator: heartbeat returns HEARTBEAT_LOST.
 12.  Closed simulator: send returns Ack(accepted=False).
 13.  Ambient profile from CSV is loaded and interpolated correctly.
 14.  Sequence numbers are monotonically increasing.
 15.  Zero-noise zero-glitch run: true temperature matches Euler ODE exactly.

Run with:   pytest tests/test_phase2_simulator.py -v
"""

from __future__ import annotations

import csv
import textwrap
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from aervyra.interfaces import Command, DataSource, LinkState, PlantInterface
from aervyra.plant.sim import Simulator, analytic_step_response, quantise_ds18b20


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------


def _filled_config_text(
    *,
    noise_std_c: float = 0.0,
    glitch_rate: float = 0.0,
    packet_drop_rate: float = 0.0,
    latency_s: float = 0.0,
    true_r: float = 5.0,
    true_c: float = 500.0,
    true_k: float = 1.0,
    p_max_w: float = 10.0,
    ambient_temp_c: float = 25.0,
    min_on_time_s: float = 60.0,
    min_off_time_s: float = 60.0,
    control_period_s: float = 60.0,
) -> str:
    return textwrap.dedent(f"""\
        project_name: "Test"
        run_id_prefix: "run"
        control_period_s: {control_period_s}
        comfort:
          temp_low_c: 18.0
          temp_high_c: 26.0
        safety:
          max_pwm_duty: 1.0
          max_temp_c: 30.0
          min_on_time_s: {min_on_time_s}
          min_off_time_s: {min_off_time_s}
          max_ramp_duty_per_step: 0.2
          heartbeat_timeout_s: 10.0
          recovery_good_heartbeats: 5
          time_to_safe_state_s: 30.0
        sensor:
          ds18b20_reject_values: [85.0, -127.0]
          ds18b20_min_c: -55.0
          ds18b20_max_c: 125.0
          dht22_min_humidity: 0.0
          dht22_max_humidity: 100.0
          max_bad_reads_before_fault: 3
          max_seq_gap: 10
          max_stale_ts_s: 120.0
        ina226:
          shunt_ohm: 0.010
          max_bus_v: 36.0
          max_shunt_mv: 81.92
        model:
          r_min: 1.0
          r_max: 50.0
          c_min: 100.0
          c_max: 10000.0
          q_internal_min_w: 0.0
          q_internal_max_w: 500.0
          window_size_steps: 60
          forgetting_factor: 0.95
          residual_drift_threshold_c: 2.0
          excitation_amplitude_min: 0.3
        optimiser:
          horizon_steps: 48
          control_period_s: {control_period_s}
          method: "SLSQP"
          max_iterations: 500
        mv:
          cv_rmse_max_pct: 30.0
          nmbe_max_pct: 10.0
        logging:
          db_path: "data/test.db"
          csv_dir: "data/csv"
          log_level: "INFO"
        simulator:
          true_r: {true_r}
          true_c: {true_c}
          true_k: {true_k}
          p_max_w: {p_max_w}
          noise_std_c: {noise_std_c}
          ambient_temp_c: {ambient_temp_c}
          glitch_rate: {glitch_rate}
          packet_drop_rate: {packet_drop_rate}
          latency_s: {latency_s}
          ambient_profile_path: null
    """)


def _load_cfg(tmp_path: Path, **kwargs) -> "AervyraConfig":
    from aervyra.config import load_config
    p = tmp_path / "cfg.yaml"
    p.write_text(_filled_config_text(**kwargs), encoding="utf-8")
    return load_config(p)


def _now_seq() -> int:
    """Return a simple monotonic sequence counter for commands."""
    _now_seq.counter = getattr(_now_seq, "counter", 0) + 1
    return _now_seq.counter


def _cmd(duty: float, seq: int | None = None) -> Command:
    s = seq if seq is not None else _now_seq()
    return Command(ts=datetime.now(timezone.utc), seq=s, pwm_duty=duty)


# ---------------------------------------------------------------------------
# 1. PlantInterface implementation
# ---------------------------------------------------------------------------


def test_simulator_is_plant_interface(tmp_path: Path) -> None:
    cfg = _load_cfg(tmp_path)
    sim = Simulator(cfg)
    assert isinstance(sim, PlantInterface)
    sim.close()


# ---------------------------------------------------------------------------
# 2. Every reading is labelled SIMULATOR
# ---------------------------------------------------------------------------


def test_every_reading_is_simulator(tmp_path: Path) -> None:
    cfg = _load_cfg(tmp_path, packet_drop_rate=0.0)
    sim = Simulator(cfg, seed=0)
    for _ in range(10):
        r = sim.read()
        assert r.source == DataSource.SIMULATOR, f"Expected SIMULATOR, got {r.source}"
    sim.close()


# ---------------------------------------------------------------------------
# 3. Step response matches analytic solution
# ---------------------------------------------------------------------------


def test_step_response_matches_analytic(tmp_path: Path) -> None:
    """
    With zero noise, glitches and drops, the Euler ODE must match the
    analytic solution within a tolerance set by the Euler discretisation error.

    The Euler error per step is O(dt²). For dt=60s, τ=2500s, the relative
    error per step is (dt/τ)² ≈ 5.8e-4. Over 100 steps, RMSE ≤ 0.5 °C
    is a generous but physically sound threshold.
    """
    R, C, k, P = 5.0, 500.0, 1.0, 10.0
    T_amb = 30.0
    T_0 = 22.0
    dt = 60.0
    u = 0.8
    N = 100

    cfg = _load_cfg(
        tmp_path,
        noise_std_c=0.0,
        glitch_rate=0.0,
        packet_drop_rate=0.0,
        true_r=R, true_c=C, true_k=k, p_max_w=P,
        ambient_temp_c=T_amb,
        control_period_s=dt,
    )

    sim = Simulator(cfg, seed=1, t_box_init=T_0)
    # Must satisfy min_off_time before first ON command (simulator starts in OFF state)
    sim.set_state_since_steps(100)
    ack = sim.send(_cmd(u, seq=1))
    assert ack.accepted, f"Command rejected unexpectedly: {ack.reason}"
    # Now also satisfy min_on_time for subsequent transitions
    sim.set_state_since_steps(100)

    t_array = np.arange(1, N + 1) * dt  # time after first read
    analytic = analytic_step_response(
        t_0=T_0, t_amb=T_amb, u=u,
        true_r=R, true_c=C, true_k=k, p_max_w=P,
        t_array=t_array,
    )

    simulated = np.zeros(N)
    for i in range(N):
        r = sim.read()
        simulated[i] = r.temp_c  # zero noise → quantised but negligible (step=0.0625)

    rmse = float(np.sqrt(np.mean((simulated - analytic) ** 2)))
    assert rmse < 0.5, (
        f"Step-response RMSE={rmse:.4f} °C exceeds 0.5 °C tolerance. "
        f"Euler integration may be wrong."
    )

    sim.close()


# ---------------------------------------------------------------------------
# 4. DS18B20 quantisation
# ---------------------------------------------------------------------------


def test_ds18b20_quantisation_step_size() -> None:
    """All quantised values must be multiples of 0.0625."""
    step = 0.0625
    for raw in [22.03, -3.7, 100.0, 0.0, 18.999, 25.125]:
        q = quantise_ds18b20(raw)
        remainder = q % step
        assert abs(remainder) < 1e-9 or abs(remainder - step) < 1e-9, (
            f"quantise_ds18b20({raw}) = {q} is not a multiple of {step}"
        )


def test_readings_are_quantised(tmp_path: Path) -> None:
    """Zero-noise readings must have temperatures that are 0.0625 °C multiples."""
    cfg = _load_cfg(tmp_path, noise_std_c=0.0, glitch_rate=0.0, packet_drop_rate=0.0)
    sim = Simulator(cfg, seed=2)
    step = 0.0625
    for _ in range(20):
        r = sim.read()
        remainder = r.temp_c % step
        assert abs(remainder) < 1e-9 or abs(remainder - step) < 1e-9, (
            f"temp_c={r.temp_c} is not a 0.0625 °C multiple"
        )
    sim.close()


# ---------------------------------------------------------------------------
# 5. Glitch rate
# ---------------------------------------------------------------------------


def test_glitch_rate_within_binomial_bounds(tmp_path: Path) -> None:
    """
    Over N=2000 steps, observed glitch count must fall within ±5σ of the
    expected count (binomial distribution, very conservative bound).
    No scipy.stats needed — the ±5σ check uses only math.sqrt.
    """
    p_glitch = 0.05
    N = 2000
    cfg = _load_cfg(
        tmp_path,
        noise_std_c=0.0,
        glitch_rate=p_glitch,
        packet_drop_rate=0.0,
    )
    sim = Simulator(cfg, seed=3)
    sentinels = {85.0, -127.0}
    glitch_count = sum(1 for _ in range(N) if sim.read().temp_c in sentinels)
    sim.close()

    expected = N * p_glitch
    std = math.sqrt(N * p_glitch * (1 - p_glitch))
    assert abs(glitch_count - expected) < 5 * std, (
        f"Glitch count {glitch_count} is more than 5σ from expected {expected:.0f} "
        f"(σ={std:.1f}). glitch_rate may not be implemented correctly."
    )


# ---------------------------------------------------------------------------
# 6. Packet drop rate
# ---------------------------------------------------------------------------


def test_packet_drop_rate_within_binomial_bounds(tmp_path: Path) -> None:
    """Observed drop count must be within 5σ of expected."""
    p_drop = 0.08
    N = 2000
    cfg = _load_cfg(
        tmp_path,
        noise_std_c=0.0,
        glitch_rate=0.0,
        packet_drop_rate=p_drop,
    )
    sim = Simulator(cfg, seed=4)
    drop_count = sum(
        1 for _ in range(N) if not sim.read().valid_flags.get("bus_v_ok", True)
    )
    sim.close()

    expected = N * p_drop
    std = math.sqrt(N * p_drop * (1 - p_drop))
    assert abs(drop_count - expected) < 5 * std, (
        f"Drop count {drop_count} is more than 5σ from expected {expected:.0f} "
        f"(σ={std:.1f})."
    )


# ---------------------------------------------------------------------------
# 7. Dropped packets have all invalid flags (except ts_ok)
# ---------------------------------------------------------------------------


def test_dropped_packet_flags(tmp_path: Path) -> None:
    """With drop rate = 1.0, every packet is dropped and all physics flags False."""
    cfg = _load_cfg(tmp_path, packet_drop_rate=1.0)
    sim = Simulator(cfg, seed=5)
    physics_flags = ["temp_ok", "humidity_ok", "bus_v_ok", "current_ok", "power_ok"]
    for _ in range(10):
        r = sim.read()
        for flag in physics_flags:
            assert not r.valid_flags[flag], (
                f"Expected {flag}=False on dropped packet, got True"
            )
        assert r.source == DataSource.SIMULATOR
    sim.close()


# ---------------------------------------------------------------------------
# 8. Command duty stored correctly
# ---------------------------------------------------------------------------


def test_duty_change_affects_temperature_trajectory(tmp_path: Path) -> None:
    """
    With u=0 (off), T must drift toward ambient.
    With u=1 (max cooling), T must cool faster.
    The trajectories must differ after several steps.
    """
    R, C, k, P, T_amb, T_0 = 5.0, 500.0, 1.0, 10.0, 30.0, 22.0
    dt = 60.0
    N = 20

    cfg = _load_cfg(
        tmp_path, noise_std_c=0.0, glitch_rate=0.0, packet_drop_rate=0.0,
        true_r=R, true_c=C, true_k=k, p_max_w=P, ambient_temp_c=T_amb,
        control_period_s=dt,
    )

    # Run with u=0 (no cooling)
    sim_off = Simulator(cfg, seed=6, t_box_init=T_0)
    sim_off.send(_cmd(0.0, seq=1))
    temps_off = [sim_off.read().temp_c for _ in range(N)]
    sim_off.close()

    # Run with u=1 (full cooling)
    sim_on = Simulator(cfg, seed=7, t_box_init=T_0)
    sim_on.set_state_since_steps(100)  # satisfy min_off_time before first ON
    sim_on.send(_cmd(1.0, seq=2))
    sim_on.set_state_since_steps(100)  # satisfy min_on_time for future transitions
    temps_on = [sim_on.read().temp_c for _ in range(N)]
    sim_on.close()

    # With cooling ON, temperature must be lower after N steps
    assert temps_on[-1] < temps_off[-1], (
        f"Expected cooled temp ({temps_on[-1]:.3f}) < uncooled temp ({temps_off[-1]:.3f})"
    )


# ---------------------------------------------------------------------------
# 9 & 10. Minimum run-time enforcement
# ---------------------------------------------------------------------------


def test_min_on_time_enforced(tmp_path: Path) -> None:
    """Turning OFF immediately after turning ON must be rejected."""
    cfg = _load_cfg(tmp_path, min_on_time_s=120.0, control_period_s=60.0)
    sim = Simulator(cfg, seed=8)

    # Bypass min_off_time so the initial ON is accepted
    sim.set_state_since_steps(100)

    # Turn ON
    ack_on = sim.send(_cmd(0.8, seq=1))
    assert ack_on.accepted, f"Initial ON should be accepted, got: {ack_on.reason}"

    # Immediately try to turn OFF (only 0 steps elapsed, need ≥2 for 120s/60s)
    ack_off = sim.send(_cmd(0.0, seq=2))
    assert not ack_off.accepted, (
        "Turning OFF immediately after ON should be rejected (min_on_time not met)"
    )
    assert "Min ON" in ack_off.reason or "min" in ack_off.reason.lower()
    sim.close()


def test_min_off_time_enforced(tmp_path: Path) -> None:
    """Turning ON immediately after turning OFF must be rejected."""
    cfg = _load_cfg(tmp_path, min_off_time_s=120.0, control_period_s=60.0)
    sim = Simulator(cfg, seed=9)

    # Start OFF, wait enough steps, turn OFF → then try ON immediately
    sim.set_state_since_steps(100)  # pretend we've been off a long time
    ack_on = sim.send(_cmd(0.5, seq=3))  # turn ON first time
    assert ack_on.accepted

    # Burn through enough steps for min_on_time (default 60s / 60s = 1 step)
    sim.set_state_since_steps(100)
    ack_off = sim.send(_cmd(0.0, seq=4))  # turn OFF
    assert ack_off.accepted

    # Immediately try to turn ON again (0 steps elapsed in OFF state)
    ack_on2 = sim.send(_cmd(0.5, seq=5))
    assert not ack_on2.accepted, (
        "Turning ON immediately after OFF should be rejected (min_off_time not met)"
    )
    assert "Min OFF" in ack_on2.reason or "min" in ack_on2.reason.lower()
    sim.close()


# ---------------------------------------------------------------------------
# 11 & 12. Closed simulator
# ---------------------------------------------------------------------------


def test_closed_simulator_heartbeat(tmp_path: Path) -> None:
    cfg = _load_cfg(tmp_path)
    sim = Simulator(cfg)
    sim.close()
    assert sim.heartbeat() == LinkState.HEARTBEAT_LOST


def test_closed_simulator_send(tmp_path: Path) -> None:
    cfg = _load_cfg(tmp_path)
    sim = Simulator(cfg)
    sim.close()
    ack = sim.send(_cmd(0.5, seq=99))
    assert not ack.accepted
    assert "closed" in ack.reason.lower()


def test_close_is_idempotent(tmp_path: Path) -> None:
    cfg = _load_cfg(tmp_path)
    sim = Simulator(cfg)
    sim.close()
    sim.close()  # must not raise


# ---------------------------------------------------------------------------
# 13. Ambient profile from CSV
# ---------------------------------------------------------------------------


def test_ambient_profile_loaded_and_interpolated(tmp_path: Path) -> None:
    """
    With a CSV profile that goes 20 → 30 °C over 600 s,
    the simulator's ambient at t=300s should be ≈ 25 °C.
    """
    import textwrap as tw
    profile = tmp_path / "ambient.csv"
    profile.write_text(
        tw.dedent("""\
            time_s,temp_c
            0,20.0
            600,30.0
        """),
        encoding="utf-8",
    )

    cfg_text = _filled_config_text(
        noise_std_c=0.0, glitch_rate=0.0, packet_drop_rate=0.0,
        ambient_temp_c=25.0,
        control_period_s=60.0,
        true_r=5.0, true_c=500.0, true_k=1.0, p_max_w=10.0,
    ).replace("ambient_profile_path: null", f"ambient_profile_path: {profile.as_posix()!r}")

    from aervyra.config import load_config
    cfg_file = tmp_path / "cfg_profile.yaml"
    cfg_file.write_text(cfg_text, encoding="utf-8")
    cfg = load_config(cfg_file)

    sim = Simulator(cfg, seed=10, t_box_init=25.0)
    # Run 5 steps (5 × 60s = 300s) — ambient should be ≈ 25 °C at t=300s
    for _ in range(5):
        sim.read()

    # Access the internal ambient at current sim time (300 s → interp ≈ 25 °C)
    amb = sim._get_ambient(300.0)
    assert abs(amb - 25.0) < 0.5, f"Expected ambient ≈ 25 °C at t=300s, got {amb}"
    sim.close()


# ---------------------------------------------------------------------------
# 14. Sequence numbers are monotonically increasing
# ---------------------------------------------------------------------------


def test_sequence_numbers_monotonic(tmp_path: Path) -> None:
    cfg = _load_cfg(tmp_path, packet_drop_rate=0.0)
    sim = Simulator(cfg, seed=11)
    seqs = [sim.read().seq for _ in range(20)]
    for i in range(1, len(seqs)):
        assert seqs[i] > seqs[i - 1], (
            f"Sequence number went backwards: seqs[{i}]={seqs[i]} ≤ seqs[{i-1}]={seqs[i-1]}"
        )
    sim.close()


# ---------------------------------------------------------------------------
# 15. Zero-noise run: T_box matches Euler ODE (internal state = public read)
# ---------------------------------------------------------------------------


def test_zero_noise_temperature_deterministic(tmp_path: Path) -> None:
    """
    With zero noise + no glitch + no drop, temp_c (after dequantisation
    rounding) must equal the true box temp rounded to 0.0625 °C.
    """
    from aervyra.plant.sim import quantise_ds18b20
    cfg = _load_cfg(
        tmp_path,
        noise_std_c=0.0,
        glitch_rate=0.0,
        packet_drop_rate=0.0,
        true_r=5.0, true_c=500.0, true_k=1.0, p_max_w=10.0,
        ambient_temp_c=25.0,
        control_period_s=60.0,
    )
    sim = Simulator(cfg, seed=12, t_box_init=22.0)
    sim.send(_cmd(0.0, seq=1))  # duty=0, just observe drift

    for _ in range(10):
        r = sim.read()
        expected_q = quantise_ds18b20(sim.T_box)  # T_box is already advanced
        # Allow ±0.0625 for floating-point edge cases at quantisation boundary
        assert abs(r.temp_c - expected_q) < 0.063, (
            f"Mismatch: reading.temp_c={r.temp_c} expected≈{expected_q}"
        )
    sim.close()
