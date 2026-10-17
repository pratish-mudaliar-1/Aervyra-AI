"""
aervyra/mv.py
-------------
Measurement and Verification (M&V) engine per ASHRAE Guideline 14-2014.

Core Deliverables (Master Prompt Sections 6, 7.3, 8, 12, 14):
1. ASHRAE Guideline 14 Metrics:
   - Root Mean Square Error (RMSE) [°C]
   - Mean Bias Error (NMBE) [%]
   - Coefficient of Variation of RMSE (CV(RMSE)) [%]
2. Acceptance evaluation:
   - Hourly CV(RMSE) <= cv_rmse_max_pct (config default 30.0%)
   - |NMBE| <= nmbe_max_pct (config default 10.0%)
3. Baseline comparators (Section 7.3):
   - Persistence model (T_{t+k} = T_t)
   - Simple Linear Regression (OLS on T_box, T_amb, u)
4. Model comparison on strictly time-ordered train/test split (never shuffled).
5. Fair comparison thermal mass terminal adjustment for A/B tests.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Protocol, Sequence

import numpy as np

from aervyra.config import MvConfig


# ---------------------------------------------------------------------------
# Data Structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MetricResult:
    """Statistical error metrics for thermal model predictions."""
    rmse_c: float
    bias_c: float
    cv_rmse_pct: float
    nmbe_pct: float
    n_samples: int


@dataclass(frozen=True)
class AshraeAcceptance:
    """Evaluation against ASHRAE Guideline 14 thresholds."""
    accepted: bool
    cv_rmse_pct: float
    cv_rmse_threshold_pct: float
    cv_rmse_ok: bool
    nmbe_pct: float
    nmbe_threshold_pct: float
    nmbe_ok: bool
    reasons: list[str]


@dataclass(frozen=True)
class ModelComparisonResult:
    """Held-out performance comparison between Grey-Box, Persistence, and Linear Regression."""
    greybox_metrics: MetricResult
    persistence_metrics: MetricResult
    linear_metrics: MetricResult
    greybox_beats_persistence: bool
    greybox_beats_linear: bool
    greybox_accepted_ashrae: AshraeAcceptance


# ---------------------------------------------------------------------------
# Statistical Calculations
# ---------------------------------------------------------------------------


def compute_metrics(
    T_meas: np.ndarray | Sequence[float],
    T_pred: np.ndarray | Sequence[float],
) -> MetricResult:
    """
    Compute RMSE, Bias, CV(RMSE), and NMBE per ASHRAE Guideline 14.

    Equations:
        RMSE     = sqrt( (1/N) * sum( (T_pred - T_meas)^2 ) )
        Bias     = (1/N) * sum( T_pred - T_meas )
        CV(RMSE) = 100 * (RMSE / |mean(T_meas)|)
        NMBE     = 100 * (Bias / |mean(T_meas)|)

    Raises:
        ValueError if lengths mismatch, empty, or mean(T_meas) effectively zero.
    """
    meas = np.asarray(T_meas, dtype=float)
    pred = np.asarray(T_pred, dtype=float)

    if meas.shape != pred.shape:
        raise ValueError(f"Array shapes mismatch: {meas.shape} vs {pred.shape}")
    if len(meas) == 0:
        raise ValueError("Cannot compute metrics on empty arrays")

    n = len(meas)
    residuals = pred - meas
    rmse = float(np.sqrt(np.mean(residuals ** 2)))
    bias = float(np.mean(residuals))
    mean_meas = float(np.mean(meas))

    if abs(mean_meas) < 1e-6:
        raise ValueError(
            f"mean(T_meas)={mean_meas:.6f} °C is effectively zero; "
            "CV(RMSE) and NMBE are mathematically undefined."
        )

    cv_rmse_pct = 100.0 * (rmse / abs(mean_meas))
    nmbe_pct = 100.0 * (bias / abs(mean_meas))

    return MetricResult(
        rmse_c=rmse,
        bias_c=bias,
        cv_rmse_pct=cv_rmse_pct,
        nmbe_pct=nmbe_pct,
        n_samples=n,
    )


def evaluate_ashrae_acceptance(
    metrics: MetricResult,
    config: MvConfig,
) -> AshraeAcceptance:
    """
    Check if a model passes ASHRAE Guideline 14 acceptance criteria.

    Criteria:
      - CV(RMSE) <= cv_rmse_max_pct (typically 30.0% for hourly models)
      - |NMBE| <= nmbe_max_pct (typically 10.0%)
    """
    reasons: list[str] = []
    cv_ok = metrics.cv_rmse_pct <= config.cv_rmse_max_pct
    if not cv_ok:
        reasons.append(
            f"CV(RMSE)={metrics.cv_rmse_pct:.2f}% exceeds threshold {config.cv_rmse_max_pct:.2f}%"
        )

    nmbe_ok = abs(metrics.nmbe_pct) <= config.nmbe_max_pct
    if not nmbe_ok:
        reasons.append(
            f"|NMBE|={abs(metrics.nmbe_pct):.2f}% exceeds threshold {config.nmbe_max_pct:.2f}%"
        )

    accepted = cv_ok and nmbe_ok
    if accepted:
        reasons.append("Model satisfies ASHRAE Guideline 14 calibrated acceptance thresholds.")

    return AshraeAcceptance(
        accepted=accepted,
        cv_rmse_pct=metrics.cv_rmse_pct,
        cv_rmse_threshold_pct=config.cv_rmse_max_pct,
        cv_rmse_ok=cv_ok,
        nmbe_pct=metrics.nmbe_pct,
        nmbe_threshold_pct=config.nmbe_max_pct,
        nmbe_ok=nmbe_ok,
        reasons=reasons,
    )


# ---------------------------------------------------------------------------
# Baseline Predictors (Persistence & Linear Regression)
# ---------------------------------------------------------------------------


class BaselinePredictor(Protocol):
    """Protocol for temperature forecasting baseline models."""
    def predict(self, T_init: float, T_amb: np.ndarray, u: np.ndarray) -> np.ndarray:
        ...


class PersistencePredictor:
    """
    Persistence baseline:
        T_{t+k} = T_init  for all k in horizon.
    Assumes no temperature change regardless of inputs.
    """
    def predict(self, T_init: float, T_amb: np.ndarray, u: np.ndarray) -> np.ndarray:
        length = len(u)
        return np.full(length, fill_value=T_init, dtype=float)


class LinearRegressionBaseline:
    """
    Simple ordinary least squares (OLS) linear model:
        T_{t+1} - T_t = beta_0 + beta_1 * (T_amb - T_t) + beta_2 * u_t

    Trained on time-ordered samples without shuffling.
    Used as an empirical baseline to verify that grey-box 1R1C physics outperforms
    simple linear regression.
    """
    def __init__(self) -> None:
        self.fitted: bool = False
        self.beta: np.ndarray = np.zeros(3)  # [intercept, delta_t_amb, u]

    def fit(self, T_meas: np.ndarray, T_amb: np.ndarray, u: np.ndarray) -> None:
        """
        Fit model using OLS on historical step differences.
        """
        if len(T_meas) < 4 or len(T_meas) != len(T_amb) or len(T_meas) != len(u):
            raise ValueError("Insufficient or mismatched samples for linear regression fit")

        # Step-by-step delta
        dT = T_meas[1:] - T_meas[:-1]
        t_delta = T_amb[:-1] - T_meas[:-1]
        u_in = u[:-1]

        # Feature matrix: [1, (T_amb - T), u]
        X = np.column_stack([np.ones_like(dT), t_delta, u_in])
        y = dT

        # OLS fit
        coeffs, _, _, _ = np.linalg.lstsq(X, y, rcond=None)
        self.beta = coeffs
        self.fitted = True

    def predict(self, T_init: float, T_amb: np.ndarray, u: np.ndarray) -> np.ndarray:
        """
        Simulate trajectory step-by-step using fitted linear coefficients.
        """
        if not self.fitted:
            raise RuntimeError("LinearRegressionBaseline must be fitted before predict()")

        n = len(u)
        preds = np.zeros(n, dtype=float)
        T_curr = T_init

        b0, b1, b2 = self.beta
        for i in range(n):
            delta = b0 + b1 * (T_amb[i] - T_curr) + b2 * u[i]
            T_next = T_curr + delta
            preds[i] = T_next
            T_curr = T_next

        return preds


# ---------------------------------------------------------------------------
# Baseline & Model Comparison Evaluator
# ---------------------------------------------------------------------------


def compare_models(
    T_train: np.ndarray,
    T_amb_train: np.ndarray,
    u_train: np.ndarray,
    T_test: np.ndarray,
    T_amb_test: np.ndarray,
    u_test: np.ndarray,
    T_greybox_pred: np.ndarray,
    config: MvConfig,
) -> ModelComparisonResult:
    """
    Evaluate Grey-Box model against Persistence and Linear Regression on held-out test data.

    Enforces Master Prompt Section 7.3:
      - Strictly time-ordered split (train precedes test; no shuffling).
      - Comparison of RMSE, Bias, CV(RMSE), and NMBE.
      - Evaluation against ASHRAE Guideline 14 acceptance.
    """
    if len(T_test) != len(T_greybox_pred):
        raise ValueError(
            f"Test ground truth length {len(T_test)} != Grey-box predictions {len(T_greybox_pred)}"
        )

    T_init = float(T_train[-1])  # Initial state entering test period

    # 1. Persistence Baseline
    persistence = PersistencePredictor()
    T_persistence_pred = persistence.predict(T_init, T_amb_test, u_test)

    # 2. Linear Regression Baseline
    linear_model = LinearRegressionBaseline()
    linear_model.fit(T_train, T_amb_train, u_train)
    T_linear_pred = linear_model.predict(T_init, T_amb_test, u_test)

    # Compute metrics for all three
    gb_metrics = compute_metrics(T_test, T_greybox_pred)
    pers_metrics = compute_metrics(T_test, T_persistence_pred)
    lin_metrics = compute_metrics(T_test, T_linear_pred)

    gb_acceptance = evaluate_ashrae_acceptance(gb_metrics, config)

    # Grey-box beats baselines if its RMSE is lower
    beats_pers = gb_metrics.rmse_c < pers_metrics.rmse_c
    beats_lin = gb_metrics.rmse_c < lin_metrics.rmse_c

    return ModelComparisonResult(
        greybox_metrics=gb_metrics,
        persistence_metrics=pers_metrics,
        linear_metrics=lin_metrics,
        greybox_beats_persistence=beats_pers,
        greybox_beats_linear=beats_lin,
        greybox_accepted_ashrae=gb_acceptance,
    )


# ---------------------------------------------------------------------------
# Thermal Mass Terminal Adjustment (Fair Comparison)
# ---------------------------------------------------------------------------


def compute_terminal_energy_adjustment_kwh(
    T_end_baseline: float,
    T_end_aervyra: float,
    C_thermal_j_per_k: float,
) -> float:
    """
    Compute thermal energy correction (in kWh) to account for difference in end temperatures.

    Master Prompt Section 4:
        "subject to: ... the SAME end temperature as the baseline run (fair comparison)."

    If Aervyra leaves the box colder than the baseline (T_end_aervyra < T_end_baseline),
    it stored extra thermal energy (pre-cooling buffer), so the baseline received
    an unfair advantage. Conversely, if Aervyra leaves the box warmer, it under-cooled.

    Delta E [J] = C * (T_end_baseline - T_end_aervyra)
    Delta E [kWh] = Delta E [J] / 3,600,000

    Positive value means Aervyra stored additional cooling energy.
    """
    delta_t = T_end_baseline - T_end_aervyra
    delta_joules = C_thermal_j_per_k * delta_t
    return float(delta_joules / 3.6e6)
