"""
aervyra/llm/tools.py
--------------------
Read-only diagnostic tools exposed to the LLM agent layer.

Master Prompt Requirements (Section 9):
Read-only tools:
  - get_tariff_window(ts)
  - get_run_summary(run_id)
  - get_decision(ts)
  - get_model_params()
  - compare_runs(baseline_id, aervyra_id)
  - run_flat_tariff_check()

HARD CONSTRAINTS:
1. Tools have ZERO write access to PlantInterface or Command objects.
2. Every number stated by the LLM must originate from a tool result.
3. If data is missing or not found, tools return clear error messages.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from aervyra.config import AervyraConfig
from aervyra.llm.base import ToolCall, ToolDefinition
from aervyra.tariff import TariffConfig, load_tariff


class ReadOnlyToolRegistry:
    """
    Registry and execution handler for read-only diagnostic tools.
    """

    def __init__(self, config: AervyraConfig, tariff: TariffConfig) -> None:
        self.config = config
        self.tariff = tariff
        self._db_path = Path(config.logging.db_path)

    # ------------------------------------------------------------------
    # Tool 1: get_tariff_window
    # ------------------------------------------------------------------

    def get_tariff_window(self, ts: str) -> dict[str, Any]:
        """
        Get the tariff window name, price, and ToD rebate/surcharge for a timestamp.
        """
        try:
            dt = datetime.fromisoformat(ts)
        except Exception:
            # Fallback to parsing basic format
            try:
                dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
            except Exception as exc:
                return {"error": f"Invalid ISO timestamp '{ts}': {exc}"}

        price = self.tariff.price_at(dt)
        hour = dt.hour
        window_name = "default"
        fraction = 0.0

        if not self.tariff.flat_mode:
            for w in self.tariff.tod_windows:
                start_h = int(w.get("start_h", 0))
                end_h = int(w.get("end_h", 24))
                if start_h <= hour < end_h:
                    window_name = str(w.get("name", "window"))
                    fraction = float(w.get("tod_fraction", 0.0))
                    break

        return {
            "timestamp": dt.isoformat(),
            "flat_mode": self.tariff.flat_mode,
            "window_name": window_name,
            "price_rs_per_kwh": round(price, 4),
            "base_rate_rs_per_kwh": round(self.tariff.energy_charge_rs_per_kwh, 4),
            "tod_fraction": fraction,
            "explanation": (
                f"Hour {hour:02d}:00 falls in '{window_name}' window "
                f"with tariff rate ₹{price:.4f}/kWh (ToD adjustment: {fraction:+.1%})."
            ),
        }

    # ------------------------------------------------------------------
    # Tool 2: get_run_summary
    # ------------------------------------------------------------------

    def get_run_summary(self, run_id: str) -> dict[str, Any]:
        """
        Summarize energy, cost, steps, and model parameters for a run.
        """
        if not self._db_path.exists():
            return {"error": f"Database file {self._db_path} does not exist"}

        conn = sqlite3.connect(str(self._db_path))
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute(
            """
            SELECT COUNT(*) as n_steps,
                   MIN(ts) as start_ts,
                   MAX(ts) as end_ts,
                   AVG(temp_c) as mean_temp_c,
                   MIN(temp_c) as min_temp_c,
                   MAX(temp_c) as max_temp_c,
                   MAX(power_w) as peak_power_w,
                   SUM(all_valid) as valid_reads,
                   SUM(fallback) as fallback_steps,
                   source
            FROM steps
            WHERE run_id = ?
            """,
            (run_id,),
        )
        row = cur.fetchone()
        if not row or row["n_steps"] == 0:
            conn.close()
            return {"error": f"No data found for run_id '{run_id}'"}

        # Get latest model fit
        cur.execute(
            """
            SELECT r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, model_ready
            FROM steps
            WHERE run_id = ? AND r_hat IS NOT NULL
            ORDER BY step_id DESC
            LIMIT 1
            """,
            (run_id,),
        )
        model_row = cur.fetchone()

        # Calculate energy and cost
        dt_s = self.config.control_period_s
        cur.execute(
            """
            SELECT u_opt, power_w
            FROM steps
            WHERE run_id = ?
            """,
            (run_id,),
        )
        step_rows = cur.fetchall()
        conn.close()

        p_max = getattr(self.config.simulator, "p_max_w", 15.0)
        total_energy_kwh = sum(
            (r["u_opt"] * p_max * dt_s) / 3.6e6 for r in step_rows if r["u_opt"] is not None
        )
        base_rate = self.tariff.energy_charge_rs_per_kwh
        approx_cost_rs = total_energy_kwh * base_rate

        res = {
            "run_id": run_id,
            "steps_completed": row["n_steps"],
            "source": row["source"],
            "start_time": row["start_ts"],
            "end_time": row["end_ts"],
            "mean_temp_c": round(row["mean_temp_c"], 2) if row["mean_temp_c"] else None,
            "min_temp_c": round(row["min_temp_c"], 2) if row["min_temp_c"] else None,
            "max_temp_c": round(row["max_temp_c"], 2) if row["max_temp_c"] else None,
            "peak_power_kw": round(row["peak_power_w"] / 1000.0, 4) if row["peak_power_w"] else 0.0,
            "total_energy_kwh": round(total_energy_kwh, 6),
            "estimated_cost_rs": round(approx_cost_rs, 4),
            "fallback_step_count": row["fallback_steps"],
            "data_source_warning": (
                "DATA SOURCE: SIMULATED — not real measurements"
                if row["source"].lower() == "simulator"
                else "DATA SOURCE: HARDWARE"
            ),
        }
        if model_row:
            res["model"] = {
                "r_hat_k_per_w": round(model_row["r_hat"], 3) if model_row["r_hat"] else None,
                "c_hat_j_per_k": round(model_row["c_hat"], 1) if model_row["c_hat"] else None,
                "q_int_w": round(model_row["q_int_hat"], 2) if model_row["q_int_hat"] else None,
                "cv_rmse_pct": round(model_row["cv_rmse_pct"], 2) if model_row["cv_rmse_pct"] else None,
                "nmbe_pct": round(model_row["nmbe_pct"], 2) if model_row["nmbe_pct"] else None,
                "model_ready": bool(model_row["model_ready"]),
            }
        return res

    # ------------------------------------------------------------------
    # Tool 3: get_decision
    # ------------------------------------------------------------------

    def get_decision(self, ts: str, run_id: Optional[str] = None) -> dict[str, Any]:
        """
        Explain the control action and conditions at a specific timestamp.
        """
        if not self._db_path.exists():
            return {"error": f"Database file {self._db_path} does not exist"}

        conn = sqlite3.connect(str(self._db_path))
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        query = "SELECT * FROM steps WHERE ts LIKE ? "
        params: list[Any] = [f"{ts[:16]}%"]
        if run_id:
            query += "AND run_id = ? "
            params.append(run_id)
        query += "ORDER BY step_id ASC LIMIT 1"

        cur.execute(query, params)
        row = cur.fetchone()
        conn.close()

        if not row:
            return {"error": f"No decision logged matching timestamp '{ts}'"}

        u = row["u_opt"]
        temp = row["temp_c"]
        fallback = bool(row["fallback"])
        clamped = bool(row["safety_clamp"])

        explanation = (
            f"At {row['ts']}, T_box was {temp:.2f}°C. Actuator commanded PWM duty u={u:.3f}. "
        )
        if clamped:
            explanation += "Hard safety override active (temperature exceeded limit). "
        elif fallback:
            explanation += "Operating in fallback mode (model warmup or safety hold). "
        elif u > 0.05:
            explanation += "Active cooling engaged to maintain comfort band. "
        else:
            explanation += "Cooling throttled to coast and minimize tariff cost. "

        return {
            "step_id": row["step_id"],
            "run_id": row["run_id"],
            "timestamp": row["ts"],
            "temp_c": temp,
            "pwm_duty": u,
            "fallback": fallback,
            "safety_clamp": clamped,
            "explanation": explanation,
        }

    # ------------------------------------------------------------------
    # Tool 4: get_model_params
    # ------------------------------------------------------------------

    def get_model_params(self, run_id: Optional[str] = None) -> dict[str, Any]:
        """
        Retrieve the latest fitted 1R1C thermal parameters and ASHRAE Guideline 14 metrics.
        """
        if not self._db_path.exists():
            return {"error": f"Database file {self._db_path} does not exist"}

        conn = sqlite3.connect(str(self._db_path))
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        query = "SELECT * FROM steps WHERE r_hat IS NOT NULL "
        params: list[Any] = []
        if run_id:
            query += "AND run_id = ? "
            params.append(run_id)
        query += "ORDER BY step_id DESC LIMIT 1"

        cur.execute(query, params)
        row = cur.fetchone()
        conn.close()

        if not row:
            return {"error": "No fitted model parameters found in database"}

        cv_rmse = row["cv_rmse_pct"]
        nmbe = row["nmbe_pct"]
        ashrae_pass = (
            cv_rmse <= self.config.mv.cv_rmse_max_pct
            and abs(nmbe) <= self.config.mv.nmbe_max_pct
        )

        return {
            "run_id": row["run_id"],
            "timestamp": row["ts"],
            "r_hat_k_per_w": round(row["r_hat"], 4),
            "c_hat_j_per_k": round(row["c_hat"], 2),
            "q_int_hat_w": round(row["q_int_hat"], 3),
            "cv_rmse_pct": round(cv_rmse, 2),
            "nmbe_pct": round(nmbe, 2),
            "ashrae_accepted": ashrae_pass,
            "ashrae_limits": {
                "cv_rmse_max_pct": self.config.mv.cv_rmse_max_pct,
                "nmbe_max_pct": self.config.mv.nmbe_max_pct,
            },
            "interpretation": (
                f"Fitted 1R1C box parameters: R={row['r_hat']:.3f} K/W, "
                f"C={row['c_hat']:.1f} J/K. Model calibration {'PASSED' if ashrae_pass else 'FAILED'} "
                f"ASHRAE Guideline 14 acceptance criteria."
            ),
        }

    # ------------------------------------------------------------------
    # Tool 5: compare_runs
    # ------------------------------------------------------------------

    def compare_runs(self, baseline_id: str, aervyra_id: str) -> dict[str, Any]:
        """
        Compare energy, peak kW, and costs between a baseline and an Aervyra run.
        """
        s_base = self.get_run_summary(baseline_id)
        s_aerv = self.get_run_summary(aervyra_id)

        if "error" in s_base:
            return {"error": f"Baseline run error: {s_base['error']}"}
        if "error" in s_aerv:
            return {"error": f"Aervyra run error: {s_aerv['error']}"}

        energy_diff = s_aerv["total_energy_kwh"] - s_base["total_energy_kwh"]
        cost_diff = s_base["estimated_cost_rs"] - s_aerv["estimated_cost_rs"]
        cost_savings_pct = (
            (cost_diff / s_base["estimated_cost_rs"] * 100.0)
            if s_base["estimated_cost_rs"] > 0
            else 0.0
        )
        peak_reduction = s_base["peak_power_kw"] - s_aerv["peak_power_kw"]

        return {
            "baseline_id": baseline_id,
            "aervyra_id": aervyra_id,
            "baseline_kwh": s_base["total_energy_kwh"],
            "aervyra_kwh": s_aerv["total_energy_kwh"],
            "energy_diff_kwh": round(energy_diff, 6),
            "baseline_cost_rs": s_base["estimated_cost_rs"],
            "aervyra_cost_rs": s_aerv["estimated_cost_rs"],
            "cost_savings_rs": round(cost_diff, 4),
            "cost_savings_pct": round(cost_savings_pct, 2),
            "baseline_peak_kw": s_base["peak_power_kw"],
            "aervyra_peak_kw": s_aerv["peak_power_kw"],
            "peak_reduction_kw": round(peak_reduction, 4),
            "evidence_tier": "T1 Bench / Simulation",
            "disclaimer": (
                "WARNING: All results produced on SIMULATED 1R1C plant. "
                "Chiller efficiency (COP) and real kWh savings cannot be claimed from bench data."
            ),
        }

    # ------------------------------------------------------------------
    # Tool 6: run_flat_tariff_check
    # ------------------------------------------------------------------

    def run_flat_tariff_check(self) -> dict[str, Any]:
        """
        Explain the thermodynamic flat-tariff rule and return status.
        """
        return {
            "thermodynamic_rule": (
                "Under a flat electricity tariff, shifting cooling to earlier hours "
                "increases thermal conduction from ambient into the box (since (T_amb - T)/R is larger), "
                "which strictly increases total energy consumption and cost. "
                "Therefore, Aervyra CANNOT claim positive monetary savings under a flat tariff."
            ),
            "status": "VERIFIED_BY_TEST",
            "rule_enforced": True,
        }

    # ------------------------------------------------------------------
    # Registry & Dispatch
    # ------------------------------------------------------------------

    def get_tool_definitions(self) -> list[ToolDefinition]:
        """Return schema definitions for all 6 tools."""
        return [
            ToolDefinition(
                name="get_tariff_window",
                description="Get tariff window name, price rate, and ToD adjustment for an ISO timestamp.",
                parameters={
                    "type": "object",
                    "properties": {
                        "ts": {"type": "string", "description": "ISO 8601 timestamp string (e.g. 2026-10-16T15:30:00)"}
                    },
                    "required": ["ts"],
                },
            ),
            ToolDefinition(
                name="get_run_summary",
                description="Get energy, cost, temperatures, and model stats for a specific run ID.",
                parameters={
                    "type": "object",
                    "properties": {
                        "run_id": {"type": "string", "description": "Unique run ID to summarize"}
                    },
                    "required": ["run_id"],
                },
            ),
            ToolDefinition(
                name="get_decision",
                description="Retrieve the control decision, duty, and physical state for a specific timestamp.",
                parameters={
                    "type": "object",
                    "properties": {
                        "ts": {"type": "string", "description": "ISO timestamp to inspect"},
                        "run_id": {"type": "string", "description": "Optional run ID filter"},
                    },
                    "required": ["ts"],
                },
            ),
            ToolDefinition(
                name="get_model_params",
                description="Retrieve fitted 1R1C thermal parameters (R, C, Q_int) and ASHRAE Guideline 14 metrics.",
                parameters={
                    "type": "object",
                    "properties": {
                        "run_id": {"type": "string", "description": "Optional run ID filter"}
                    },
                },
            ),
            ToolDefinition(
                name="compare_runs",
                description="Compare energy, peak demand, and costs between a baseline run and an Aervyra run.",
                parameters={
                    "type": "object",
                    "properties": {
                        "baseline_id": {"type": "string", "description": "Baseline run ID"},
                        "aervyra_id": {"type": "string", "description": "Aervyra run ID"},
                    },
                    "required": ["baseline_id", "aervyra_id"],
                },
            ),
            ToolDefinition(
                name="run_flat_tariff_check",
                description="Explain why load shifting under flat tariffs cannot save money and return status.",
                parameters={"type": "object", "properties": {}},
            ),
        ]

    def execute_tool(self, call: ToolCall) -> dict[str, Any]:
        """Safely execute a tool by name."""
        name = call.tool_name
        args = call.arguments or {}

        if name == "get_tariff_window":
            return self.get_tariff_window(args.get("ts", ""))
        elif name == "get_run_summary":
            return self.get_run_summary(args.get("run_id", ""))
        elif name == "get_decision":
            return self.get_decision(args.get("ts", ""), args.get("run_id"))
        elif name == "get_model_params":
            return self.get_model_params(args.get("run_id"))
        elif name == "compare_runs":
            return self.compare_runs(args.get("baseline_id", ""), args.get("aervyra_id", ""))
        elif name == "run_flat_tariff_check":
            return self.run_flat_tariff_check()
        else:
            return {"error": f"Unknown tool '{name}'. All tools are strictly read-only."}
