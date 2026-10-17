"""
aervyra/safety.py
-----------------
Safety supervisor and communication link state machine.

Design rules (see DECISIONS.md D22, D23; Master Prompt Section 10):
  1. The supervisor is INDEPENDENT of the optimiser. Even if the optimiser
     generates an out-of-bounds, unconstrained, or buggy command, the
     supervisor unconditionally clamps it before transmission.
  2. Link State Machine:
         CONNECTED  <──(N good heartbeats)──┐
            │                               │
       (missed beat)                   (recovering)
            ▼                               │
      HEARTBEAT_LOST  ──(timeout)──>  LOCAL_THERMOSTAT
  3. Recovery from HEARTBEAT_LOST or LOCAL_THERMOSTAT back to CONNECTED
     requires recovery_good_heartbeats (default 5) consecutive successful
     heartbeats without failure.
  4. Pre-send clamping enforces:
     - Duty range [0.0, max_pwm_duty]
     - Slew rate |u - u_prev| <= max_ramp_duty_per_step
     - Minimum actuator on/off run-time (min_on_time_s, min_off_time_s)
     - Hard temperature emergency trip: if T_box > max_temp_c, force max_pwm_duty
  5. Fault escalation: on sensor fault, model untrusted, or link loss, the
     supervisor enters the defined safe state and measures time-to-safe-state.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from aervyra.config import ComfortConfig, SafetyConfig
from aervyra.interfaces import Command, LinkState

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClampedCommand:
    """
    Result of safety supervisor command clamping.

    duty         : clamped PWM duty cycle [0.0, max_pwm_duty]
    safety_clamp : True if hard temperature ceiling override fired
    accepted     : False if min on/off constraint forced holding previous state
    reason       : human-readable explanation if clamped or overridden
    """
    duty: float
    safety_clamp: bool
    accepted: bool
    reason: str = ""


# ---------------------------------------------------------------------------
# Safety Supervisor
# ---------------------------------------------------------------------------


class SafetySupervisor:
    """
    Independent safety supervisor and link state machine.

    Parameters
    ----------
    safety_cfg  : SafetyConfig (thresholds, timeouts, ramp limits)
    comfort_cfg : ComfortConfig (temperature bounds)
    """

    def __init__(
        self,
        safety_cfg: SafetyConfig,
        comfort_cfg: ComfortConfig,
    ) -> None:
        self._sc = safety_cfg
        self._cc = comfort_cfg

        # Link state machine
        self._link_state: LinkState = LinkState.CONNECTED
        self._consecutive_good_heartbeats: int = 0
        self._consecutive_lost_heartbeats: int = 0
        self._last_heartbeat_ts: Optional[datetime] = None
        self._fault_start_ts: Optional[datetime] = None
        self._safe_state_achieved_ts: Optional[datetime] = None

        # Actuator min run-time tracking
        self._is_on: bool = False
        self._state_start_ts: Optional[datetime] = None

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def link_state(self) -> LinkState:
        return self._link_state

    @property
    def consecutive_good_heartbeats(self) -> int:
        return self._consecutive_good_heartbeats

    @property
    def consecutive_lost_heartbeats(self) -> int:
        return self._consecutive_lost_heartbeats

    @property
    def time_to_safe_state_s(self) -> Optional[float]:
        """
        Elapsed seconds from fault detection to safe state actuation.
        Returns None if no fault is active or safe state has not been reached.
        """
        if self._fault_start_ts is None or self._safe_state_achieved_ts is None:
            return None
        dt = (self._safe_state_achieved_ts - self._fault_start_ts).total_seconds()
        return max(0.0, dt)

    # ------------------------------------------------------------------
    # Link state machine
    # ------------------------------------------------------------------

    def record_heartbeat(
        self,
        success: bool,
        ts: Optional[datetime] = None,
    ) -> LinkState:
        """
        Update the link state machine based on a heartbeat probe.

        Transitions:
          - If success:
              If in HEARTBEAT_LOST or LOCAL_THERMOSTAT:
                  consecutive_good += 1
                  if consecutive_good >= recovery_good_heartbeats -> CONNECTED
              Else:
                  remain CONNECTED, consecutive_good += 1
          - If failure:
              consecutive_good = 0
              consecutive_lost += 1
              if in CONNECTED -> transition to HEARTBEAT_LOST, mark fault_start_ts
              if time in lost >= heartbeat_timeout_s -> transition to LOCAL_THERMOSTAT

        Returns the new LinkState.
        """
        now = ts if ts is not None else datetime.now(timezone.utc)
        self._last_heartbeat_ts = now

        if success:
            self._consecutive_lost_heartbeats = 0
            self._consecutive_good_heartbeats += 1

            if self._link_state in (LinkState.HEARTBEAT_LOST, LinkState.LOCAL_THERMOSTAT):
                if self._consecutive_good_heartbeats >= self._sc.recovery_good_heartbeats:
                    _log.info(
                        "Link recovered: %d consecutive good heartbeats -> CONNECTED",
                        self._consecutive_good_heartbeats,
                    )
                    self._link_state = LinkState.CONNECTED
                    self._fault_start_ts = None
                    self._safe_state_achieved_ts = None
            else:
                self._link_state = LinkState.CONNECTED
        else:
            self._consecutive_good_heartbeats = 0
            self._consecutive_lost_heartbeats += 1

            if self._link_state == LinkState.CONNECTED:
                _log.warning("Heartbeat missed -> transitioning to HEARTBEAT_LOST")
                self._link_state = LinkState.HEARTBEAT_LOST
                self._fault_start_ts = now
                self._safe_state_achieved_ts = None

            elif self._link_state == LinkState.HEARTBEAT_LOST:
                # Check timeout to escalate to LOCAL_THERMOSTAT
                if self._fault_start_ts is not None:
                    elapsed = (now - self._fault_start_ts).total_seconds()
                    if elapsed >= self._sc.heartbeat_timeout_s:
                        _log.error(
                            "Heartbeat lost for %.1f s >= %.1f s timeout -> LOCAL_THERMOSTAT",
                            elapsed,
                            self._sc.heartbeat_timeout_s,
                        )
                        self._link_state = LinkState.LOCAL_THERMOSTAT

        return self._link_state

    def inject_fault(self, reason: str, ts: Optional[datetime] = None) -> None:
        """
        Manually trigger fault detection (e.g., link drop, sensor fault).
        Initializes fault_start_ts for time-to-safe-state measurement.
        """
        now = ts if ts is not None else datetime.now(timezone.utc)
        if self._fault_start_ts is None:
            self._fault_start_ts = now
        self._consecutive_good_heartbeats = 0
        self._consecutive_lost_heartbeats += 1
        self._link_state = LinkState.HEARTBEAT_LOST
        _log.warning("Fault injected: %s", reason)

    # ------------------------------------------------------------------
    # Safe state logic
    # ------------------------------------------------------------------

    def get_safe_duty(
        self,
        T_box: float,
        u_prev: float,
        ts: Optional[datetime] = None,
    ) -> float:
        """
        Compute the defined safe duty cycle on fault.

        Safe state policy (Master Prompt Section 10, DECISIONS.md D18):
          - If T_box > temp_high_c: max cooling (max_pwm_duty) to prevent overheating.
          - If T_box < temp_low_c: zero duty (0.0) to prevent freezing.
          - Else: hold previous duty (hysteresis) clamped within [0, max_pwm_duty].

        Marks safe_state_achieved_ts to record time-to-safe-state.
        """
        now = ts if ts is not None else datetime.now(timezone.utc)
        if T_box > self._cc.temp_high_c:
            safe_duty = self._sc.max_pwm_duty
        elif T_box < self._cc.temp_low_c:
            safe_duty = 0.0
        else:
            safe_duty = max(0.0, min(u_prev, self._sc.max_pwm_duty))

        # Record safe state achievement
        if self._fault_start_ts is not None and self._safe_state_achieved_ts is None:
            self._safe_state_achieved_ts = now

        return safe_duty

    # ------------------------------------------------------------------
    # Pre-send Command Clamp
    # ------------------------------------------------------------------

    def clamp_command(
        self,
        desired_duty: float,
        T_box: float,
        u_prev: float,
        ts: Optional[datetime] = None,
    ) -> ClampedCommand:
        """
        Unconditionally clamp a desired PWM command before sending.

        Enforces:
          1. Ceiling: max_pwm_duty
          2. Hard emergency override: if T_box > max_temp_c -> max_pwm_duty
          3. Slew rate: |u - u_prev| <= max_ramp_duty_per_step
          4. Minimum on/off run-time: min_on_time_s, min_off_time_s
        """
        now = ts if ts is not None else datetime.now(timezone.utc)
        reasons = []

        # 1. Base range clamping
        u = float(max(0.0, min(desired_duty, self._sc.max_pwm_duty)))
        if u != desired_duty:
            reasons.append(f"duty clamped to [0, {self._sc.max_pwm_duty}]")

        # 2. Emergency high-temperature trip override
        safety_clamp = False
        if T_box > self._sc.max_temp_c:
            u = self._sc.max_pwm_duty
            safety_clamp = True
            reasons.append(
                f"Emergency override: T_box={T_box:.1f}C > max_temp_c={self._sc.max_temp_c}C"
            )
            # Emergency override bypasses ramp and min run-time
            self._update_actuator_state(u > 0.0, now)
            return ClampedCommand(
                duty=u,
                safety_clamp=True,
                accepted=True,
                reason="; ".join(reasons),
            )

        # 3. Minimum on / minimum off run-time enforcement on requested transition
        requested_is_on = desired_duty > 0.0

        if self._state_start_ts is not None and requested_is_on != self._is_on:
            elapsed = (now - self._state_start_ts).total_seconds()
            if self._is_on and elapsed < self._sc.min_on_time_s:
                # Requested to turn OFF, but min ON time not met -> stay ON at u_prev
                return ClampedCommand(
                    duty=u_prev,
                    safety_clamp=False,
                    accepted=False,
                    reason=f"min ON time not met: {elapsed:.1f}s < {self._sc.min_on_time_s:.0f}s",
                )
            elif not self._is_on and elapsed < self._sc.min_off_time_s:
                # Requested to turn ON, but min OFF time not met -> stay OFF at 0.0
                return ClampedCommand(
                    duty=0.0,
                    safety_clamp=False,
                    accepted=False,
                    reason=f"min OFF time not met: {elapsed:.1f}s < {self._sc.min_off_time_s:.0f}s",
                )

        # 4. Slew rate (ramp) constraint
        max_ramp = self._sc.max_ramp_duty_per_step
        ramp_delta = u - u_prev
        if abs(ramp_delta) > max_ramp:
            u = u_prev + (max_ramp if ramp_delta > 0 else -max_ramp)
            u = float(max(0.0, min(u, self._sc.max_pwm_duty)))
            reasons.append(f"ramp limited (|delta| > {max_ramp})")

        # Update actuator state if state changed or first command
        new_is_on = u > 0.0
        if self._state_start_ts is None or new_is_on != self._is_on:
            self._update_actuator_state(new_is_on, now)

        return ClampedCommand(
            duty=u,
            safety_clamp=safety_clamp,
            accepted=True,
            reason="; ".join(reasons),
        )

    def _update_actuator_state(self, is_on: bool, ts: datetime) -> None:
        self._is_on = is_on
        self._state_start_ts = ts
