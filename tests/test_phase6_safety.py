"""
tests/test_phase6_safety.py
----------------------------
Phase 6 gate tests — SafetySupervisor and Link State Machine.

Tests that must PASS for the Phase 6 gate:
  1.  SafetySupervisor constructs and initialises in CONNECTED state.
  2.  Heartbeat success keeps state in CONNECTED.
  3.  Missed heartbeat transitions CONNECTED -> HEARTBEAT_LOST.
  4.  Timeout escalation: sustained loss beyond heartbeat_timeout_s -> LOCAL_THERMOSTAT.
  5.  Recovery requires exact recovery_good_heartbeats consecutive successful beats.
  6.  Intervening failed heartbeat resets recovery counter back to zero.
  7.  Fault injection marks fault timestamp and enters HEARTBEAT_LOST.
  8.  Safe duty policy: T_box > T_high commands max_pwm_duty.
  9.  Safe duty policy: T_box < T_low commands 0.0 duty.
 10.  Safe duty policy: in comfort band holds previous duty.
 11.  Time-to-safe-state measurement: measured and asserted <= time_to_safe_state_s.
 12.  Command clamp: duty ceiling enforced (max_pwm_duty).
 13.  Command clamp: emergency override when T_box > max_temp_c (safety_clamp=True).
 14.  Command clamp: ramp rate limit enforced (|u - u_prev| <= max_ramp).
 15.  Command clamp: min ON time constraint enforced (prevents switching OFF prematurely).
 16.  Command clamp: min OFF time constraint enforced (prevents switching ON prematurely).
 17.  Fault injection with simulated plant: link drop enters safe state within limit.
 18.  Fault injection with stuck sensor: sensor fault escalation enters safe state.

Run with:   pytest tests/test_phase6_safety.py -v
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aervyra.config import ComfortConfig, SafetyConfig
from aervyra.interfaces import LinkState
from aervyra.safety import ClampedCommand, SafetySupervisor


# ---------------------------------------------------------------------------
# Fixtures & Helpers
# ---------------------------------------------------------------------------


def _safety_cfg(
    max_pwm: float = 1.0,
    max_temp: float = 30.0,
    min_on_s: float = 60.0,
    min_off_s: float = 60.0,
    max_ramp: float = 0.2,
    heartbeat_timeout_s: float = 10.0,
    recovery_beats: int = 5,
    time_to_safe_state_s: float = 30.0,
) -> SafetyConfig:
    return SafetyConfig(
        max_pwm_duty=max_pwm,
        max_temp_c=max_temp,
        min_on_time_s=min_on_s,
        min_off_time_s=min_off_s,
        max_ramp_duty_per_step=max_ramp,
        heartbeat_timeout_s=heartbeat_timeout_s,
        recovery_good_heartbeats=recovery_beats,
        time_to_safe_state_s=time_to_safe_state_s,
    )


def _comfort_cfg(low: float = 18.0, high: float = 26.0) -> ComfortConfig:
    return ComfortConfig(temp_low_c=low, temp_high_c=high)


def _make_supervisor(
    heartbeat_timeout_s: float = 10.0,
    recovery_beats: int = 5,
    time_to_safe_state_s: float = 30.0,
    max_ramp: float = 0.2,
    min_on_s: float = 60.0,
    min_off_s: float = 60.0,
) -> SafetySupervisor:
    sc = _safety_cfg(
        heartbeat_timeout_s=heartbeat_timeout_s,
        recovery_beats=recovery_beats,
        time_to_safe_state_s=time_to_safe_state_s,
        max_ramp=max_ramp,
        min_on_s=min_on_s,
        min_off_s=min_off_s,
    )
    cc = _comfort_cfg()
    return SafetySupervisor(sc, cc)


# ---------------------------------------------------------------------------
# 1 & 2. Construction & Normal Connected State
# ---------------------------------------------------------------------------


def test_supervisor_initial_state_connected() -> None:
    sup = _make_supervisor()
    assert sup.link_state == LinkState.CONNECTED
    assert sup.consecutive_good_heartbeats == 0
    assert sup.consecutive_lost_heartbeats == 0


def test_heartbeat_success_maintains_connected() -> None:
    sup = _make_supervisor()
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)
    for i in range(10):
        st = sup.record_heartbeat(True, ts=t0 + timedelta(seconds=i))
        assert st == LinkState.CONNECTED
    assert sup.consecutive_good_heartbeats == 10
    assert sup.consecutive_lost_heartbeats == 0


# ---------------------------------------------------------------------------
# 3 & 4. Link State Machine Transitions & Timeout Escalation
# ---------------------------------------------------------------------------


def test_missed_heartbeat_transitions_to_heartbeat_lost() -> None:
    sup = _make_supervisor()
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)
    sup.record_heartbeat(True, ts=t0)
    st = sup.record_heartbeat(False, ts=t0 + timedelta(seconds=1))
    assert st == LinkState.HEARTBEAT_LOST
    assert sup.consecutive_lost_heartbeats == 1
    assert sup.consecutive_good_heartbeats == 0


def test_timeout_escalates_to_local_thermostat() -> None:
    timeout_s = 10.0
    sup = _make_supervisor(heartbeat_timeout_s=timeout_s)
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)

    # First missed heartbeat at t0
    st1 = sup.record_heartbeat(False, ts=t0)
    assert st1 == LinkState.HEARTBEAT_LOST

    # Before timeout (e.g. at 5 s)
    st2 = sup.record_heartbeat(False, ts=t0 + timedelta(seconds=5.0))
    assert st2 == LinkState.HEARTBEAT_LOST

    # Exactly at or after timeout (10 s)
    st3 = sup.record_heartbeat(False, ts=t0 + timedelta(seconds=timeout_s))
    assert st3 == LinkState.LOCAL_THERMOSTAT
    assert sup.link_state == LinkState.LOCAL_THERMOSTAT


# ---------------------------------------------------------------------------
# 5 & 6. Recovery Requires N Consecutive Good Heartbeats
# ---------------------------------------------------------------------------


def test_recovery_requires_exact_n_consecutive_beats() -> None:
    recovery_beats = 5
    sup = _make_supervisor(recovery_beats=recovery_beats)
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)

    # Drop link to HEARTBEAT_LOST
    sup.record_heartbeat(False, ts=t0)
    assert sup.link_state == LinkState.HEARTBEAT_LOST

    # Send N-1 good heartbeats — must NOT yet recover
    for i in range(1, recovery_beats):
        st = sup.record_heartbeat(True, ts=t0 + timedelta(seconds=i))
        assert st == LinkState.HEARTBEAT_LOST, (
            f"Premature recovery at beat {i} < {recovery_beats}"
        )

    # N-th good heartbeat triggers recovery to CONNECTED
    st_rec = sup.record_heartbeat(True, ts=t0 + timedelta(seconds=recovery_beats))
    assert st_rec == LinkState.CONNECTED
    assert sup.link_state == LinkState.CONNECTED


def test_intervening_failure_resets_recovery_counter() -> None:
    recovery_beats = 5
    sup = _make_supervisor(recovery_beats=recovery_beats)
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)

    sup.record_heartbeat(False, ts=t0)
    assert sup.link_state == LinkState.HEARTBEAT_LOST

    # 3 good beats
    for i in range(1, 4):
        sup.record_heartbeat(True, ts=t0 + timedelta(seconds=i))

    # Failure interrupts recovery
    sup.record_heartbeat(False, ts=t0 + timedelta(seconds=4))
    assert sup.consecutive_good_heartbeats == 0
    assert sup.link_state == LinkState.HEARTBEAT_LOST

    # Now need full N beats again
    for i in range(5, 5 + recovery_beats - 1):
        st = sup.record_heartbeat(True, ts=t0 + timedelta(seconds=i))
        assert st == LinkState.HEARTBEAT_LOST

    st_rec = sup.record_heartbeat(
        True, ts=t0 + timedelta(seconds=5 + recovery_beats - 1)
    )
    assert st_rec == LinkState.CONNECTED


# ---------------------------------------------------------------------------
# 7, 8, 9, 10. Fault Injection & Safe Duty Policy
# ---------------------------------------------------------------------------


def test_fault_injection_sets_heartbeat_lost() -> None:
    sup = _make_supervisor()
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)
    sup.inject_fault("link cable disconnected", ts=t0)
    assert sup.link_state == LinkState.HEARTBEAT_LOST


def test_safe_duty_too_hot_commands_max_cooling() -> None:
    sup = _make_supervisor()
    # T_box=28.0 > T_high=26.0
    safe_u = sup.get_safe_duty(T_box=28.0, u_prev=0.2)
    assert abs(safe_u - 1.0) < 1e-9


def test_safe_duty_too_cold_commands_zero_duty() -> None:
    sup = _make_supervisor()
    # T_box=16.0 < T_low=18.0
    safe_u = sup.get_safe_duty(T_box=16.0, u_prev=0.8)
    assert abs(safe_u - 0.0) < 1e-9


def test_safe_duty_in_comfort_holds_previous_duty() -> None:
    sup = _make_supervisor()
    # T_box=22.0 in [18, 26]
    u_prev = 0.45
    safe_u = sup.get_safe_duty(T_box=22.0, u_prev=u_prev)
    assert abs(safe_u - u_prev) < 1e-9


# ---------------------------------------------------------------------------
# 11. Time to Safe State Measurement (Phase 6 Gate Requirement)
# ---------------------------------------------------------------------------


def test_time_to_safe_state_within_configured_limit() -> None:
    """
    Gate assertion: from fault injection to safe state actuation,
    the measured time-to-safe-state must be <= time_to_safe_state_s (30 s).
    """
    max_time_s = 30.0
    sup = _make_supervisor(time_to_safe_state_s=max_time_s)
    t_fault = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)

    # 1. Fault occurs
    sup.inject_fault("sensor read failed", ts=t_fault)
    assert sup.time_to_safe_state_s is None  # safe action not yet evaluated

    # 2. Safe action evaluated 2 seconds later (simulating next control tick)
    t_safe = t_fault + timedelta(seconds=2.0)
    safe_u = sup.get_safe_duty(T_box=28.0, u_prev=0.0, ts=t_safe)
    assert safe_u == 1.0

    # 3. Assert measured time
    measured_dt = sup.time_to_safe_state_s
    assert measured_dt is not None
    assert measured_dt == 2.0
    assert measured_dt <= max_time_s, (
        f"Time to safe state {measured_dt:.1f}s exceeded limit {max_time_s:.1f}s"
    )


# ---------------------------------------------------------------------------
# 12, 13, 14. Command Clamping: Ceiling, Emergency Override, Ramp Rate
# ---------------------------------------------------------------------------


def test_clamp_command_ceiling_enforced() -> None:
    sup = _make_supervisor()
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)
    res = sup.clamp_command(desired_duty=1.5, T_box=22.0, u_prev=0.8, ts=t0)
    assert res.duty == 1.0
    assert "clamped" in res.reason


def test_clamp_command_emergency_trip_overrides_all() -> None:
    """When T_box > max_temp_c (30 C), safety clamp overrides to max duty."""
    sup = _make_supervisor()
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)
    res = sup.clamp_command(desired_duty=0.0, T_box=31.5, u_prev=0.0, ts=t0)
    assert res.duty == 1.0
    assert res.safety_clamp is True
    assert "Emergency override" in res.reason


def test_clamp_command_ramp_rate_enforced() -> None:
    max_ramp = 0.2
    sup = _make_supervisor(max_ramp=max_ramp)
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)

    # Ramp up: try jump from 0.1 to 0.8
    res_up = sup.clamp_command(desired_duty=0.8, T_box=22.0, u_prev=0.1, ts=t0)
    assert abs(res_up.duty - (0.1 + max_ramp)) < 1e-9
    assert "ramp limited" in res_up.reason

    # Ramp down: try drop from 0.9 to 0.2
    res_down = sup.clamp_command(desired_duty=0.2, T_box=22.0, u_prev=0.9, ts=t0)
    assert abs(res_down.duty - (0.9 - max_ramp)) < 1e-9
    assert "ramp limited" in res_down.reason


# ---------------------------------------------------------------------------
# 15 & 16. Actuator Min Run-Time Clamping
# ---------------------------------------------------------------------------


def test_clamp_command_min_on_time_enforced() -> None:
    min_on_s = 60.0
    sup = _make_supervisor(min_on_s=min_on_s)
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)

    # Turn ON at t0 (0.2 within ramp from 0.0)
    res_on = sup.clamp_command(desired_duty=0.2, T_box=22.0, u_prev=0.0, ts=t0)
    assert res_on.accepted

    # Try turning OFF at t0 + 20s (less than min_on_s=60s)
    t_early = t0 + timedelta(seconds=20.0)
    res_off_early = sup.clamp_command(desired_duty=0.0, T_box=22.0, u_prev=0.2, ts=t_early)
    assert not res_off_early.accepted
    assert res_off_early.duty == 0.2  # holds previous duty
    assert "min ON time not met" in res_off_early.reason

    # Try turning OFF at t0 + 65s (satisfies min_on_s)
    t_ok = t0 + timedelta(seconds=65.0)
    res_off_ok = sup.clamp_command(desired_duty=0.0, T_box=22.0, u_prev=0.2, ts=t_ok)
    assert res_off_ok.accepted
    assert res_off_ok.duty == 0.0  # transition to OFF accepted


def test_clamp_command_min_off_time_enforced() -> None:
    min_off_s = 60.0
    sup = _make_supervisor(min_off_s=min_off_s)
    t0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)

    # Turn ON at t0 (0.2)
    sup.clamp_command(desired_duty=0.2, T_box=22.0, u_prev=0.0, ts=t0)

    # Turn OFF at t0 + 70s (> 60s min ON time)
    t_off = t0 + timedelta(seconds=70.0)
    res_off = sup.clamp_command(desired_duty=0.0, T_box=22.0, u_prev=0.2, ts=t_off)
    assert res_off.accepted
    assert res_off.duty == 0.0

    # Try turning ON again 15 s after turning OFF (less than 60s min OFF time)
    t_early = t_off + timedelta(seconds=15.0)
    res_on_early = sup.clamp_command(desired_duty=0.2, T_box=22.0, u_prev=0.0, ts=t_early)
    assert not res_on_early.accepted
    assert res_on_early.duty == 0.0
    assert "min OFF time not met" in res_on_early.reason


# ---------------------------------------------------------------------------
# 17 & 18. Fault Injection with Mock Simulator / Link Loss Integration
# ---------------------------------------------------------------------------


def test_fault_injection_link_drop_time_to_safe_state() -> None:
    sup = _make_supervisor(time_to_safe_state_s=30.0)
    t_fault = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)

    # 1. Hardware drops USB cable -> heartbeat fails
    sup.record_heartbeat(False, ts=t_fault)
    assert sup.link_state == LinkState.HEARTBEAT_LOST

    # 2. Control loop immediately switches to safe state command
    t_act = t_fault + timedelta(seconds=1.0)
    safe_u = sup.get_safe_duty(T_box=27.0, u_prev=0.0, ts=t_act)
    assert safe_u == 1.0

    # 3. Assert time to safe state
    assert sup.time_to_safe_state_s == 1.0
    assert sup.time_to_safe_state_s <= 30.0


def test_fault_injection_stuck_sensor_reaches_safe_state() -> None:
    """When sensor is stuck or glitching, supervisor computes safe duty."""
    sup = _make_supervisor(time_to_safe_state_s=30.0)
    t_fault = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)

    # Inject sensor fault
    sup.inject_fault("3 consecutive DS18B20 85.0C glitches", ts=t_fault)

    # Box was warm (27 C), safe action commands cooling
    safe_u = sup.get_safe_duty(T_box=27.0, u_prev=0.2, ts=t_fault + timedelta(seconds=5.0))
    assert safe_u == 1.0
    assert sup.time_to_safe_state_s == 5.0
    assert sup.time_to_safe_state_s <= 30.0
