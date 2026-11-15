"""
aervyra/logger.py
-----------------
Persistent data logger.

Writes every agent step to:
  1. SQLite database  (cfg.logging.db_path)
  2. CSV flat file    (cfg.logging.csv_dir / run_id.csv)

Both outputs carry:
  - source column: "SIMULATOR" or "REAL" (from Reading.source)
  - run_id: unique per agent run (set at construction)

Design rules (D20):
  - NEVER overwrite existing rows — each step gets a unique (run_id, step_id).
  - CSV is append-only within one run (header written once).
  - If the DB directory does not exist, create it automatically.
  - Writes are synchronous (no background threads) so the test suite
    can read data immediately after a step.
  - All timestamps stored as ISO-8601 UTC strings.
"""

from __future__ import annotations

import csv
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from aervyra.config import AervyraConfig
from aervyra.interfaces import Ack, Command, DataSource, Reading
from aervyra.model import ModelState
from aervyra.optimiser import OptimiserResult
from aervyra.validation import ValidationResult

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS steps (
    step_id          INTEGER,
    run_id           TEXT    NOT NULL,
    ts               TEXT    NOT NULL,
    source           TEXT    NOT NULL,
    temp_c           REAL,
    humidity_pct     REAL,
    bus_v            REAL,
    current_a        REAL,
    power_w          REAL,
    all_valid        INTEGER NOT NULL,
    sensor_fault     INTEGER NOT NULL,
    r_hat            REAL,
    c_hat            REAL,
    q_int_hat        REAL,
    cv_rmse_pct      REAL,
    nmbe_pct         REAL,
    rmse_c           REAL,
    model_ready      INTEGER NOT NULL,
    model_untrusted  INTEGER NOT NULL,
    low_excitation   INTEGER NOT NULL,
    u_opt            REAL    NOT NULL,
    cost_rs          REAL,
    fallback         INTEGER NOT NULL,
    safety_clamp     INTEGER NOT NULL,
    ack_accepted     INTEGER NOT NULL,
    PRIMARY KEY (run_id, step_id)
);
"""

_CSV_FIELDS = [
    "step_id", "run_id", "ts", "source",
    "temp_c", "humidity_pct", "bus_v", "current_a", "power_w",
    "all_valid", "sensor_fault",
    "r_hat", "c_hat", "q_int_hat", "cv_rmse_pct", "nmbe_pct", "rmse_c",
    "model_ready", "model_untrusted", "low_excitation",
    "u_opt", "cost_rs", "fallback", "safety_clamp", "ack_accepted",
]


# ---------------------------------------------------------------------------
# Logger
# ---------------------------------------------------------------------------


class Logger:
    """
    Writes one row per agent step to SQLite and CSV.

    Parameters
    ----------
    cfg    : validated AervyraConfig
    run_id : unique run identifier (agent sets this at startup)
    """

    def __init__(self, cfg: AervyraConfig, run_id: str) -> None:
        self._run_id = run_id
        self._cfg = cfg

        # -- SQLite setup -------------------------------------------------
        db_path = Path(cfg.logging.db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path))
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute(_CREATE_TABLE_SQL)
        self._conn.commit()

        # -- CSV setup ----------------------------------------------------
        csv_dir = Path(cfg.logging.csv_dir)
        csv_dir.mkdir(parents=True, exist_ok=True)
        self._csv_path = csv_dir / f"{run_id}.csv"
        self._csv_file = self._csv_path.open("w", newline="", encoding="utf-8")
        self._csv_writer = csv.DictWriter(self._csv_file, fieldnames=_CSV_FIELDS)
        self._csv_writer.writeheader()

        self._closed = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def log_step(
        self,
        step_id: int,
        reading: Reading,
        validation: ValidationResult,
        model_state: ModelState,
        opt_result: OptimiserResult,
        command: Command,
        ack: Ack,
    ) -> None:
        """Write one row to both SQLite and CSV."""
        if self._closed:
            raise RuntimeError("Logger is closed")

        row = {
            "step_id":         step_id,
            "run_id":          self._run_id,
            "ts":              reading.ts.isoformat(),
            "source":          reading.source.value if hasattr(reading.source, "value") else str(reading.source),
            "temp_c":          _nan_to_none(reading.temp_c),
            "humidity_pct":    _nan_to_none(reading.humidity_pct),
            "bus_v":           _nan_to_none(reading.bus_v),
            "current_a":       _nan_to_none(reading.current_a),
            "power_w":         _nan_to_none(reading.power_w),
            "all_valid":       int(validation.is_valid),
            "sensor_fault":    int(validation.sensor_fault),
            "r_hat":           _nan_to_none(model_state.r_hat),
            "c_hat":           _nan_to_none(model_state.c_hat),
            "q_int_hat":       _nan_to_none(model_state.q_int_hat),
            "cv_rmse_pct":     _nan_to_none(model_state.cv_rmse_pct),
            "nmbe_pct":        _nan_to_none(model_state.nmbe_pct),
            "rmse_c":          _nan_to_none(model_state.rmse_c),
            "model_ready":     int(model_state.model_ready),
            "model_untrusted": int(model_state.model_untrusted),
            "low_excitation":  int(model_state.low_excitation),
            "u_opt":           opt_result.u_opt,
            "cost_rs":         _nan_to_none(opt_result.cost_rs),
            "fallback":        int(opt_result.fallback),
            "safety_clamp":    int(opt_result.safety_clamp),
            "ack_accepted":    int(ack.accepted),
        }

        # SQLite
        placeholders = ", ".join("?" * len(_CSV_FIELDS))
        values = [row[f] for f in _CSV_FIELDS]
        self._conn.execute(
            f"INSERT INTO steps ({', '.join(_CSV_FIELDS)}) VALUES ({placeholders})",
            values,
        )
        self._conn.commit()

        # CSV
        self._csv_writer.writerow(row)
        self._csv_file.flush()

    @property
    def db_path(self) -> Path:
        return Path(self._cfg.logging.db_path)

    @property
    def csv_path(self) -> Path:
        return self._csv_path

    def close(self) -> None:
        """Flush and close all file handles. Idempotent."""
        if not self._closed:
            self._conn.close()
            self._csv_file.close()
            self._closed = True

    def __enter__(self) -> "Logger":
        return self

    def __exit__(self, *_) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Sanity report
# ---------------------------------------------------------------------------


def write_sanity_report(
    path: Path,
    run_id: str,
    n_steps: int,
    dt_s: float,
    source: DataSource,
    model_state: ModelState,
    energy_kwh: float,
    cost_flat_rs: float,
    cost_tod_rs: float,
    *,
    extra_lines: Optional[list[str]] = None,
) -> None:
    """
    Write a human-readable sanity report to `path`.

    Contains a prominent SIMULATED DATA warning when source != REAL.
    This is mandatory (master prompt rule: SIMULATED in every report).
    """
    source_label = source.value.upper()
    simulated_banner = (
        "\n" + "=" * 60 + "\n"
        + "  *** DATA SOURCE: SIMULATED — NOT REAL MEASUREMENTS ***\n"
        + "  Results do not represent real chiller performance.\n"
        + "=" * 60 + "\n"
        if source != DataSource.HARDWARE
        else ""
    )

    savings_rs = cost_flat_rs - cost_tod_rs
    savings_pct = 100.0 * savings_rs / cost_flat_rs if cost_flat_rs > 0 else float("nan")

    lines = [
        "AERVYRA SANITY REPORT",
        "=" * 60,
        f"Run ID          : {run_id}",
        f"Generated (UTC) : {datetime.now(timezone.utc).isoformat()}",
        f"Data source     : {source_label}",
        simulated_banner,
        f"Steps completed : {n_steps}",
        f"Control period  : {dt_s:.0f} s",
        f"Simulation time : {n_steps * dt_s / 3600:.2f} h",
        "",
        "--- Model (at end of run) ---",
        f"  model_ready      : {model_state.model_ready}",
        f"  model_untrusted  : {model_state.model_untrusted}",
        f"  R_hat            : {model_state.r_hat:.4f} K/W"
        if math.isfinite(model_state.r_hat) else "  R_hat            : not yet fitted",
        f"  C_hat            : {model_state.c_hat:.2f} J/K"
        if math.isfinite(model_state.c_hat) else "  C_hat            : not yet fitted",
        f"  CV(RMSE)         : {model_state.cv_rmse_pct:.2f} %"
        if math.isfinite(model_state.cv_rmse_pct) else "  CV(RMSE)         : N/A",
        f"  NMBE             : {model_state.nmbe_pct:.2f} %"
        if math.isfinite(model_state.nmbe_pct) else "  NMBE             : N/A",
        "",
        "--- Energy & Cost ---",
        f"  Energy consumed  : {energy_kwh:.4f} kWh",
        f"  Cost (flat)      : ₹ {cost_flat_rs:.4f}",
        f"  Cost (ToD)       : ₹ {cost_tod_rs:.4f}",
        f"  Savings (ToD)    : ₹ {savings_rs:.4f}  ({savings_pct:.1f} %)"
        if math.isfinite(savings_pct) else "  Savings (ToD)    : N/A",
        "",
    ]

    if extra_lines:
        lines.extend(extra_lines)

    if source != DataSource.HARDWARE:
        lines.append(
            "WARNING: All results above are from a 1R1C SIMULATED plant.\n"
            "         SIMULATED data must not be presented as real measurements."
        )

    report_text = "\n".join(str(l) for l in lines) + "\n"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(report_text, encoding="utf-8")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _nan_to_none(v: float) -> Optional[float]:
    """Convert NaN/Inf to None for clean SQLite/CSV storage."""
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v
