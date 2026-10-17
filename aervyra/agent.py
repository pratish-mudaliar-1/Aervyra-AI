"""
aervyra/agent.py
----------------
Closed-loop agent — the top-level control loop.

One call to agent.step() executes the full pipeline:
    read  →  validate  →  model update  →  optimise  →  send  →  log

The agent owns:
    - PlantInterface   (provided at construction; agent does not create it)
    - Validator        (stateful; reset on link recovery)
    - ModelFitter      (stateful; reset on sensor_fault)
    - TariffOptimiser  (stateless per call)
    - Logger           (stateful; flushed on close)

State machine (link health):
    CONNECTED  → normal operation
    DEGRADED   → heartbeat warnings but still operating on last good reading
    FAULTED    → sensor_fault raised; ModelFitter reset; fallback controller only

Design rules (D21):
    - agent.step() NEVER silently ignores errors.
    - Every dropped/invalid reading increments the fault counter.
    - A rejected Ack (min-run-time) is logged and u_prev is NOT updated.
    - The agent loop advances time unconditionally — one step = one control period.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum, auto
from typing import Optional

from aervyra.config import AervyraConfig
from aervyra.interfaces import Command, DataSource, LinkState, PlantInterface, Reading
from aervyra.logger import Logger, write_sanity_report
from aervyra.model import ModelFitter, ModelSample, ModelState
from aervyra.optimiser import OptimiserResult, TariffOptimiser
from aervyra.safety import SafetySupervisor
from aervyra.tariff import TariffConfig
from aervyra.validation import ValidationResult, Validator

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Agent state
# ---------------------------------------------------------------------------


class AgentHealth(Enum):
    CONNECTED = auto()
    DEGRADED  = auto()
    FAULTED   = auto()


@dataclass
class AgentStepResult:
    """
    Full record of one agent step.  Returned by agent.step() and also
    passed to the Logger.
    """
    step: int
    reading: Reading
    validation: ValidationResult
    model_state: ModelState
    opt_result: OptimiserResult
    command: Command
    ack_accepted: bool
    health: AgentHealth


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class Agent:
    """
    Closed-loop Aervyra agent.

    Parameters
    ----------
    plant    : connected PlantInterface (Simulator in tests; real adapter later)
    cfg      : validated AervyraConfig
    tariff   : loaded TariffConfig
    run_id   : unique run identifier (used in logger and report filenames)
    k_gain   : actuator gain (default: cfg.simulator.true_k)
    p_max_w  : max power [W]  (default: cfg.simulator.p_max_w)
    T_amb    : ambient temperature [°C] (default: cfg.simulator.ambient_temp_c)
    """

    def __init__(
        self,
        plant: PlantInterface,
        cfg: AervyraConfig,
        tariff: TariffConfig,
        run_id: str,
        *,
        k_gain: Optional[float] = None,
        p_max_w: Optional[float] = None,
        T_amb: Optional[float] = None,
    ) -> None:
        self._plant = plant
        self._cfg = cfg
        self._tariff = tariff
        self._run_id = run_id
        self._dt = cfg.control_period_s

        k = k_gain if k_gain is not None else cfg.simulator.true_k
        p = p_max_w if p_max_w is not None else cfg.simulator.p_max_w
        amb = T_amb if T_amb is not None else cfg.simulator.ambient_temp_c

        self._validator = Validator(cfg.sensor, cfg.ina226)
        self._fitter = ModelFitter(cfg, k=k, p_max_w=p)
        self._optimiser = TariffOptimiser(cfg, tariff, k_gain=k, p_max_w=p, T_amb=amb)
        self._supervisor = SafetySupervisor(cfg.safety, cfg.comfort)
        self._logger = Logger(cfg, run_id)

        self._step_count: int = 0
        self._u_prev: float = 0.0
        self._health: AgentHealth = AgentHealth.CONNECTED
        self._last_valid_temp: float = (
            cfg.comfort.temp_low_c + cfg.comfort.temp_high_c
        ) / 2.0

        self._overrun_count: int = 0
        self._last_step_duration_s: float = 0.0

        # Telemetry accumulators for sanity report
        self._energy_kwh: float = 0.0
        self._cost_flat_rs: float = 0.0
        self._cost_tod_rs: float = 0.0
        self._peak_power_w: float = 0.0
        self._source: DataSource = DataSource.SIMULATOR  # updated to HARDWARE if real plant connects

        self._closed = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def step_count(self) -> int:
        return self._step_count

    @property
    def health(self) -> AgentHealth:
        return self._health

    @property
    def model_state(self) -> ModelState:
        return self._fitter.state

    @property
    def supervisor(self) -> SafetySupervisor:
        return self._supervisor

    @property
    def overrun_count(self) -> int:
        return self._overrun_count

    @property
    def last_step_duration_s(self) -> float:
        return self._last_step_duration_s

    @property
    def energy_kwh(self) -> float:
        return self._energy_kwh

    @property
    def cost_flat_rs(self) -> float:
        return self._cost_flat_rs

    @property
    def cost_tod_rs(self) -> float:
        return self._cost_tod_rs

    @property
    def peak_power_w(self) -> float:
        return self._peak_power_w

    def step(self) -> AgentStepResult:
        """Execute one control step. Returns AgentStepResult."""
        if self._closed:
            raise RuntimeError("Agent is closed — call run() or step() before close()")

        t_start = time.perf_counter()
        self._step_count += 1
        t_now = datetime.now(timezone.utc)

        # ----------------------------------------------------------------
        # 1. Heartbeat check
        # ----------------------------------------------------------------
        link = self._plant.heartbeat()
        link_state = self._supervisor.record_heartbeat(link == LinkState.CONNECTED, ts=t_now)
        if link_state != LinkState.CONNECTED:
            self._health = AgentHealth.FAULTED
            _log.error("Step %d: heartbeat lost (state=%s)", self._step_count, link_state.name)
            # Return a minimal faulted result without reading
            return self._make_faulted_step(t_now)

        # ----------------------------------------------------------------
        # 2. Read
        # ----------------------------------------------------------------
        reading = self._plant.read()
        self._source = reading.source

        # ----------------------------------------------------------------
        # 3. Validate
        # ----------------------------------------------------------------
        vresult = self._validator.validate(reading)

        if vresult.sensor_fault:
            self._health = AgentHealth.FAULTED
            _log.error(
                "Step %d: sensor_fault after %d consecutive bad reads",
                self._step_count,
                self._validator.consecutive_bad_count,
            )
            self._fitter.reset()  # clear stale model data

        elif not vresult.is_valid:
            self._health = AgentHealth.DEGRADED
            _log.warning(
                "Step %d: invalid reading — %s",
                self._step_count,
                "; ".join(vresult.reasons),
            )
        else:
            self._health = AgentHealth.CONNECTED
            self._last_valid_temp = reading.temp_c

        # ----------------------------------------------------------------
        # 4. Model update (only on valid temperature)
        # ----------------------------------------------------------------
        if vresult.flags.get("temp_ok", False):
            sample = ModelSample(
                t_meas=reading.temp_c,
                u=self._u_prev,
                t_amb=self._cfg.simulator.ambient_temp_c,
            )
            self._fitter.push(sample)

        ms = self._fitter.state

        # ----------------------------------------------------------------
        # 5. Optimise
        # ----------------------------------------------------------------
        T_box = self._last_valid_temp
        opt_result = self._optimiser.solve(ms, T_box, self._u_prev, t_now=t_now)

        # ----------------------------------------------------------------
        # 6. Send command (supervised pre-send clamp)
        # ----------------------------------------------------------------
        clamped = self._supervisor.clamp_command(
            opt_result.u_opt, T_box, self._u_prev, ts=t_now
        )
        cmd = Command(
            ts=t_now,
            seq=self._step_count,
            pwm_duty=clamped.duty,
        )
        ack = self._plant.send(cmd)

        if ack.accepted:
            self._u_prev = clamped.duty
        else:
            _log.warning(
                "Step %d: command rejected — %s (holding u_prev=%.3f)",
                self._step_count,
                ack.reason,
                self._u_prev,
            )

        # ----------------------------------------------------------------
        # 7. Accumulate energy & cost telemetry
        # ----------------------------------------------------------------
        step_energy_kwh = self._u_prev * self._cfg.simulator.p_max_w * self._dt / 3_600_000
        self._energy_kwh += step_energy_kwh
        price_tod = self._tariff.price_at(reading.ts)
        self._cost_tod_rs += step_energy_kwh * price_tod
        price_flat = self._tariff.energy_charge_rs_per_kwh
        self._cost_flat_rs += step_energy_kwh * price_flat
        self._peak_power_w = max(self._peak_power_w, reading.power_w)

        # ----------------------------------------------------------------
        # 8. Log
        # ----------------------------------------------------------------
        from aervyra.interfaces import Ack
        ack_obj = ack  # already an Ack dataclass

        self._logger.log_step(
            step_id=self._step_count,
            reading=reading,
            validation=vresult,
            model_state=ms,
            opt_result=opt_result,
            command=cmd,
            ack=ack_obj,
        )

        result = AgentStepResult(
            step=self._step_count,
            reading=reading,
            validation=vresult,
            model_state=ms,
            opt_result=opt_result,
            command=cmd,
            ack_accepted=ack.accepted,
            health=self._health,
        )

        _log.debug(
            "Step %d | T=%.3f°C | u=%.3f | model_ready=%s | fallback=%s | health=%s",
            self._step_count,
            reading.temp_c if vresult.flags.get("temp_ok") else float("nan"),
            self._u_prev,
            ms.model_ready,
            opt_result.fallback,
            self._health.name,
        )

        step_duration = time.perf_counter() - t_start
        self._last_step_duration_s = step_duration
        if step_duration > self._dt:
            self._overrun_count += 1
            _log.warning(
                "Step %d overrun: execution took %.3fs > control period %.1fs",
                self._step_count, step_duration, self._dt
            )

        return result

    def run(self, n_steps: int) -> list[AgentStepResult]:
        """Run for n_steps control periods.  Returns list of AgentStepResults."""
        results = []
        for _ in range(n_steps):
            results.append(self.step())
        return results

    def write_report(self, report_path: str) -> None:
        """Write a sanity report to report_path."""
        write_sanity_report(
            path=report_path,
            run_id=self._run_id,
            n_steps=self._step_count,
            dt_s=self._dt,
            source=self._source,
            model_state=self._fitter.state,
            energy_kwh=self._energy_kwh,
            cost_flat_rs=self._cost_flat_rs,
            cost_tod_rs=self._cost_tod_rs,
        )

    def close(self) -> None:
        """Close plant, logger, and mark agent as closed. Idempotent."""
        if not self._closed:
            # Graceful shutdown: command safe state (pwm_duty=0.0) before closing plant
            try:
                safe_cmd = Command(
                    ts=datetime.now(timezone.utc),
                    seq=self._step_count + 1,
                    pwm_duty=0.0,
                )
                self._plant.send(safe_cmd)
                _log.info("Graceful shutdown: safe state (pwm_duty=0.0) sent to plant")
            except Exception as exc:
                _log.warning("Could not send safe shutdown command to plant: %s", exc)

            self._logger.close()
            self._plant.close()
            self._closed = True

    def __enter__(self) -> "Agent":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _make_faulted_step(self, t_now: datetime) -> AgentStepResult:
        """Return a minimal faulted step result (heartbeat lost)."""
        from aervyra.interfaces import Ack
        from aervyra.model import ModelState
        from aervyra.optimiser import OptimiserResult

        dummy_reading = Reading(
            ts=t_now,
            seq=self._step_count,
            temp_c=0.0,
            humidity_pct=0.0,
            bus_v=0.0,
            current_a=0.0,
            power_w=0.0,
            valid_flags={k: False for k in
                         ["temp_ok", "humidity_ok", "bus_v_ok",
                          "current_ok", "power_ok", "seq_ok", "ts_ok"]},
            source=self._source,
        )
        from aervyra.validation import ValidationResult
        vresult = ValidationResult(
            flags={k: False for k in dummy_reading.valid_flags},
            reasons=["heartbeat_lost"],
            sensor_fault=True,
        )
        dummy_ack = Ack(ts=t_now, seq=self._step_count, accepted=False,
                        reason="heartbeat_lost")
        ms = self._fitter.state
        opt_result = OptimiserResult(
            u_opt=0.0, cost_rs=float("nan"), T_forecast=[],
            converged=False, fallback=True, safety_clamp=False,
            reason="heartbeat_lost",
        )
        cmd = Command(ts=t_now, seq=self._step_count, pwm_duty=0.0)

        self._logger.log_step(
            step_id=self._step_count,
            reading=dummy_reading,
            validation=vresult,
            model_state=ms,
            opt_result=opt_result,
            command=cmd,
            ack=dummy_ack,
        )

        return AgentStepResult(
            step=self._step_count,
            reading=dummy_reading,
            validation=vresult,
            model_state=ms,
            opt_result=opt_result,
            command=cmd,
            ack_accepted=False,
            health=AgentHealth.FAULTED,
        )
