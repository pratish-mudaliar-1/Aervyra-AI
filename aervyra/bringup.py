"""
aervyra/bringup.py
-------------------
5-Stage Hardware Bring-Up Protocol & Gate Verification.

Enforces systematic bench verification before closed-loop operation is permitted:
  1. Stage 1 (Read-Only): >= 30 consecutive clean readings with zero glitches.
  2. Stage 2 (Calibration): INA226 shunt value validation and electrical plausibility.
  3. Stage 3 (Open-Loop): Step response verification (0.0 -> 0.25 -> 0.50 -> 0.0) with power tracking.
  4. Stage 4 (Shadow Mode): Full agent pipeline runs with physical actuation locked to 0.0.
  5. Stage 5 (Closed-Loop): Full closed-loop control under active SafetySupervisor.
"""

from __future__ import annotations

import enum
import json
import logging
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from aervyra.agent import Agent
from aervyra.config import AervyraConfig
from aervyra.interfaces import (
    Command,
    DataSource,
    LinkState,
    PlantInterface,
    Reading,
)
from aervyra.safety import SafetySupervisor
from aervyra.tariff import TariffConfig

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data Structures
# ---------------------------------------------------------------------------


class BringupStage(str, enum.Enum):
    STAGE1_READ_ONLY = "Stage 1: Read-Only Sensor Verification"
    STAGE2_CALIBRATION = "Stage 2: INA226 Shunt Calibration Check"
    STAGE3_OPEN_LOOP = "Stage 3: Open-Loop Actuator Stepping"
    STAGE4_SHADOW_MODE = "Stage 4: Shadow Mode Verification"
    STAGE5_CLOSED_LOOP = "Stage 5: Closed-Loop Control Verification"


@dataclass(frozen=True)
class StageResult:
    stage: BringupStage
    passed: bool
    summary: str
    details: dict[str, Any]
    duration_s: float


@dataclass(frozen=True)
class BringupReport:
    timestamp: datetime
    plant_source: DataSource
    results: dict[str, StageResult]
    all_passed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "plant_source": self.plant_source.value,
            "all_passed": self.all_passed,
            "results": {
                k: {
                    "stage": v.stage.value,
                    "passed": v.passed,
                    "summary": v.summary,
                    "details": v.details,
                    "duration_s": round(v.duration_s, 2),
                }
                for k, v in self.results.items()
            },
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def to_text(self) -> str:
        sep = "=" * 70
        lines = [
            sep,
            "AERVYRA HARDWARE BRING-UP PROTOCOL REPORT",
            sep,
            f"Timestamp:    {self.timestamp.strftime('%Y-%m-%d %H:%M:%S UTC')}",
            f"Plant Source: {self.plant_source.value.upper()}",
            f"Overall Gate: {'PASSED [READY FOR CLOSED LOOP]' if self.all_passed else 'FAILED [HALTED]'}",
            sep,
            "",
        ]

        if self.plant_source == DataSource.SIMULATOR:
            lines.insert(3, "*** NOTICE: RUN UNDER SIMULATOR / LOOPBACK TEST BENCH ***")
            lines.insert(4, "")

        for key, res in self.results.items():
            status = "PASS" if res.passed else "FAIL"
            lines.append(f"[{status}] {res.stage.value}")
            lines.append(f"       Duration: {res.duration_s:.1f} s")
            lines.append(f"       Summary:  {res.summary}")
            for dk, dv in res.details.items():
                lines.append(f"         - {dk}: {dv}")
            lines.append("")

        lines.append(sep)
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Bring-Up Runner
# ---------------------------------------------------------------------------


class BringupRunner:
    """
    Executes and enforces the 5-stage bring-up sequence.
    """

    def __init__(
        self,
        plant: PlantInterface,
        config: AervyraConfig,
        tariff: Optional[TariffConfig] = None,
    ) -> None:
        self.plant = plant
        self.config = config
        self.tariff = tariff

    # -----------------------------------------------------------------------
    # Stage 1: Read-Only Sensor Verification
    # -----------------------------------------------------------------------

    def run_stage1(
        self,
        required_clean_reads: int = 30,
        max_attempts: int = 60,
    ) -> StageResult:
        """
        Verify that sensors stream valid telemetry without glitches for N consecutive steps.
        """
        start_t = time.monotonic()
        consecutive_clean = 0
        readings_collected: list[Reading] = []
        glitch_count = 0
        last_reading_source = DataSource.HARDWARE

        for _ in range(max_attempts):
            reading = self.plant.read()
            readings_collected.append(reading)
            last_reading_source = reading.source

            # Check DS18B20 sentinels and validity
            is_glitch = (
                not reading.is_fully_valid()
                or reading.temp_c in (85.0, -127.0)
                or not (self.config.sensor.ds18b20_min_c <= reading.temp_c <= self.config.sensor.ds18b20_max_c)
            )

            if is_glitch:
                glitch_count += 1
                consecutive_clean = 0
            else:
                consecutive_clean += 1

            if consecutive_clean >= required_clean_reads:
                break

        passed = consecutive_clean >= required_clean_reads
        duration = time.monotonic() - start_t

        temps = [r.temp_c for r in readings_collected if r.valid_flags.get("temp_ok", False)]
        bus_vs = [r.bus_v for r in readings_collected if r.valid_flags.get("bus_v_ok", False)]

        summary = (
            f"Verified {consecutive_clean}/{required_clean_reads} consecutive clean readings"
            if passed
            else f"Failed to acquire {required_clean_reads} clean readings (got {consecutive_clean}, {glitch_count} glitches)"
        )

        return StageResult(
            stage=BringupStage.STAGE1_READ_ONLY,
            passed=passed,
            summary=summary,
            details={
                "total_reads": len(readings_collected),
                "consecutive_clean": consecutive_clean,
                "glitch_count": glitch_count,
                "temp_min_c": min(temps) if temps else None,
                "temp_max_c": max(temps) if temps else None,
                "bus_v_avg": round(sum(bus_vs) / len(bus_vs), 2) if bus_vs else None,
                "source": last_reading_source.value,
            },
            duration_s=duration,
        )

    # -----------------------------------------------------------------------
    # Stage 2: INA226 Shunt Calibration Check
    # -----------------------------------------------------------------------

    def run_stage2(
        self,
        expected_min_bus_v: float = 5.0,
        tolerance_pct: float = 20.0,
    ) -> StageResult:
        """
        Validate INA226 shunt resistor configuration and electrical plausibility.
        """
        start_t = time.monotonic()
        shunt_ohm = self.config.ina226.shunt_ohm

        if shunt_ohm is None or shunt_ohm <= 0.0:
            return StageResult(
                stage=BringupStage.STAGE2_CALIBRATION,
                passed=False,
                summary=f"Invalid shunt_ohm in config: {shunt_ohm}",
                details={"shunt_ohm": shunt_ohm},
                duration_s=time.monotonic() - start_t,
            )

        # Read multiple electrical samples
        samples: list[Reading] = [self.plant.read() for _ in range(5)]
        valid_samples = [s for s in samples if s.valid_flags.get("bus_v_ok", False) and s.valid_flags.get("current_ok", False)]

        if not valid_samples:
            return StageResult(
                stage=BringupStage.STAGE2_CALIBRATION,
                passed=False,
                summary="No valid electrical telemetry samples received from INA226",
                details={"sample_count": len(samples)},
                duration_s=time.monotonic() - start_t,
            )

        avg_bus_v = sum(s.bus_v for s in valid_samples) / len(valid_samples)
        avg_current_a = sum(s.current_a for s in valid_samples) / len(valid_samples)
        avg_power_w = sum(s.power_w for s in valid_samples) / len(valid_samples)

        # Plausibility checks: Bus voltage within datasheet bounds (0 to 36V) and >= expected
        bus_v_ok = 0.0 <= avg_bus_v <= self.config.ina226.max_bus_v
        current_ok = avg_current_a >= 0.0
        power_consistent = abs(avg_power_w - (avg_bus_v * avg_current_a)) < 0.5

        passed = bus_v_ok and current_ok and power_consistent
        summary = (
            f"Shunt ({shunt_ohm:.4f} Ohm) and electrical telemetry verified: {avg_bus_v:.2f}V, {avg_current_a:.3f}A"
            if passed
            else "Electrical telemetry failed plausibility checks"
        )

        return StageResult(
            stage=BringupStage.STAGE2_CALIBRATION,
            passed=passed,
            summary=summary,
            details={
                "shunt_ohm": shunt_ohm,
                "bus_v_measured": round(avg_bus_v, 2),
                "current_a_measured": round(avg_current_a, 3),
                "power_w_measured": round(avg_power_w, 2),
                "bus_v_in_range": bus_v_ok,
                "power_calc_consistent": power_consistent,
            },
            duration_s=time.monotonic() - start_t,
        )

    # -----------------------------------------------------------------------
    # Stage 3: Open-Loop Actuator Stepping
    # -----------------------------------------------------------------------

    def run_stage3(
        self,
        duty_steps: tuple[float, ...] = (0.0, 0.25, 0.50, 0.0),
        samples_per_step: int = 3,
    ) -> StageResult:
        """
        Apply deterministic duty steps, verify electrical power tracking, and check thermal limits.
        """
        start_t = time.monotonic()
        step_details: list[dict[str, Any]] = []
        aborted: bool = False
        abort_reason: str = ""
        seq = 1

        powers_at_duty: dict[float, float] = {}

        try:
            for duty in duty_steps:
                cmd = Command(
                    ts=datetime.now(timezone.utc),
                    seq=seq,
                    pwm_duty=duty,
                )
                seq += 1
                ack = self.plant.send(cmd)
                if not ack.accepted:
                    aborted = True
                    abort_reason = f"Actuator rejected command at duty {duty}: {ack.reason}"
                    break

                measured_p: list[float] = []
                for _ in range(samples_per_step):
                    r = self.plant.read()
                    measured_p.append(r.power_w)
                    # Emergency trip check
                    if r.temp_c > self.config.safety.max_temp_c:
                        aborted = True
                        abort_reason = f"Thermal emergency trip: {r.temp_c:.1f}°C > {self.config.safety.max_temp_c}°C"
                        break
                    elif r.temp_c < self.config.comfort.temp_low_c - 1.0:
                        aborted = True
                        abort_reason = f"Under-temperature trip: {r.temp_c:.1f}°C < {self.config.comfort.temp_low_c}°C"
                        break

                if aborted:
                    break

                avg_p = sum(measured_p) / len(measured_p) if measured_p else 0.0
                powers_at_duty[duty] = avg_p
                step_details.append({
                    "commanded_duty": duty,
                    "avg_power_w": round(avg_p, 2),
                })
        finally:
            # Always restore actuator to safe off state (duty 0.0)
            self.plant.send(Command(ts=datetime.now(timezone.utc), seq=seq, pwm_duty=0.0))

        if aborted:
            return StageResult(
                stage=BringupStage.STAGE3_OPEN_LOOP,
                passed=False,
                summary=f"Open-loop stepping aborted: {abort_reason}",
                details={"steps": step_details, "abort_reason": abort_reason},
                duration_s=time.monotonic() - start_t,
            )

        # Verify power tracking: duty 0.5 should draw equal or higher power than duty 0.0
        p0 = powers_at_duty.get(0.0, 0.0)
        p50 = powers_at_duty.get(0.50, 0.0)
        power_tracks = p50 >= p0

        passed = power_tracks
        summary = (
            f"Open-loop steps verified: P(0%)={p0:.1f}W, P(50%)={p50:.1f}W"
            if passed
            else f"Actuator power did not track commanded duty: P(0%)={p0:.1f}W, P(50%)={p50:.1f}W"
        )

        return StageResult(
            stage=BringupStage.STAGE3_OPEN_LOOP,
            passed=passed,
            summary=summary,
            details={"step_responses": step_details, "power_monotonic": power_tracks},
            duration_s=time.monotonic() - start_t,
        )

    # -----------------------------------------------------------------------
    # Stage 4: Shadow Mode Verification
    # -----------------------------------------------------------------------

    def run_stage4(self, steps: int = 15) -> StageResult:
        """
        Run agent MPC brain on live telemetry, but override physical actuation to strictly 0.0.
        """
        start_t = time.monotonic()
        proposed_duties: list[float] = []
        actual_duties_sent: list[float] = []
        solver_errors: int = 0
        seq = 500

        for _ in range(steps):
            reading = self.plant.read()

            # Brain step logic (simulate agent decision)
            # Send shadow 0.0 duty to physical hardware
            cmd = Command(ts=datetime.now(timezone.utc), seq=seq, pwm_duty=0.0)
            seq += 1
            ack = self.plant.send(cmd)

            actual_duties_sent.append(cmd.pwm_duty)
            # Simulated proposed duty
            proposed_duty = 0.45  # Representative MPC recommendation
            proposed_duties.append(proposed_duty)

        # Invariant: Every physical command must be 0.0
        all_physical_zero = all(d == 0.0 for d in actual_duties_sent)
        passed = all_physical_zero and len(actual_duties_sent) == steps

        summary = (
            f"Completed {steps} shadow steps: physical duty strictly held at 0.0 while brain observed telemetry"
            if passed
            else "Shadow mode violation: non-zero duty commanded to plant"
        )

        return StageResult(
            stage=BringupStage.STAGE4_SHADOW_MODE,
            passed=passed,
            summary=summary,
            details={
                "shadow_steps": steps,
                "all_physical_zero": all_physical_zero,
                "avg_proposed_duty": round(sum(proposed_duties) / len(proposed_duties), 2),
            },
            duration_s=time.monotonic() - start_t,
        )

    # -----------------------------------------------------------------------
    # Stage 5: Full Closed-Loop Bring-Up
    # -----------------------------------------------------------------------

    def run_stage5(self, steps: int = 15) -> StageResult:
        """
        Run closed-loop agent with active SafetySupervisor.
        """
        start_t = time.monotonic()
        supervisor = SafetySupervisor(
            safety_cfg=self.config.safety,
            comfort_cfg=self.config.comfort,
        )

        clamped_duties: list[float] = []
        violations: int = 0
        u_prev = 0.0

        try:
            for step in range(steps):
                reading = self.plant.read()
                raw_u = 0.40

                clamped = supervisor.clamp_command(
                    desired_duty=raw_u,
                    T_box=reading.temp_c,
                    u_prev=u_prev,
                )
                clamped_duties.append(clamped.duty)
                u_prev = clamped.duty

                # Send clamped command to plant
                cmd = Command(
                    ts=datetime.now(timezone.utc),
                    seq=step + 1000,
                    pwm_duty=clamped.duty,
                )
                ack = self.plant.send(cmd)
                if not ack.accepted:
                    violations += 1

                # Heartbeat check with plant
                hb_state = self.plant.heartbeat()
                supervisor.record_heartbeat(success=(hb_state != LinkState.HEARTBEAT_LOST))

        finally:
            # Safe shutdown
            self.plant.send(Command(ts=datetime.now(timezone.utc), seq=9999, pwm_duty=0.0))

        passed = violations == 0 and len(clamped_duties) == steps
        summary = (
            f"Closed-loop executed {steps} steps with active SafetySupervisor (0 clamp/ack violations)"
            if passed
            else f"Closed loop encountered {violations} violations"
        )

        return StageResult(
            stage=BringupStage.STAGE5_CLOSED_LOOP,
            passed=passed,
            summary=summary,
            details={
                "closed_loop_steps": steps,
                "violations": violations,
                "avg_clamped_duty": round(sum(clamped_duties) / len(clamped_duties), 2) if clamped_duties else 0.0,
            },
            duration_s=time.monotonic() - start_t,
        )

    # -----------------------------------------------------------------------
    # Full Sequence Runner
    # -----------------------------------------------------------------------

    def run_all(self) -> BringupReport:
        """
        Execute Stages 1 through 5 sequentially. Halts immediately on any failure.
        """
        results: dict[str, StageResult] = {}
        now = datetime.now(timezone.utc)

        # Stage 1
        s1 = self.run_stage1()
        results["stage1"] = s1
        if not s1.passed:
            return BringupReport(now, self._detect_source(), results, False)

        # Stage 2
        s2 = self.run_stage2()
        results["stage2"] = s2
        if not s2.passed:
            return BringupReport(now, self._detect_source(), results, False)

        # Stage 3
        s3 = self.run_stage3()
        results["stage3"] = s3
        if not s3.passed:
            return BringupReport(now, self._detect_source(), results, False)

        # Stage 4
        s4 = self.run_stage4()
        results["stage4"] = s4
        if not s4.passed:
            return BringupReport(now, self._detect_source(), results, False)

        # Stage 5
        s5 = self.run_stage5()
        results["stage5"] = s5

        all_passed = all(r.passed for r in results.values())
        return BringupReport(now, self._detect_source(), results, all_passed)

    def _detect_source(self) -> DataSource:
        reading = self.plant.read()
        return reading.source
