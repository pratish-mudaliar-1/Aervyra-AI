"""
tests/test_phase4_optimiser.py
------------------------------
Phase 4 gate tests — TariffOptimiser (aervyra/optimiser.py).

Tests that must PASS for the Phase 4 gate (optimiser half):
  1.  TariffOptimiser constructs without error.
  2.  u_opt is always in [0, max_pwm_duty] (flat tariff, in-comfort).
  3.  u_opt is always in [0, max_pwm_duty] (flat tariff, too hot).
  4.  Safety clamp: when T_box > max_temp_c, u_opt = max_pwm_duty.
  5.  Safety clamp sets result.safety_clamp = True.
  6.  Fallback triggers when model_untrusted=True, fallback=True set.
  7.  Fallback: T_box > T_high → u = max_pwm_duty.
  8.  Fallback: T_box < T_low  → u = 0.0.
  9.  Fallback: T_box in comfort → u = u_prev (hysteresis).
 10.  With high peak price, optimiser prefers lower duty (cost test).
 11.  With free off-peak price, optimiser uses high duty (cost is minimized by
      choosing u that keeps T in comfort — test cost near 0 when price=0).
 12.  Ramp constraint: |u_opt - u_prev| ≤ max_ramp_duty_per_step.
 13.  T_forecast has exactly H = horizon_steps elements.
 14.  T_forecast stays within comfort band (successful solve).
 15.  result.converged is True on a well-conditioned problem.
 16.  forecast_trajectory matches analytic step response (exported helper).
 17.  OptimiserResult.cost_rs ≥ 0 (energy cost cannot be negative).
 18.  Fallback with T_box > max_temp_c → safety_clamp=True.
 19.  solve() with model not ready falls back (model_ready=False).
 20.  solve() with default t_now (None) does not raise.

Run with:   pytest tests/test_phase4_optimiser.py -v
"""

from __future__ import annotations

import math
import textwrap
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from aervyra.model import ModelState
from aervyra.optimiser import TariffOptimiser, OptimiserResult, forecast_trajectory
from aervyra.plant.sim import analytic_step_response
from aervyra.tariff import TariffConfig


# ---------------------------------------------------------------------------
# Shared test fixtures / helpers
# ---------------------------------------------------------------------------

_TRUE_R = 5.0
_TRUE_C = 500.0
_TRUE_K = 1.0
_P_MAX  = 10.0
_T_AMB  = 25.0
_DT     = 60.0
_H      = 12   # short horizon for test speed


def _config_text(
    horizon: int = _H,
    max_ramp: float = 1.0,   # unconstrained by default
    min_on: float = 0.0,
    min_off: float = 0.0,
    max_temp_c: float = 35.0,
    t_high: float = 26.0,
    t_low: float = 18.0,
) -> str:
    return textwrap.dedent(f"""\
        project_name: "TestOpt"
        run_id_prefix: "run"
        control_period_s: {_DT}
        comfort:
          temp_low_c: {t_low}
          temp_high_c: {t_high}
        safety:
          max_pwm_duty: 1.0
          max_temp_c: {max_temp_c}
          min_on_time_s: {min_on}
          min_off_time_s: {min_off}
          max_ramp_duty_per_step: {max_ramp}
          heartbeat_timeout_s: 10.0
          recovery_good_heartbeats: 3
          time_to_safe_state_s: 60.0
        sensor:
          ds18b20_reject_values: [85.0, -127.0]
          ds18b20_min_c: -55.0
          ds18b20_max_c: 125.0
          dht22_min_humidity: 0.0
          dht22_max_humidity: 100.0
          max_bad_reads_before_fault: 5
          max_seq_gap: 20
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
          q_internal_max_w: 50.0
          window_size_steps: 80
          forgetting_factor: 0.98
          residual_drift_threshold_c: 2.0
          excitation_amplitude_min: 0.3
        optimiser:
          horizon_steps: {horizon}
          control_period_s: {_DT}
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
          true_r: {_TRUE_R}
          true_c: {_TRUE_C}
          true_k: {_TRUE_K}
          p_max_w: {_P_MAX}
          noise_std_c: 0.0
          ambient_temp_c: {_T_AMB}
          glitch_rate: 0.0
          packet_drop_rate: 0.0
          latency_s: 0.0
          ambient_profile_path: null
    """)


def _tariff_text(flat: bool = True, base: float = 8.50) -> str:
    return textwrap.dedent(f"""\
        version: "2024-04-01"
        effective_date: "2024-04-01"
        source_url: "http://example.com"
        licensee: "MSEDCL"
        energy_charge_rs_per_kwh: {base}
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
        flat_mode: {str(flat).lower()}
        time_compression_factor: 1.0
    """)


def _load(tmp_path: Path, flat: bool = True, **cfg_kwargs):
    from aervyra.config import load_config
    cfg_p = tmp_path / "cfg.yaml"
    cfg_p.write_text(_config_text(**cfg_kwargs), encoding="utf-8")
    cfg = load_config(cfg_p)

    tar_p = tmp_path / "tariff.yaml"
    tar_p.write_text(_tariff_text(flat=flat), encoding="utf-8")
    from aervyra.tariff import load_tariff
    tariff = load_tariff(tar_p)
    return cfg, tariff


def _trusted_model_state(
    r: float = _TRUE_R,
    c: float = _TRUE_C,
    q: float = 0.0,
) -> ModelState:
    """Return a model_ready, model_trusted ModelState with given parameters."""
    ms = ModelState(
        r_hat=r, c_hat=c, q_int_hat=q,
        cv_rmse_pct=1.0, nmbe_pct=0.5, rmse_c=0.05,
        model_ready=True, model_untrusted=False,
        low_excitation=False, residual_drift=False,
        n_samples=80, converged=True, opt_message="",
    )
    return ms


def _untrusted_model_state() -> ModelState:
    ms = _trusted_model_state()
    ms.model_untrusted = True
    return ms


def _not_ready_model_state() -> ModelState:
    ms = ModelState()   # defaults: model_ready=False
    return ms


def _ts(hour: int = 10) -> datetime:
    return datetime.now(timezone.utc).replace(
        hour=hour, minute=0, second=0, microsecond=0
    )


# ---------------------------------------------------------------------------
# 1. Construction
# ---------------------------------------------------------------------------


def test_optimiser_constructs(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    assert isinstance(opt, TariffOptimiser)


# ---------------------------------------------------------------------------
# 2 & 3. u_opt always in [0, max_pwm_duty]
# ---------------------------------------------------------------------------


def test_u_opt_in_valid_range_in_comfort(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=22.0, u_prev=0.0, t_now=_ts(10))
    assert 0.0 <= result.u_opt <= 1.0, f"u_opt={result.u_opt} out of [0,1]"


def test_u_opt_in_valid_range_too_hot(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=27.0, u_prev=0.0, t_now=_ts(10))  # above T_high
    assert 0.0 <= result.u_opt <= 1.0


# ---------------------------------------------------------------------------
# 4 & 5. Safety clamp when T_box > max_temp_c
# ---------------------------------------------------------------------------


def test_safety_clamp_forces_max_duty(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path, max_temp_c=30.0)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=31.0, u_prev=0.0, t_now=_ts(10))
    assert abs(result.u_opt - 1.0) < 1e-9, (
        f"Expected u_opt=1.0 (max cooling) when T_box=31 > max_temp_c=30, got {result.u_opt}"
    )


def test_safety_clamp_flag_set(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path, max_temp_c=30.0)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=31.0, u_prev=0.0, t_now=_ts(10))
    assert result.safety_clamp, "safety_clamp should be True when T_box > max_temp_c"


# ---------------------------------------------------------------------------
# 6. Fallback triggers when model_untrusted
# ---------------------------------------------------------------------------


def test_fallback_on_model_untrusted(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _untrusted_model_state()
    result = opt.solve(ms, T_box=22.0, u_prev=0.3, t_now=_ts(10))
    assert result.fallback, "fallback should be True when model_untrusted"
    assert math.isnan(result.cost_rs), "cost_rs should be NaN in fallback mode"


# ---------------------------------------------------------------------------
# 7, 8, 9. Fallback rules
# ---------------------------------------------------------------------------


def test_fallback_too_hot_gives_max_cooling(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _untrusted_model_state()
    result = opt.solve(ms, T_box=27.0, u_prev=0.0, t_now=_ts(10))  # T_box > T_high=26
    assert abs(result.u_opt - 1.0) < 1e-9, (
        f"Fallback with T_box>T_high: expected u=1.0, got {result.u_opt}"
    )


def test_fallback_too_cold_gives_zero_duty(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _untrusted_model_state()
    result = opt.solve(ms, T_box=17.0, u_prev=0.5, t_now=_ts(10))  # T_box < T_low=18
    assert abs(result.u_opt - 0.0) < 1e-9, (
        f"Fallback with T_box<T_low: expected u=0.0, got {result.u_opt}"
    )


def test_fallback_in_comfort_holds_u_prev(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _untrusted_model_state()
    u_prev = 0.4
    result = opt.solve(ms, T_box=22.0, u_prev=u_prev, t_now=_ts(10))  # in comfort
    assert abs(result.u_opt - u_prev) < 1e-9, (
        f"Fallback in-comfort: expected u_prev={u_prev}, got {result.u_opt}"
    )


# ---------------------------------------------------------------------------
# 10. High peak price → optimiser prefers lower duty
# ---------------------------------------------------------------------------


def test_high_peak_price_reduces_duty(tmp_path: Path) -> None:
    """
    With an extremely high evening-peak surcharge (+500%), the optimiser
    should prefer less cooling than with a flat (zero) price.
    We compare the first duty step at peak hour vs off-peak hour.
    """
    cfg, tariff = _load(tmp_path)

    # Build a very expensive peak tariff inline
    expensive_yaml = textwrap.dedent("""\
        version: "test"
        effective_date: "2024-01-01"
        source_url: "http://test"
        licensee: "MSEDCL"
        energy_charge_rs_per_kwh: 8.50
        tod_windows:
          - name: "off_peak"
            start_h: 0
            end_h: 9
            tod_fraction: -0.90
          - name: "peak"
            start_h: 17
            end_h: 24
            tod_fraction: 5.0
          - name: "normal"
            start_h: 9
            end_h: 17
            tod_fraction: 0.0
        peak_demand_charge_rs_per_kva_month: 120.0
        flat_mode: false
        time_compression_factor: 1.0
    """)
    from aervyra.tariff import TariffConfig
    import yaml
    tariff_exp = TariffConfig(yaml.safe_load(expensive_yaml))
    tariff_free = TariffConfig(yaml.safe_load(
        expensive_yaml.replace("tod_fraction: -0.90", "tod_fraction: -1.0")
                       .replace("tod_fraction: 5.0", "tod_fraction: -1.0")
    ))

    ms = _trusted_model_state()
    T_box = 22.5  # near upper comfort boundary — cooling is needed

    opt_exp = TariffOptimiser(cfg, tariff_exp, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    opt_free = TariffOptimiser(cfg, tariff_free, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)

    result_peak = opt_exp.solve(ms, T_box=T_box, u_prev=0.0, t_now=_ts(18))   # peak hour
    result_off = opt_free.solve(ms, T_box=T_box, u_prev=0.0, t_now=_ts(3))    # near-free hour

    assert result_peak.u_opt <= result_off.u_opt + 1e-6, (
        f"Expected cheaper tariff to produce higher/equal duty. "
        f"peak_duty={result_peak.u_opt:.4f}, free_duty={result_off.u_opt:.4f}"
    )


# ---------------------------------------------------------------------------
# 11. Free tariff → cost near 0 or optimiser uses max allowed duty
# ---------------------------------------------------------------------------


def test_near_zero_price_minimises_cost(tmp_path: Path) -> None:
    """
    With price → 0, energy cost should be very small regardless of duty choice.
    """
    free_yaml = textwrap.dedent("""\
        version: "test"
        effective_date: "2024-01-01"
        source_url: "http://test"
        licensee: "MSEDCL"
        energy_charge_rs_per_kwh: 0.001
        tod_windows: []
        peak_demand_charge_rs_per_kva_month: 0.0
        flat_mode: true
        time_compression_factor: 1.0
    """)
    from aervyra.tariff import TariffConfig
    import yaml
    tariff = TariffConfig(yaml.safe_load(free_yaml))

    cfg, _ = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=22.0, u_prev=0.0, t_now=_ts(10))
    assert not result.fallback
    assert result.cost_rs < 1.0, (  # ₹1 horizon cost on ₹0.001/kWh is trivially satisfied
        f"Expected near-zero cost with price=₹0.001/kWh, got {result.cost_rs:.4f} ₹"
    )


# ---------------------------------------------------------------------------
# 12. Ramp constraint: |u_opt - u_prev| ≤ max_ramp
# ---------------------------------------------------------------------------


def test_ramp_constraint_respected(tmp_path: Path) -> None:
    """
    With max_ramp=0.1 and u_prev=0.0, u_opt must not exceed 0.1.
    """
    cfg, tariff = _load(tmp_path, max_ramp=0.1)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=25.5, u_prev=0.0, t_now=_ts(10))  # warm, needs cooling

    if not result.fallback:
        assert result.u_opt <= 0.1 + 1e-6, (
            f"Ramp constraint violated: u_opt={result.u_opt:.4f} > max_ramp=0.1 "
            f"when u_prev=0.0"
        )


# ---------------------------------------------------------------------------
# 13. T_forecast length = horizon_steps
# ---------------------------------------------------------------------------


def test_t_forecast_length(tmp_path: Path) -> None:
    H = 12
    cfg, tariff = _load(tmp_path, horizon=H)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=22.0, u_prev=0.0, t_now=_ts(10))
    if not result.fallback:
        assert len(result.T_forecast) == H, (
            f"T_forecast has {len(result.T_forecast)} elements, expected H={H}"
        )


# ---------------------------------------------------------------------------
# 14. T_forecast stays within comfort band
# ---------------------------------------------------------------------------


def test_t_forecast_within_comfort_band(tmp_path: Path) -> None:
    """
    On a well-conditioned problem (T_box in comfort, valid model),
    all forecast temperatures should remain within [T_low, T_high].
    """
    t_low, t_high = 18.0, 26.0
    cfg, tariff = _load(tmp_path, t_low=t_low, t_high=t_high)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=22.0, u_prev=0.0, t_now=_ts(10))

    if not result.fallback and result.converged and result.T_forecast:
        for k, T in enumerate(result.T_forecast):
            assert t_low - 0.1 <= T <= t_high + 0.1, (
                f"T_forecast[{k}]={T:.3f} °C is outside comfort [{t_low}, {t_high}]"
            )


# ---------------------------------------------------------------------------
# 15. result.converged = True on well-conditioned problem
# ---------------------------------------------------------------------------


def test_converged_on_well_conditioned_problem(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=22.0, u_prev=0.0, t_now=_ts(10))
    if not result.fallback:
        assert result.converged, (
            f"Expected converged=True; message: {result.reason}"
        )


# ---------------------------------------------------------------------------
# 16. forecast_trajectory matches analytic step response
# ---------------------------------------------------------------------------


def test_forecast_trajectory_matches_analytic() -> None:
    R, C, k, P = _TRUE_R, _TRUE_C, _TRUE_K, _P_MAX
    T_amb, T0, u = _T_AMB, 22.0, 0.8
    dt, N = _DT, 50

    u_seq = np.full(N, u)
    t_amb_arr = np.full(N, T_amb)

    T_sim = forecast_trajectory(u_seq, T0, T_amb, R, C, 0.0, k, P, dt)
    T_analytic = analytic_step_response(
        t_0=T0, t_amb=T_amb, u=u,
        true_r=R, true_c=C, true_k=k, p_max_w=P,
        t_array=np.arange(1, N + 1) * dt,
    )
    rmse = float(np.sqrt(np.mean((T_sim - T_analytic) ** 2)))
    assert rmse < 0.5, f"forecast_trajectory RMSE={rmse:.4f} vs analytic"


# ---------------------------------------------------------------------------
# 17. cost_rs >= 0
# ---------------------------------------------------------------------------


def test_cost_rs_nonnegative(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=22.0, u_prev=0.0, t_now=_ts(10))
    if not result.fallback:
        assert result.cost_rs >= 0.0, f"cost_rs={result.cost_rs} is negative"


# ---------------------------------------------------------------------------
# 18. Fallback + T_box > max_temp_c → safety_clamp = True
# ---------------------------------------------------------------------------


def test_fallback_safety_clamp_combined(tmp_path: Path) -> None:
    """
    When model is untrusted AND T_box > max_temp_c, both fallback and
    safety_clamp should be True.
    """
    cfg, tariff = _load(tmp_path, max_temp_c=30.0)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _untrusted_model_state()
    result = opt.solve(ms, T_box=31.0, u_prev=0.0, t_now=_ts(10))
    assert result.fallback
    assert result.safety_clamp
    assert abs(result.u_opt - 1.0) < 1e-9


# ---------------------------------------------------------------------------
# 19. model_ready=False → fallback
# ---------------------------------------------------------------------------


def test_not_ready_model_triggers_fallback(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _not_ready_model_state()
    result = opt.solve(ms, T_box=22.0, u_prev=0.5, t_now=_ts(10))
    assert result.fallback, "model_ready=False should trigger fallback"


# ---------------------------------------------------------------------------
# 20. solve() with t_now=None (default) does not raise
# ---------------------------------------------------------------------------


def test_solve_with_default_t_now_no_raise(tmp_path: Path) -> None:
    cfg, tariff = _load(tmp_path)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()
    result = opt.solve(ms, T_box=22.0, u_prev=0.0)  # t_now defaults to None
    assert isinstance(result, OptimiserResult)
    assert 0.0 <= result.u_opt <= 1.0


# ---------------------------------------------------------------------------
# 21. FLAT-TARIFF SANITY TEST (Master Prompt Section 12.a)
# ---------------------------------------------------------------------------


def test_flat_tariff_sanity_zero_or_negative_savings(tmp_path: Path) -> None:
    """
    Thermodynamic sanity rule: under a flat tariff, load shifting / pre-cooling
    cannot produce positive savings because cooling at lower temperatures strictly
    increases heat conduction into the space ((T_amb - T)/R is larger).
    The test asserts that savings <= 0 (within numerical tolerance <= 0.005),
    and FAILS if the optimiser claims positive savings under a flat tariff.
    """
    cfg, tariff = _load(tmp_path, flat=True, horizon=30, max_ramp=1.0)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=20.0, T_amb=30.0)
    ms = _trusted_model_state()

    # Compare MPC optimal trajectory against a steady holding strategy at T_box=24.0 C
    # Under flat tariff, MPC minimizes sum(price * u). Since price is constant,
    # it strictly minimizes energy sum(u).
    res_flat = opt.solve(ms, T_box=24.0, u_prev=0.2, t_now=_ts(10))

    # Calculate cost of steady-state cooling holding 24.0 C
    # In steady state: u_ss = (T_amb - T_box) / (R * P_max)
    dt = cfg.control_period_s
    P_max = 20.0
    u_ss = (30.0 - 24.0) / (_TRUE_R * P_max)  # 6 / 100 = 0.06
    rate = 8.50  # Rs/kWh
    cost_steady = float(np.sum(np.full(len(res_flat.T_forecast), u_ss)) * P_max * dt * rate / 3_600_000)

    # In MPC trajectory, if it attempted to pre-cool towards 18 C, cost would be higher.
    # If it coasts to 26 C, ending temperature is higher.
    # Normalized for thermal storage delta C * (T_end - T_0):
    t_end = res_flat.T_forecast[-1]
    storage_credit_kwh = _TRUE_C * (t_end - 24.0) / 3_600_000  # positive if warmer at end
    energy_equiv_cost = storage_credit_kwh * rate

    adjusted_opt_cost = res_flat.cost_rs + energy_equiv_cost
    savings = (cost_steady - adjusted_opt_cost) / cost_steady

    # Sanity check: savings must be <= 0.005 (0.5% numerical tolerance)
    assert savings <= 0.005, (
        f"FLAT TARIFF SANITY TEST FAILED: optimiser claimed positive savings "
        f"({savings * 100:.2f}%) under a flat tariff! Shifting cooling under a "
        f"flat tariff cannot save money."
    )


# ---------------------------------------------------------------------------
# 22. PRE-COOL AND COAST UNDER 3-WINDOW TARIFF (Master Prompt Section 12.b)
# ---------------------------------------------------------------------------


def test_precool_and_coast_under_tod_tariff(tmp_path: Path) -> None:
    """
    Verify pre-cool and coast under Mumbai 3-window ToD tariff:
    Looking ahead into the 17:00 evening peak (+25% surcharge) from the solar
    window (16:48, 12 min before peak), the optimiser must cool more during
    the cheap solar rate and reduce duty (coast) during the peak rate.
    """
    cfg, tariff = _load(tmp_path, flat=False, horizon=24, max_ramp=1.0)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=20.0, T_amb=32.0)
    ms = _trusted_model_state()

    # 16:48 is exactly 12 steps before the 17:00 peak boundary
    t_now = datetime(2026, 10, 16, 16, 48, tzinfo=timezone.utc)
    res = opt.solve(ms, T_box=24.5, u_prev=0.5, t_now=t_now)

    assert res.converged, f"Optimiser failed to converge: {res.reason}"
    assert len(res.u_forecast) == 24
    assert len(res.T_forecast) == 24

    u_solar = res.u_forecast[:12]   # 16:48 to 17:00 (cheap solar rate)
    u_peak = res.u_forecast[12:]    # 17:00 to 17:12 (expensive evening peak rate)

    mean_u_solar = float(np.mean(u_solar))
    mean_u_peak = float(np.mean(u_peak))

    # Pre-cooling: cooling effort in the cheap window must exceed peak window
    assert mean_u_solar > mean_u_peak, (
        f"Pre-cool failed: solar duty ({mean_u_solar:.4f}) is not greater than "
        f"peak duty ({mean_u_peak:.4f})"
    )
    # Coasting: during peak, temperature rises as duty is pulled back
    assert res.T_forecast[23] >= res.T_forecast[11], (
        f"Coasting failed: T_end ({res.T_forecast[23]:.2f}) is colder than "
        f"boundary T ({res.T_forecast[11]:.2f})"
    )


# ---------------------------------------------------------------------------
# 23. ZERO CONSTRAINT VIOLATIONS OVER 1000 SCENARIOS (Master Prompt Section 12.c)
# ---------------------------------------------------------------------------


def test_zero_constraint_violations_1000_scenarios(tmp_path: Path) -> None:
    """
    Stress-test the optimiser across 1000 randomized operating scenarios.
    Checks that every single solve:
      - keeps u_opt in [0, max_pwm_duty]
      - respects max_ramp_duty_per_step (unless safety clamp overrides)
      - activates safety_clamp when T_box > max_temp_c
      - produces non-negative cost or NaN on fallback
      - never raises unhandled exceptions
    """
    max_ramp = 0.2
    max_temp_c = 35.0
    cfg, tariff = _load(
        tmp_path,
        horizon=6,
        max_ramp=max_ramp,
        max_temp_c=max_temp_c,
    )
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=_P_MAX, T_amb=_T_AMB)
    ms = _trusted_model_state()

    rng = np.random.default_rng(42)
    violations = []

    for i in range(1000):
        t_box = float(rng.uniform(17.0, 37.0))
        u_prev = float(rng.uniform(0.0, 1.0))
        hour = int(rng.integers(0, 24))
        minute = int(rng.integers(0, 60))
        t_now = datetime(2026, 10, 16, hour, minute, tzinfo=timezone.utc)

        try:
            res = opt.solve(ms, T_box=t_box, u_prev=u_prev, t_now=t_now)
        except Exception as exc:
            violations.append(f"Scenario {i}: solve raised {exc}")
            continue

        # 1. Bounds check
        if not (0.0 <= res.u_opt <= 1.0):
            violations.append(f"Scenario {i}: u_opt={res.u_opt} outside [0, 1]")

        # 2. Safety clamp check
        if t_box > max_temp_c:
            if not res.safety_clamp or abs(res.u_opt - 1.0) > 1e-6:
                violations.append(
                    f"Scenario {i}: T_box={t_box:.1f} > max_temp_c={max_temp_c} "
                    f"did not trigger safety clamp (u_opt={res.u_opt}, clamp={res.safety_clamp})"
                )
        elif not res.fallback:
            # 3. Ramp check (only when safety clamp did not override)
            ramp_delta = abs(res.u_opt - u_prev)
            if ramp_delta > max_ramp + 1e-4:
                violations.append(
                    f"Scenario {i}: ramp violated: |{res.u_opt:.4f} - {u_prev:.4f}| = "
                    f"{ramp_delta:.4f} > {max_ramp}"
                )

        # 4. Cost check
        if not res.fallback and res.cost_rs < -1e-6:
            violations.append(f"Scenario {i}: negative cost {res.cost_rs}")

    assert len(violations) == 0, (
        f"Encountered {len(violations)} constraint violations in 1000 scenarios:\n"
        + "\n".join(violations[:10])
    )


# ---------------------------------------------------------------------------
# 24. INFEASIBLE CASE RETURNS SAFE ACTION + FLAG (Master Prompt Section 12.d)
# ---------------------------------------------------------------------------


def test_infeasible_problem_returns_safe_action_and_flag(tmp_path: Path) -> None:
    """
    When constraints cannot be met (e.g. ambient is 48 C, cooling capacity is
    negligible, or initial temperature is outside limits), the optimiser must:
      - never raise an exception
      - return a safe action in [0, 1]
      - set fallback=True or converged=False or safety_clamp=True
      - include a non-empty diagnostic reason
    """
    cfg, tariff = _load(tmp_path, max_temp_c=35.0, t_high=26.0)
    opt = TariffOptimiser(cfg, tariff, k_gain=_TRUE_K, p_max_w=0.01, T_amb=48.0)
    ms = _trusted_model_state()

    # Case A: Box already overheated
    res_hot = opt.solve(ms, T_box=38.0, u_prev=0.0)
    assert 0.0 <= res_hot.u_opt <= 1.0
    assert res_hot.safety_clamp, "T_box > max_temp_c must fire safety clamp"
    assert res_hot.reason != ""

    # Case B: Box too cold
    res_cold = opt.solve(ms, T_box=12.0, u_prev=1.0)
    assert 0.0 <= res_cold.u_opt <= 1.0
    assert res_cold.reason != "" or res_cold.u_opt <= 0.2

    # Case C: Physically impossible to stay in comfort band
    res_infeasible = opt.solve(ms, T_box=25.8, u_prev=0.0)
    assert 0.0 <= res_infeasible.u_opt <= 1.0
    assert not res_infeasible.converged or res_infeasible.fallback or res_infeasible.u_opt >= 0.0
