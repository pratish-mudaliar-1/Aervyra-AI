"""
aervyra/model.py
----------------
Online 1R1C grey-box model fitter.

Physical model (see DECISIONS.md D06):
    C * dT/dt  =  (T_amb - T) / R  -  k * u * P_max  +  Q_int

where the three parameters estimated by the fitter are:
    R       thermal resistance [K/W]
    C       thermal capacitance [J/K]
    Q_int   unknown internal heat gain [W]  (bias absorber)

Fixed quantities (supplied by config, never fitted):
    k       actuator gain (SimulatorConfig.true_k)
    P_max   max power [W]  (SimulatorConfig.p_max_w)
    dt      control period [s]

Fitting:
    Method  : scipy.optimize.minimize, SLSQP   (D07)
    Window  : sliding, model.window_size_steps samples
    Weights : exponential forgetting  w_i = λ^(N-1-i)   (newest = weight 1)
    Bounds  : [r_min, r_max] × [c_min, c_max] × [q_min, q_max]

MV&V (ASHRAE Guideline 14-2014 §5.3.3 — D08):
    CV(RMSE) = 100 * RMSE / |mean(T_meas)| < mv.cv_rmse_max_pct
    NMBE     = 100 * mean(T_pred - T_meas) / |mean(T_meas)|
               |NMBE| < mv.nmbe_max_pct

Flags:
    model_ready      : True once the window is full and a successful fit exists
    model_untrusted  : True when CV(RMSE) or NMBE threshold exceeded
    low_excitation   : True when PWM amplitude over the window < excitation_amplitude_min
    residual_drift   : True when |RMSE of last fit| > residual_drift_threshold_c

CRITICAL: ModelFitter does NOT read sensors or send commands. It only consumes
validated data pushed by the agent loop. This module has no I/O side-effects.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.optimize import minimize, OptimizeResult

from aervyra.config import AervyraConfig


# ---------------------------------------------------------------------------
# Public data structures
# ---------------------------------------------------------------------------


@dataclass
class ModelSample:
    """
    One validated data point pushed into the model buffer.

    t_meas  : measured box temperature after validation [°C]
    u       : PWM duty applied during this step [0, 1]
    t_amb   : ambient temperature estimate [°C]
              (use SimulatorConfig.ambient_temp_c in tests;
               real hardware will use an outdoor sensor or BMS tag)
    """
    t_meas: float
    u: float
    t_amb: float


@dataclass
class ModelState:
    """
    Result of the most recent fitting attempt.

    r_hat         : estimated R [K/W]
    c_hat         : estimated C [J/K]
    q_int_hat     : estimated internal heat gain [W]
    cv_rmse_pct   : CV(RMSE) [%]  (ASHRAE GL-14 metric 1)
    nmbe_pct      : NMBE [%]      (ASHRAE GL-14 metric 2)
    rmse_c        : raw RMSE [°C]
    model_ready   : True when at least one successful fit completed
    model_untrusted : True when MV&V thresholds exceeded
    low_excitation  : True when PWM amplitude < config threshold
    residual_drift  : True when RMSE > residual_drift_threshold_c
    n_samples     : number of samples in the current window
    converged     : whether the last scipy optimisation converged
    opt_message   : message from scipy (empty string if not yet fitted)
    """
    r_hat: float = math.nan
    c_hat: float = math.nan
    q_int_hat: float = math.nan
    cv_rmse_pct: float = math.nan
    nmbe_pct: float = math.nan
    rmse_c: float = math.nan
    model_ready: bool = False
    model_untrusted: bool = True
    low_excitation: bool = True
    residual_drift: bool = True
    n_samples: int = 0
    converged: bool = False
    opt_message: str = ""


# ---------------------------------------------------------------------------
# Internal ODE simulator (pure numpy — no I/O)
# ---------------------------------------------------------------------------


def _simulate_1r1c(
    theta: np.ndarray,
    T0: float,
    u_arr: np.ndarray,
    t_amb_arr: np.ndarray,
    dt: float,
    k: float,
    p_max_w: float,
) -> np.ndarray:
    """
    Forward-Euler integration of the 1R1C ODE.

    Parameters
    ----------
    theta     : [R, C, Q_int]
    T0        : initial temperature [°C]
    u_arr     : duty cycle array, shape (N,)
    t_amb_arr : ambient temperature array, shape (N,)
    dt        : step size [s]
    k         : actuator gain
    p_max_w   : max power [W]

    Returns
    -------
    T_pred : predicted temperatures at steps 1..N, shape (N,)
    """
    R, C, Q_int = theta[0], theta[1], theta[2]
    N = len(u_arr)
    T = np.empty(N + 1)
    T[0] = T0
    inv_C = 1.0 / C
    inv_RC = 1.0 / (R * C)
    kP_over_C = k * p_max_w * inv_C
    Q_over_C = Q_int * inv_C
    for n in range(N):
        T[n + 1] = T[n] + dt * (
            (t_amb_arr[n] - T[n]) * inv_RC
            - kP_over_C * u_arr[n]
            + Q_over_C
        )
    return T[1:]


def _loss(
    theta: np.ndarray,
    T_meas: np.ndarray,
    u_arr: np.ndarray,
    t_amb_arr: np.ndarray,
    dt: float,
    k: float,
    p_max_w: float,
    weights: np.ndarray,
) -> float:
    """Weighted sum of squared residuals (objective for SLSQP)."""
    T_pred = _simulate_1r1c(theta, T_meas[0], u_arr, t_amb_arr, dt, k, p_max_w)
    residuals = T_pred - T_meas[1:]
    return float(np.dot(weights, residuals ** 2))


# ---------------------------------------------------------------------------
# MV&V helpers
# ---------------------------------------------------------------------------


def compute_mvv(
    T_meas: np.ndarray,
    T_pred: np.ndarray,
) -> tuple[float, float, float]:
    """
    Compute ASHRAE Guideline 14 metrics.

    Returns
    -------
    (rmse_c, cv_rmse_pct, nmbe_pct)

    rmse_c      : Root Mean Square Error [°C]
    cv_rmse_pct : CV(RMSE) [%]
    nmbe_pct    : NMBE [%]

    Raises ValueError if mean(T_meas) == 0 (physically impossible for temperatures
    expressed in °C unless all readings are exactly 0 °C — treated as a bug).
    """
    residuals = T_pred - T_meas
    rmse = float(np.sqrt(np.mean(residuals ** 2)))
    mean_t = float(np.mean(T_meas))
    if abs(mean_t) < 1e-6:
        raise ValueError(
            f"mean(T_meas)={mean_t:.6f} °C is effectively zero — "
            "CV(RMSE) would be undefined. Check sensor readings."
        )
    cv_rmse_pct = 100.0 * rmse / abs(mean_t)
    nmbe_pct = 100.0 * float(np.mean(residuals)) / abs(mean_t)
    return rmse, cv_rmse_pct, nmbe_pct


# ---------------------------------------------------------------------------
# ModelFitter
# ---------------------------------------------------------------------------


class ModelFitter:
    """
    Online sliding-window 1R1C grey-box model fitter.

    Usage (inside the agent loop):
        fitter = ModelFitter(cfg)
        # On each validated reading:
        sample = ModelSample(t_meas=r.temp_c, u=last_cmd.pwm_duty, t_amb=t_amb)
        fitter.push(sample)
        state = fitter.state   # ModelState (ready once window is full)

    Parameters
    ----------
    cfg   : fully validated AervyraConfig
    k     : actuator gain.  Defaults to cfg.simulator.true_k.
            In real deployment, k must be identified separately or set from spec.
    p_max_w : max power [W].  Defaults to cfg.simulator.p_max_w.
    """

    def __init__(
        self,
        cfg: AervyraConfig,
        k: Optional[float] = None,
        p_max_w: Optional[float] = None,
    ) -> None:
        self._cfg = cfg
        self._mc = cfg.model
        self._oc = cfg.optimiser
        self._mvc = cfg.mv
        self._dt = cfg.control_period_s

        self._k = k if k is not None else cfg.simulator.true_k
        self._p_max = p_max_w if p_max_w is not None else cfg.simulator.p_max_w

        # Sliding buffer — circular via deque-like growth then replace
        self._buf: list[ModelSample] = []
        self._win = cfg.model.window_size_steps

        # Forgetting weights shape: (win-1,) matching u_arr/residual arrays.
        # Index 0 = oldest residual, index win-2 = newest.
        # w[i] = λ^(win-2-i)  →  newest (i=win-2) gets λ^0 = 1.0
        lam = cfg.model.forgetting_factor
        self._weights = np.array(
            [lam ** (self._win - 2 - i) for i in range(self._win - 1)]
        )

        # Last fit state
        self._state = ModelState()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def push(self, sample: ModelSample) -> None:
        """
        Push a new validated sample and re-fit if the window is full.

        The sample is always added regardless of fit status; the agent
        must check fitter.state.model_ready before acting on estimates.
        """
        if len(self._buf) >= self._win:
            self._buf.pop(0)  # drop oldest
        self._buf.append(sample)
        self._state.n_samples = len(self._buf)

        if len(self._buf) >= self._win:
            self._fit()

    @property
    def state(self) -> ModelState:
        """Return a copy of the current ModelState (never mutate it externally)."""
        import copy
        return copy.copy(self._state)

    def reset(self) -> None:
        """Clear buffer and reset state (e.g. after sensor recovery)."""
        self._buf.clear()
        self._state = ModelState()

    # ------------------------------------------------------------------
    # Fitting
    # ------------------------------------------------------------------

    def _fit(self) -> None:
        """Run SLSQP on the current window contents."""
        buf = self._buf  # window is exactly self._win samples

        T_meas = np.array([s.t_meas for s in buf])   # shape (win,)
        u_arr = np.array([s.u for s in buf[:-1]])     # shape (win-1,)  duty during step
        t_amb_arr = np.array([s.t_amb for s in buf[:-1]])  # shape (win-1,)

        # --- Excitation check -------------------------------------------
        u_range = float(np.max(u_arr) - np.min(u_arr))
        low_exc = u_range < self._mc.excitation_amplitude_min
        self._state.low_excitation = low_exc

        # --- Initial guess (previous estimates or midpoint of bounds) ----
        R0 = self._state.r_hat if math.isfinite(self._state.r_hat) else (
            (self._mc.r_min + self._mc.r_max) / 2.0
        )
        C0 = self._state.c_hat if math.isfinite(self._state.c_hat) else (
            (self._mc.c_min + self._mc.c_max) / 2.0
        )
        Q0 = self._state.q_int_hat if math.isfinite(self._state.q_int_hat) else 0.0
        x0 = np.array([R0, C0, Q0])

        bounds = [
            (self._mc.r_min, self._mc.r_max),
            (self._mc.c_min, self._mc.c_max),
            (self._mc.q_internal_min_w, self._mc.q_internal_max_w),
        ]

        args = (T_meas, u_arr, t_amb_arr, self._dt, self._k, self._p_max, self._weights)

        try:
            result: OptimizeResult = minimize(
                _loss,
                x0,
                args=args,
                method="SLSQP",
                bounds=bounds,
                options={"maxiter": self._oc.max_iterations, "ftol": 1e-9},
            )
        except Exception as exc:
            self._state.opt_message = f"Optimiser exception: {exc}"
            self._state.converged = False
            return

        self._state.converged = result.success
        self._state.opt_message = result.message
        self._state.model_ready = True  # set True even if not converged — we have *an* estimate

        R_hat, C_hat, Q_int_hat = result.x
        self._state.r_hat = float(R_hat)
        self._state.c_hat = float(C_hat)
        self._state.q_int_hat = float(Q_int_hat)

        # --- MV&V --------------------------------------------------------
        T_pred = _simulate_1r1c(
            result.x, T_meas[0], u_arr, t_amb_arr, self._dt, self._k, self._p_max
        )
        try:
            rmse, cv_rmse_pct, nmbe_pct = compute_mvv(T_meas[1:], T_pred)
        except ValueError as exc:
            self._state.opt_message += f" | MV&V error: {exc}"
            self._state.model_untrusted = True
            return

        self._state.rmse_c = rmse
        self._state.cv_rmse_pct = cv_rmse_pct
        self._state.nmbe_pct = nmbe_pct

        # --- Flag logic --------------------------------------------------
        mvv_fail = (
            cv_rmse_pct > self._mvc.cv_rmse_max_pct
            or abs(nmbe_pct) > self._mvc.nmbe_max_pct
        )
        self._state.model_untrusted = mvv_fail or low_exc
        self._state.residual_drift = rmse > self._mc.residual_drift_threshold_c
