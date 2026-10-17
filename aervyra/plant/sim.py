"""
aervyra/plant/sim.py
--------------------
1R1C thermal simulator implementing PlantInterface.

ODE (sign convention D01 — heater = cooling analogue):
    C * dT/dt = (T_amb - T) / R  -  k * u * P_max

where:
    T       = box temperature [°C]
    T_amb   = ambient temperature [°C]
    R       = true thermal resistance [K/W]   (SimulatorConfig.true_r)
    C       = true thermal capacitance [J/K]  (SimulatorConfig.true_c)
    k       = actuator gain [dimensionless]   (SimulatorConfig.true_k  > 0)
    u       = PWM duty cycle [0, 1]           (current command)
    P_max   = maximum heater power [W]        (SimulatorConfig.p_max_w)

Steady-state temperature at fixed duty u:
    T_ss = T_amb - k * u * P_max * R

Time constant:
    τ = R * C

Analytic solution (used in step-response tests):
    T(t) = T_ss + (T_0 - T_ss) * exp(-t / τ)

Modelled hardware imperfections:
    - DS18B20: Gaussian noise + 0.0625 °C quantisation; 85.0 / -127 glitches
    - Packet drop (returns Reading with all flags False)
    - Configurable read latency (time.sleep)
    - Minimum actuator on/off run-time (enforced in send())

Every Reading carries source = DataSource.SIMULATOR.
This module is a TEST TOOL. It does not prove real chiller performance.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import numpy as np

from aervyra.config import AervyraConfig
from aervyra.interfaces import (
    Ack, Command, DataSource, LinkState, PlantInterface, Reading,
)


# ---------------------------------------------------------------------------
# Analytic helpers (exported so tests can use them directly)
# ---------------------------------------------------------------------------


def analytic_step_response(
    *,
    t_0: float,
    t_amb: float,
    u: float,
    true_r: float,
    true_c: float,
    true_k: float,
    p_max_w: float,
    t_array: np.ndarray,
) -> np.ndarray:
    """
    Return the exact analytic temperature trajectory for a step input.

    Parameters
    ----------
    t_0      : initial box temperature [°C]
    t_amb    : constant ambient temperature [°C]
    u        : duty cycle applied at t=0 and held constant [0, 1]
    true_r   : thermal resistance [K/W]
    true_c   : thermal capacitance [J/K]
    true_k   : actuator gain
    p_max_w  : max power [W]
    t_array  : 1-D array of time points [s] starting from 0

    Returns
    -------
    np.ndarray of temperatures, same length as t_array
    """
    tau = true_r * true_c
    t_ss = t_amb - true_k * u * p_max_w * true_r
    return t_ss + (t_0 - t_ss) * np.exp(-t_array / tau)


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


class Simulator(PlantInterface):
    """
    Deterministic 1R1C thermal simulator.

    Parameters
    ----------
    cfg   : fully-validated AervyraConfig
    seed  : random seed (default 42 for reproducibility in tests)
    t_box_init : initial box temperature [°C].  If None, defaults to midpoint
                 of the comfort band.
    """

    def __init__(
        self,
        cfg: AervyraConfig,
        seed: int = 42,
        t_box_init: Optional[float] = None,
    ) -> None:
        self._cfg = cfg
        self._sc = cfg.simulator
        self._rng = np.random.default_rng(seed)

        # --- initial state -----------------------------------------------
        mid = (cfg.comfort.temp_low_c + cfg.comfort.temp_high_c) / 2.0
        self._T_box: float = mid if t_box_init is None else t_box_init
        self._u: float = 0.0           # current PWM duty
        self._t_sim: float = 0.0       # elapsed simulation time [s]

        # Sequence counters
        self._read_seq: int = 0
        self._cmd_seq_echo: int = -1

        # Min run-time tracking (wall time is control-period-based)
        # Initialized to a large count so the plant at rest satisfies min_off_time
        # before the first ON transition.
        self._state_since_steps: int = 10000
        self._is_on: bool = False         # True when u > 0

        # Virtual clock: timestamps advance by exactly dt per step.
        # Epoch is set to now-dt so the first reading has ts = epoch+dt = now,
        # passing the validator's future-timestamp check cleanly.
        self._epoch: datetime = (
            datetime.now(timezone.utc) - timedelta(seconds=cfg.control_period_s)
        )

        # Ambient profile (None → constant)
        self._ambient_profile: Optional[np.ndarray] = None  # shape (N, 2): [t_s, T_amb]
        if self._sc.ambient_profile_path is not None:
            p = Path(self._sc.ambient_profile_path)
            if not p.exists():
                raise FileNotFoundError(
                    f"Simulator ambient profile not found: {p.resolve()}"
                )
            self._ambient_profile = np.loadtxt(p, delimiter=",", skiprows=1)

        self._closed: bool = False

    # ------------------------------------------------------------------
    # PlantInterface implementation
    # ------------------------------------------------------------------

    def read(self) -> Reading:
        """
        Advance the ODE by one control period, apply sensor imperfections,
        and return a Reading.
        """
        if self._closed:
            raise RuntimeError("Simulator is closed")

        dt = self._cfg.control_period_s

        # 1. Simulate read latency
        if self._sc.latency_s > 0.0:
            time.sleep(self._sc.latency_s)

        # 2. Advance ODE (forward Euler, one step)
        T_amb = self._get_ambient(self._t_sim)
        dTdt = (
            (T_amb - self._T_box) / (self._sc.true_r * self._sc.true_c)
            - self._sc.true_k * self._u * self._sc.p_max_w / self._sc.true_c
        )
        self._T_box += dTdt * dt
        self._t_sim += dt
        self._read_seq += 1
        self._state_since_steps += 1

        # 3. Packet drop?  Return fully-invalid Reading.
        if self._rng.random() < self._sc.packet_drop_rate:
            return self._make_dropped_reading(self._read_seq)

        # 4. Sensor noise + DS18B20 quantisation
        temp_noisy = self._T_box + self._rng.normal(0.0, self._sc.noise_std_c)
        temp_quantised = _quantise_ds18b20(temp_noisy)

        # 5. Glitch injection (replaces quantised value)
        if self._rng.random() < self._sc.glitch_rate:
            temp_quantised = float(self._rng.choice([85.0, -127.0]))

        # 6. Simulated power readings (no INA226 noise model; deterministic)
        bus_v = 12.0
        power_w = self._u * self._sc.p_max_w
        current_a = power_w / bus_v if bus_v > 0 else 0.0

        return Reading(
            ts=self._epoch + timedelta(seconds=self._t_sim),
            seq=self._read_seq,
            temp_c=temp_quantised,
            humidity_pct=50.0,       # DHT22 not modelled; constant
            bus_v=bus_v,
            current_a=current_a,
            power_w=power_w,
            valid_flags={
                "temp_ok": True,
                "humidity_ok": True,
                "bus_v_ok": True,
                "current_ok": True,
                "power_ok": True,
                "seq_ok": True,
                "ts_ok": True,
            },
            source=DataSource.SIMULATOR,
        )

    def send(self, command: Command) -> Ack:
        """
        Apply PWM command, enforcing minimum on/off run-time.

        If the run-time constraint would be violated, the existing duty is kept
        and Ack(accepted=False) is returned.  This is NOT a silent fallback —
        the caller must log the rejection.
        """
        if self._closed:
            return Ack(
                ts=datetime.now(timezone.utc),
                seq=command.seq,
                accepted=False,
                reason="Simulator is closed",
            )

        dt = self._cfg.control_period_s
        new_is_on = command.pwm_duty > 0.0
        steps_elapsed = self._state_since_steps

        # Check minimum run-time constraints
        min_on_steps = int(
            self._cfg.safety.min_on_time_s / dt + 0.5
        )
        min_off_steps = int(
            self._cfg.safety.min_off_time_s / dt + 0.5
        )

        if new_is_on != self._is_on:
            # State transition requested
            if self._is_on and steps_elapsed < min_on_steps:
                return Ack(
                    ts=datetime.now(timezone.utc),
                    seq=command.seq,
                    accepted=False,
                    reason=(
                        f"Min ON time not met: {steps_elapsed * dt:.0f}s "
                        f"< {self._cfg.safety.min_on_time_s:.0f}s"
                    ),
                )
            if not self._is_on and steps_elapsed < min_off_steps:
                return Ack(
                    ts=datetime.now(timezone.utc),
                    seq=command.seq,
                    accepted=False,
                    reason=(
                        f"Min OFF time not met: {steps_elapsed * dt:.0f}s "
                        f"< {self._cfg.safety.min_off_time_s:.0f}s"
                    ),
                )
            # Transition accepted
            self._is_on = new_is_on
            self._state_since_steps = 0

        self._u = command.pwm_duty
        self._cmd_seq_echo = command.seq

        return Ack(
            ts=datetime.now(timezone.utc),
            seq=command.seq,
            accepted=True,
        )

    def heartbeat(self) -> LinkState:
        """Simulator is always connected (unless closed)."""
        if self._closed:
            return LinkState.HEARTBEAT_LOST
        return LinkState.CONNECTED

    def close(self) -> None:
        """Idempotent shutdown."""
        self._closed = True

    # ------------------------------------------------------------------
    # Test helpers (not part of PlantInterface; used by tests only)
    # ------------------------------------------------------------------

    @property
    def T_box(self) -> float:
        """Current true box temperature (no noise). Test-use only."""
        return self._T_box

    @property
    def t_sim(self) -> float:
        """Elapsed simulation time [s]. Test-use only."""
        return self._t_sim

    @property
    def current_duty(self) -> float:
        """Currently applied PWM duty. Test-use only."""
        return self._u

    def set_T_box(self, temp_c: float) -> None:
        """Force-set box temperature.  Test-use only."""
        self._T_box = temp_c

    def set_state_since_steps(self, steps: int) -> None:
        """Overwrite the min-run-time step counter.  Test-use only."""
        self._state_since_steps = steps

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_ambient(self, t_sim: float) -> float:
        """Return ambient temperature at simulation time t_sim."""
        if self._ambient_profile is None:
            return self._sc.ambient_temp_c
        # Linear interpolation on the profile
        times = self._ambient_profile[:, 0]
        temps = self._ambient_profile[:, 1]
        return float(np.interp(t_sim, times, temps, left=temps[0], right=temps[-1]))

    def _make_dropped_reading(self, seq: int) -> Reading:
        """Return a Reading that represents a dropped/corrupted packet."""
        return Reading(
            ts=self._epoch + timedelta(seconds=self._t_sim),
            seq=seq,
            temp_c=0.0,
            humidity_pct=0.0,
            bus_v=0.0,
            current_a=0.0,
            power_w=0.0,
            valid_flags={
                "temp_ok": False,
                "humidity_ok": False,
                "bus_v_ok": False,
                "current_ok": False,
                "power_ok": False,
                "seq_ok": False,   # dropped = sequence integrity unknown
                "ts_ok": True,     # timestamp is still valid (our clock)
            },
            source=DataSource.SIMULATOR,
        )


# ---------------------------------------------------------------------------
# DS18B20 quantisation helper (exported for tests)
# ---------------------------------------------------------------------------


def _quantise_ds18b20(temp_c: float) -> float:
    """
    Apply DS18B20 12-bit ADC quantisation (0.0625 °C resolution).

    >>> abs(_quantise_ds18b20(22.03) - 22.0) < 0.0625
    True
    """
    step = 0.0625
    return round(temp_c / step) * step


# Make the quantise function available at module level for tests
quantise_ds18b20 = _quantise_ds18b20
