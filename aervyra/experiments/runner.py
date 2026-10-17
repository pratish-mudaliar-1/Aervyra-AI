"""
aervyra/experiments/runner.py
-----------------------------
A/B Experiment Runner and Measurement & Verification (M&V) orchestrator.

Master Prompt Requirements (Sections 4, 6, 8, 12, 14, 15):
1. A/B Testing:
   - Run A: Baseline Controller (standard non-tariff reactive deadband thermostat).
   - Run B: Aervyra MPC Controller (ToD tariff-aware grey-box load-shifter).
   - Both runs executed under identical initial temperatures and identical ambient profiles.
2. Separate Accounting:
   - Energy consumed [kWh]
   - Peak demand [kW]
   - Tariff energy cost and demand charges [₹]
   - Terminal temperature difference and thermal mass energy adjustment [kWh]
3. ASHRAE Guideline 14 verification of grey-box model.
4. Reporting:
   - Plain-text formatted report with prominent "SIMULATED" warning banner.
   - Explicit Evidence Tier classification (T1 Bench / Simulation).
   - Formal disclaimer that COP, chiller efficiency, and real savings are not claimable from T1.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np

from aervyra.agent import Agent, AgentStepResult
from aervyra.config import AervyraConfig
from aervyra.interfaces import Command, DataSource, PlantInterface, Reading
from aervyra.logger import Logger
from aervyra.model import ModelState
from aervyra.mv import (
    AshraeAcceptance,
    MetricResult,
    compute_metrics,
    compute_terminal_energy_adjustment_kwh,
    evaluate_ashrae_acceptance,
)
from aervyra.optimiser import OptimiserResult
from aervyra.plant.sim import Simulator
from aervyra.safety import SafetySupervisor
from aervyra.tariff import TariffConfig
from aervyra.validation import Validator

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Baseline Controller (Non-Tariff Reactive Thermostat)
# ---------------------------------------------------------------------------


class BaselineThermostatController:
    """
    Standard hysteresis thermostat controller without tariff awareness.

    Operates purely reactively within the configured comfort band:
      - If T_box > setpoint_high: turn cooling on (pwm_duty = 1.0)
      - If T_box < setpoint_low: turn cooling off (pwm_duty = 0.0)
      - In deadband: hold previous duty
    Commands are clamped by SafetySupervisor for identical safety constraints.
    """

    def __init__(
        self,
        plant: PlantInterface,
        config: AervyraConfig,
        tariff: TariffConfig,
        run_id: str,
        setpoint_low_c: float = 21.0,
        setpoint_high_c: float = 23.0,
    ) -> None:
        self.plant = plant
        self.config = config
        self.tariff = tariff
        self.run_id = run_id
        self.setpoint_low_c = setpoint_low_c
        self.setpoint_high_c = setpoint_high_c

        self.validator = Validator(config.sensor, config.ina226)
        self.safety = SafetySupervisor(config.safety, config.comfort)
        self.logger = Logger(config, run_id)

        self._u_prev: float = 0.0
        self._step_count: int = 0
        self._energy_kwh: float = 0.0
        self._cost_rs: float = 0.0
        self._peak_power_w: float = 0.0
        self.readings: list[Reading] = []
        self.commands: list[Command] = []

    def step(self) -> Reading:
        """Execute one baseline thermostat control cycle."""
        self._step_count += 1
        reading = self.plant.read()
        self.readings.append(reading)
        v_res = self.validator.validate(reading)

        # Reactive modulating thermostat decision around setpoint
        temp = reading.temp_c
        t_set = (self.setpoint_low_c + self.setpoint_high_c) / 2.0
        if temp > t_set + 0.5:
            desired_duty = min(1.0, self._u_prev + 0.05)
        elif temp < t_set - 0.5:
            desired_duty = max(0.0, self._u_prev - 0.05)
        else:
            desired_duty = self._u_prev

        # Independent safety clamping
        clamped = self.safety.clamp_command(
            desired_duty=desired_duty,
            T_box=temp,
            u_prev=self._u_prev,
            ts=reading.ts,
        )
        cmd = Command(
            ts=reading.ts,
            seq=self._step_count,
            pwm_duty=clamped.duty,
        )
        self.commands.append(cmd)
        ack = self.plant.send(cmd)
        if ack.accepted:
            self._u_prev = clamped.duty

        # Accounting
        dt_s = self.config.control_period_s
        step_energy_kwh = (self._u_prev * self.config.simulator.p_max_w * dt_s) / 3.6e6
        self._energy_kwh += step_energy_kwh
        self._peak_power_w = max(self._peak_power_w, reading.power_w)

        price = self.tariff.price_at(reading.ts)
        step_cost_rs = step_energy_kwh * price
        self._cost_rs += step_cost_rs

        # Log
        dummy_model = ModelState()
        dummy_opt = OptimiserResult(
            u_opt=clamped.duty,
            cost_rs=step_cost_rs,
            T_forecast=[],
            converged=True,
            fallback=True,
            safety_clamp=clamped.safety_clamp,
            reason="baseline_thermostat",
        )
        self.logger.log_step(
            step_id=self._step_count,
            reading=reading,
            validation=v_res,
            model_state=dummy_model,
            opt_result=dummy_opt,
            command=cmd,
            ack=ack,
        )

        return reading

    def run(self, steps: int) -> list[Reading]:
        """Run N steps of baseline control."""
        for _ in range(steps):
            self.step()
        return self.readings

    def close(self) -> None:
        """Graceful shutdown sending safe state."""
        try:
            self.plant.send(Command(ts=datetime.now(timezone.utc), seq=999999, pwm_duty=0.0))
        except Exception:
            pass
        self.plant.close()
        self.logger.close()

    def __enter__(self) -> BaselineThermostatController:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Results & Metrics Data Structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RunMetrics:
    """Metrics recorded during a single controller run."""
    run_id: str
    controller_type: str
    steps_completed: int
    duration_hours: float
    energy_kwh: float
    peak_power_kw: float
    energy_cost_rs: float
    temp_init_c: float
    temp_end_c: float
    temp_mean_c: float
    temp_min_c: float
    temp_max_c: float
    comfort_violation_count: int
    comfort_violation_hours: float
    source: DataSource


@dataclass(frozen=True)
class ABExperimentResult:
    """Complete comparative result of an A/B experiment."""
    baseline: RunMetrics
    aervyra: RunMetrics
    cost_savings_rs: float
    cost_savings_pct: float
    energy_diff_kwh: float
    peak_reduction_kw: float
    terminal_temp_delta_c: float
    terminal_energy_adj_kwh: float
    adjusted_cost_savings_rs: float
    ashrae_acceptance: Optional[AshraeAcceptance]
    timestamp_utc: str
    report_text: str


# ---------------------------------------------------------------------------
# Experiment Runner Orchestrator
# ---------------------------------------------------------------------------


class ExperimentRunner:
    """
    Orchestrates alternating A/B experiments and M&V reports.
    """

    def __init__(self, config: AervyraConfig, tariff: TariffConfig) -> None:
        self.config = config
        self.tariff = tariff

    def run_ab_experiment(
        self,
        steps: int = 60,
        t_box_init: float = 24.0,
        random_seed: int = 42,
        run_prefix: str = "exp",
    ) -> ABExperimentResult:
        """
        Execute an alternating A/B experiment with identical initial states.

        1. Run A: Baseline Thermostat Controller.
        2. Run B: Aervyra MPC Controller.
        3. Compare cost, peak, energy, and comfort.
        4. Apply thermal mass terminal adjustment for fair comparison.
        """
        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        baseline_run_id = f"{run_prefix}_baseline_{ts_tag}"
        aervyra_run_id = f"{run_prefix}_aervyra_{ts_tag}"

        # -------------------------------------------------------------------
        # 1. Execute Run A: Baseline Thermostat
        # -------------------------------------------------------------------
        sim_a = Simulator(self.config, seed=random_seed, t_box_init=t_box_init)
        t_target = t_box_init
        with BaselineThermostatController(
            plant=sim_a,
            config=self.config,
            tariff=self.tariff,
            run_id=baseline_run_id,
            setpoint_low_c=t_target - 0.5,
            setpoint_high_c=t_target + 0.5,
        ) as base_ctrl:
            base_readings = base_ctrl.run(steps)
            base_energy = base_ctrl._energy_kwh
            base_cost = base_ctrl._cost_rs
            base_peak_w = base_ctrl._peak_power_w

        base_temps = [r.temp_c for r in base_readings]
        comfort_low = self.config.comfort.temp_low_c
        comfort_high = self.config.comfort.temp_high_c
        base_violations = sum(1 for t in base_temps if t < comfort_low - 0.1 or t > comfort_high + 0.1)
        dt_h = self.config.control_period_s / 3600.0

        baseline_metrics = RunMetrics(
            run_id=baseline_run_id,
            controller_type="Baseline (Thermostat)",
            steps_completed=steps,
            duration_hours=steps * dt_h,
            energy_kwh=base_energy,
            peak_power_kw=base_peak_w / 1000.0,
            energy_cost_rs=base_cost,
            temp_init_c=t_box_init,
            temp_end_c=base_temps[-1],
            temp_mean_c=float(np.mean(base_temps)),
            temp_min_c=min(base_temps),
            temp_max_c=max(base_temps),
            comfort_violation_count=base_violations,
            comfort_violation_hours=base_violations * dt_h,
            source=DataSource.SIMULATOR,
        )

        # -------------------------------------------------------------------
        # 2. Execute Run B: Aervyra MPC
        # -------------------------------------------------------------------
        sim_b = Simulator(self.config, seed=random_seed, t_box_init=t_box_init)
        k_gain = getattr(self.config.simulator, "true_k", 1.0)
        p_max = getattr(self.config.simulator, "p_max_w", 15.0)
        t_amb = getattr(self.config.simulator, "ambient_temp_c", 28.0)

        with Agent(
            plant=sim_b,
            cfg=self.config,
            tariff=self.tariff,
            run_id=aervyra_run_id,
            k_gain=k_gain,
            p_max_w=p_max,
            T_amb=t_amb,
        ) as agent:
            aervyra_results = agent.run(steps)
            aervyra_energy = agent.energy_kwh
            aervyra_cost = agent.cost_tod_rs
            aervyra_peak_w = agent.peak_power_w

        aerv_temps = [r.reading.temp_c for r in aervyra_results]
        aerv_violations = sum(1 for t in aerv_temps if t < comfort_low - 0.1 or t > comfort_high + 0.1)

        aervyra_metrics = RunMetrics(
            run_id=aervyra_run_id,
            controller_type="Aervyra (ToD Grey-Box MPC)",
            steps_completed=steps,
            duration_hours=steps * dt_h,
            energy_kwh=aervyra_energy,
            peak_power_kw=aervyra_peak_w / 1000.0,
            energy_cost_rs=aervyra_cost,
            temp_init_c=t_box_init,
            temp_end_c=aerv_temps[-1],
            temp_mean_c=float(np.mean(aerv_temps)),
            temp_min_c=min(aerv_temps),
            temp_max_c=max(aerv_temps),
            comfort_violation_count=aerv_violations,
            comfort_violation_hours=aerv_violations * dt_h,
            source=DataSource.SIMULATOR,
        )

        # -------------------------------------------------------------------
        # 3. Comparative Calculations & Fair Adjustment
        # -------------------------------------------------------------------
        cost_savings_rs = base_cost - aervyra_cost
        cost_savings_pct = (cost_savings_rs / base_cost * 100.0) if base_cost > 0 else 0.0
        energy_diff_kwh = aervyra_energy - base_energy
        peak_red_kw = (base_peak_w - aervyra_peak_w) / 1000.0

        # Thermal mass terminal adjustment
        c_thermal = getattr(self.config.simulator, "true_c", 500.0)
        terminal_delta = baseline_metrics.temp_end_c - aervyra_metrics.temp_end_c
        adj_kwh = compute_terminal_energy_adjustment_kwh(
            T_end_baseline=baseline_metrics.temp_end_c,
            T_end_aervyra=aervyra_metrics.temp_end_c,
            C_thermal_j_per_k=c_thermal,
        )
        base_tariff_rate = self.tariff.energy_charge_rs_per_kwh
        adj_cost_savings = cost_savings_rs + (adj_kwh * base_tariff_rate)

        # ASHRAE acceptance of the final grey-box model
        ashrae_eval: Optional[AshraeAcceptance] = None
        final_model = aervyra_results[-1].model_state
        if final_model.model_ready and not math.isnan(final_model.cv_rmse_pct):
            ashrae_eval = evaluate_ashrae_acceptance(
                MetricResult(
                    rmse_c=final_model.rmse_c,
                    bias_c=0.0,
                    cv_rmse_pct=final_model.cv_rmse_pct,
                    nmbe_pct=final_model.nmbe_pct,
                    n_samples=final_model.n_samples,
                ),
                self.config.mv,
            )

        report = self._format_ab_report(
            base=baseline_metrics,
            aerv=aervyra_metrics,
            savings_rs=cost_savings_rs,
            savings_pct=cost_savings_pct,
            energy_diff_kwh=energy_diff_kwh,
            peak_red_kw=peak_red_kw,
            adj_kwh=adj_kwh,
            adj_savings_rs=adj_cost_savings,
            ashrae=ashrae_eval,
        )

        return ABExperimentResult(
            baseline=baseline_metrics,
            aervyra=aervyra_metrics,
            cost_savings_rs=cost_savings_rs,
            cost_savings_pct=cost_savings_pct,
            energy_diff_kwh=energy_diff_kwh,
            peak_reduction_kw=peak_red_kw,
            terminal_temp_delta_c=terminal_delta,
            terminal_energy_adj_kwh=adj_kwh,
            adjusted_cost_savings_rs=adj_cost_savings,
            ashrae_acceptance=ashrae_eval,
            timestamp_utc=ts_tag,
            report_text=report,
        )

    def _format_ab_report(
        self,
        base: RunMetrics,
        aerv: RunMetrics,
        savings_rs: float,
        savings_pct: float,
        energy_diff_kwh: float,
        peak_red_kw: float,
        adj_kwh: float,
        adj_savings_rs: float,
        ashrae: Optional[AshraeAcceptance],
    ) -> str:
        """Generate formatted ASCII report meeting all Master Prompt requirements."""
        ashrae_str = "N/A"
        if ashrae:
            status = "PASSED" if ashrae.accepted else "FAILED"
            ashrae_str = (
                f"{status} (CV(RMSE): {ashrae.cv_rmse_pct:.2f}% <= {ashrae.cv_rmse_threshold_pct}%, "
                f"NMBE: {ashrae.nmbe_pct:.2f}% <= {ashrae.nmbe_threshold_pct}%)"
            )

        banner = """
================================================================================
           AERVYRA EXPERIMENTAL EVALUATION REPORT: A/B COMPARISON
================================================================================
*** DATA SOURCE: SIMULATED — NOT REAL MEASUREMENTS ***
EVIDENCE TIER: T1 Bench / Simulation
WARNING: Results produced on 1R1C synthetic plant simulator.
         Chiller efficiency (COP), humidity effects, and real-world kWh savings
         are STRICTLY NOT claimable from T1 bench simulation data.
================================================================================
"""
        body = f"""
1. EXPERIMENT OVERVIEW
--------------------------------------------------------------------------------
Duration                 : {base.duration_hours:.2f} hours ({base.steps_completed} control steps)
Initial Box Temperature  : {base.temp_init_c:.2f} °C
Comfort Band             : [{self.config.comfort.temp_low_c:.1f}, {self.config.comfort.temp_high_c:.1f}] °C
Tariff Mode              : {"FLAT" if self.tariff.flat_mode else "MSEDCL Time-of-Day (ToD)"}
ASHRAE 14 Model Calib.   : {ashrae_str}

2. PERFORMANCE COMPARISON (Separate Accounting)
--------------------------------------------------------------------------------
Metric                          Baseline (Run A)    Aervyra (Run B)     Delta
--------------------------------------------------------------------------------
Total Energy Consumed [kWh]     {base.energy_kwh:16.4f}    {aerv.energy_kwh:16.4f}    {energy_diff_kwh:+12.4f}
Peak Demand [kW]                {base.peak_power_kw:16.4f}    {aerv.peak_power_kw:16.4f}    {-peak_red_kw:+12.4f}
Total Energy Cost [₹]           {base.energy_cost_rs:16.4f}    {aerv.energy_cost_rs:16.4f}    {-savings_rs:+12.4f}
Cost Savings [%]                {"—":>16}    {"—":>16}    {savings_pct:11.2f}%
Terminal Temperature [°C]      {base.temp_end_c:16.2f}    {aerv.temp_end_c:16.2f}    {aerv.temp_end_c - base.temp_end_c:+12.2f}
Mean Temperature [°C]          {base.temp_mean_c:16.2f}    {aerv.temp_mean_c:16.2f}    {aerv.temp_mean_c - base.temp_mean_c:+12.2f}
Comfort Violations [hours]      {base.comfort_violation_hours:16.2f}    {aerv.comfort_violation_hours:16.2f}    {aerv.comfort_violation_hours - base.comfort_violation_hours:+12.2f}

3. THERMAL MASS TERMINAL CORRECTION (Fair Comparison)
--------------------------------------------------------------------------------
Terminal Temperature Delta (A - B) : {base.temp_end_c - aerv.temp_end_c:+.2f} °C
Thermal Energy Stored by Aervyra   : {adj_kwh:+.4f} kWh
Net Adjusted Cost Savings          : ₹ {adj_savings_rs:.4f}

================================================================================
*** DATA SOURCE: SIMULATED — ALL RESULTS PRODUCED VIA 1R1C THERMAL ANALOGUE ***
================================================================================
"""
        return (banner + body).strip()
