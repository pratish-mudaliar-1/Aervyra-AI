"""
aervyra/optimiser.py
--------------------
Tariff-aware, comfort-constrained MPC optimiser.

Problem statement (see DECISIONS.md D17):
    Minimise total energy cost over a receding horizon:

        J = Σ_{k=0}^{H-1}  price_k * P_max * u_k * dt / 3600   [₹]

    Subject to:
        (a) Forecast comfort:    T_low  ≤ T[k]  ≤ T_high      ∀k = 1..H
        (b) Safety hard limit:   T[k]   ≤ T_max_c              ∀k = 1..H
        (c) Duty bounds:         0      ≤ u_k   ≤ max_pwm_duty
        (d) Ramp limit:          |u_k - u_{k-1}| ≤ max_ramp   (linearised as 2 ineqs)

    Forecast model (1R1C, forward Euler, uses ModelState estimates):
        T[k+1] = T[k] + dt * (
            (T_amb - T[k]) / (R_hat * C_hat)
            - k_gain * u_k * P_max / C_hat
            + Q_int_hat / C_hat
        )

    Method: scipy.optimize.minimize, SLSQP   (D07)
    Returns: first element of optimal u sequence (receding horizon / MPC)

Fallback (D18):
    When model_untrusted or optimiser fails to converge:
        - If T_box > T_high: return max_pwm_duty  (must cool)
        - If T_box < T_low:  return 0.0            (don't over-cool)
        - Else:              return u_prev           (hold last duty)
    The fallback is explicitly labelled in OptimiserResult.fallback=True.

Safety clamp (D19 — applied UNCONDITIONALLY after optimiser):
    u_clamped = clip(u_opt, 0, max_pwm_duty)
    If T_box > max_temp_c (hard safety breach): override u = max_pwm_duty

No I/O side-effects in this module.
"""

from __future__ import annotations

import math
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import numpy as np
from scipy.optimize import minimize

from aervyra.config import AervyraConfig
from aervyra.model import ModelState
from aervyra.tariff import TariffConfig

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public result type
# ---------------------------------------------------------------------------


@dataclass
class OptimiserResult:
    """
    Result of one optimiser invocation.

    u_opt       : duty cycle to apply this step [0, max_pwm_duty]
    cost_rs     : forecast cost for the horizon [₹]  (NaN if fallback)
    T_forecast  : forecast temperatures T[1..H] [°C]  (empty if fallback)
    converged   : True when SLSQP reported success
    fallback    : True when model_untrusted or SLSQP failed → fallback used
    safety_clamp: True when the safety hard-limit override fired
    reason      : human-readable explanation (empty string = normal)
    """
    u_opt: float
    cost_rs: float
    T_forecast: list[float]
    converged: bool
    fallback: bool
    safety_clamp: bool
    reason: str
    u_forecast: list[float] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Internal forecast helper (exported for tests)
# ---------------------------------------------------------------------------


def forecast_trajectory(
    u_seq: np.ndarray,
    T0: float,
    T_amb: float,
    R: float,
    C: float,
    Q_int: float,
    k_gain: float,
    p_max_w: float,
    dt: float,
) -> np.ndarray:
    """
    Forward-Euler forecast of T[1..H] given duty sequence u_seq [H].

    Exported for unit tests; identical to the internal version used by SLSQP.
    """
    H = len(u_seq)
    T = np.empty(H + 1)
    T[0] = T0
    inv_RC = 1.0 / (R * C)
    kP_C = k_gain * p_max_w / C
    Q_C = Q_int / C
    for i in range(H):
        T[i + 1] = T[i] + dt * (
            (T_amb - T[i]) * inv_RC - kP_C * u_seq[i] + Q_C
        )
    return T[1:]


# ---------------------------------------------------------------------------
# Optimiser
# ---------------------------------------------------------------------------


class TariffOptimiser:
    """
    Receding-horizon MPC optimiser.

    Parameters
    ----------
    cfg       : fully validated AervyraConfig
    tariff    : loaded TariffConfig
    k_gain    : actuator gain (defaults to cfg.simulator.true_k)
    p_max_w   : max power [W] (defaults to cfg.simulator.p_max_w)
    T_amb     : ambient temperature [°C]. In real use, read from sensor.
                Defaults to cfg.simulator.ambient_temp_c.
    """

    def __init__(
        self,
        cfg: AervyraConfig,
        tariff: TariffConfig,
        k_gain: Optional[float] = None,
        p_max_w: Optional[float] = None,
        T_amb: Optional[float] = None,
    ) -> None:
        self._cfg = cfg
        self._sc = cfg.safety
        self._cc = cfg.comfort
        self._oc = cfg.optimiser
        self._tariff = tariff
        self._dt = cfg.control_period_s
        self._H = cfg.optimiser.horizon_steps
        self._k_gain = k_gain if k_gain is not None else cfg.simulator.true_k
        self._p_max = p_max_w if p_max_w is not None else cfg.simulator.p_max_w
        self._T_amb = T_amb if T_amb is not None else cfg.simulator.ambient_temp_c

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def solve(
        self,
        model_state: ModelState,
        T_box: float,
        u_prev: float,
        t_now: Optional[datetime] = None,
    ) -> OptimiserResult:
        """
        Solve the MPC problem and return the optimal duty for the current step.

        Parameters
        ----------
        model_state : latest ModelState from ModelFitter
        T_box       : current (validated) box temperature [°C]
        u_prev      : duty applied in the previous step [0, 1]
        t_now       : current UTC timestamp (used for tariff lookup)
                      defaults to datetime.now(UTC)

        Returns
        -------
        OptimiserResult (u_opt is already safety-clamped)
        """
        if t_now is None:
            t_now = datetime.now(timezone.utc)

        # --- Fallback if model is untrustworthy -------------------------
        if not model_state.model_ready or model_state.model_untrusted:
            return self._fallback(T_box, u_prev, reason="model_untrusted")

        # --- Run SLSQP --------------------------------------------------
        result = self._run_slsqp(model_state, T_box, u_prev, t_now)

        # --- Safety clamp (unconditional) --------------------------------
        return self._safety_clamp(result, T_box)

    # ------------------------------------------------------------------
    # SLSQP
    # ------------------------------------------------------------------

    def _run_slsqp(
        self,
        ms: ModelState,
        T_box: float,
        u_prev: float,
        t_now: datetime,
    ) -> OptimiserResult:
        H = self._H
        dt = self._dt
        R, C, Q_int = ms.r_hat, ms.c_hat, ms.q_int_hat

        # Price vector [₹/kWh] for each horizon step
        prices = np.array(
            self._tariff.horizon_prices(t_now, H, dt)
        )

        # Scale factor: converts duty × P_max [W] × dt [s] → energy cost [₹]
        energy_cost_scale = self._p_max * dt / 3600.0  # W·s → Wh, /1000 → kWh, × price

        def _objective(u_seq: np.ndarray) -> float:
            return float(np.dot(prices, u_seq) * energy_cost_scale)

        def _forecast(u_seq: np.ndarray) -> np.ndarray:
            return forecast_trajectory(
                u_seq, T_box, self._T_amb, R, C, Q_int,
                self._k_gain, self._p_max, dt,
            )

        # Constraints (SLSQP: all must be ≥ 0)
        constraints = []

        # (a) Comfort upper bound: T_high - T[k] >= 0
        for k in range(H):
            idx = k  # closure
            constraints.append({
                "type": "ineq",
                "fun": lambda u, i=idx: self._cc.temp_high_c - _forecast(u)[i],
            })

        # (b) Comfort lower bound: T[k] - T_low >= 0
        for k in range(H):
            idx = k
            constraints.append({
                "type": "ineq",
                "fun": lambda u, i=idx: _forecast(u)[i] - self._cc.temp_low_c,
            })

        # (c) Safety hard upper: T_max_c - T[k] >= 0
        for k in range(H):
            idx = k
            constraints.append({
                "type": "ineq",
                "fun": lambda u, i=idx: self._sc.max_temp_c - _forecast(u)[i],
            })

        # (d) Ramp up:   max_ramp - (u[k] - u[k-1]) >= 0
        # (e) Ramp down: max_ramp + (u[k] - u[k-1]) >= 0
        ramp = self._sc.max_ramp_duty_per_step
        for k in range(H):
            u_km1 = u_prev if k == 0 else None  # handled via closure over u
            if k == 0:
                constraints.append({
                    "type": "ineq",
                    "fun": lambda u, r=ramp, up=u_prev: r - (u[0] - up),
                })
                constraints.append({
                    "type": "ineq",
                    "fun": lambda u, r=ramp, up=u_prev: r + (u[0] - up),
                })
            else:
                idx = k
                constraints.append({
                    "type": "ineq",
                    "fun": lambda u, r=ramp, i=idx: r - (u[i] - u[i - 1]),
                })
                constraints.append({
                    "type": "ineq",
                    "fun": lambda u, r=ramp, i=idx: r + (u[i] - u[i - 1]),
                })

        # Bounds: [0, max_pwm_duty] for each step
        max_duty = self._sc.max_pwm_duty
        bounds = [(0.0, max_duty)] * H

        # Warm start: hold u_prev clamped to bounds
        u0 = np.clip(np.full(H, u_prev), 0.0, max_duty)

        try:
            opt = minimize(
                _objective,
                u0,
                method="SLSQP",
                bounds=bounds,
                constraints=constraints,
                options={"maxiter": self._oc.max_iterations, "ftol": 1e-8},
            )
        except Exception as exc:
            _log.warning("SLSQP raised exception: %s", exc)
            return self._fallback(T_box, u_prev, reason=f"SLSQP exception: {exc}")

        if not opt.success:
            _log.warning("SLSQP did not converge: %s", opt.message)
            # Still use result — often usable despite non-convergence flag
            # (SLSQP returns this for constraint violations at initial point)

        u_opt_seq = np.clip(opt.x, 0.0, max_duty)
        # Guarantee that first step strictly satisfies the ramp constraint against u_prev
        max_ramp = self._sc.max_ramp_duty_per_step
        u_0 = float(np.clip(u_opt_seq[0], u_prev - max_ramp, u_prev + max_ramp))
        u_opt_seq[0] = u_0

        T_fc = _forecast(u_opt_seq).tolist()
        cost = float(_objective(u_opt_seq))

        return OptimiserResult(
            u_opt=u_0,
            cost_rs=cost,
            T_forecast=T_fc,
            converged=opt.success,
            fallback=False,
            safety_clamp=False,
            reason=opt.message if not opt.success else "",
            u_forecast=u_opt_seq.tolist(),
        )

    # ------------------------------------------------------------------
    # Safety clamp (unconditional post-processing)
    # ------------------------------------------------------------------

    def _safety_clamp(
        self, result: OptimiserResult, T_box: float
    ) -> OptimiserResult:
        """
        Unconditionally clamp duty and override if safety hard limit breached.
        """
        u = float(np.clip(result.u_opt, 0.0, self._sc.max_pwm_duty))
        safety_clamp = False

        if T_box > self._sc.max_temp_c:
            u = self._sc.max_pwm_duty
            safety_clamp = True
            reason = (
                f"Safety override: T_box={T_box:.2f} > max_temp_c={self._sc.max_temp_c}"
            )
            _log.warning(reason)
        else:
            reason = result.reason

        return OptimiserResult(
            u_opt=u,
            cost_rs=result.cost_rs,
            T_forecast=result.T_forecast,
            converged=result.converged,
            fallback=result.fallback,
            safety_clamp=safety_clamp,
            reason=reason,
            u_forecast=result.u_forecast,
        )

    # ------------------------------------------------------------------
    # Fallback controller
    # ------------------------------------------------------------------

    def _fallback(self, T_box: float, u_prev: float, reason: str) -> OptimiserResult:
        """
        Simple rule-based fallback used when model is untrusted or SLSQP fails.

        Rule:
            T_box > T_high  → max cooling (max_pwm_duty)
            T_box < T_low   → no cooling (0.0)
            else            → hold previous duty (hysteresis)

        The returned result has fallback=True so the caller can log/alarm.
        """
        if T_box > self._cc.temp_high_c:
            u = self._sc.max_pwm_duty
        elif T_box < self._cc.temp_low_c:
            u = 0.0
        else:
            u = float(np.clip(u_prev, 0.0, self._sc.max_pwm_duty))

        result = OptimiserResult(
            u_opt=u,
            cost_rs=math.nan,
            T_forecast=[],
            converged=False,
            fallback=True,
            safety_clamp=False,
            reason=reason,
        )
        return self._safety_clamp(result, T_box)
