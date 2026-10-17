"""
aervyra/tariff.py
-----------------
Tariff engine — Phase 4 full implementation.

Supports the MSEDCL time-of-day (ToD) tariff structure:

    effective_price(ts) = energy_charge_rs_per_kwh * (1 + tod_fraction(ts))

where tod_fraction is looked up from the matching tod_window.

If flat_mode=True, tod_fraction is always 0.0 (all hours same price).

Design rules (D16):
- EVERY number comes from tariff.yaml — no hardcoded rates.
- price_at() is time-zone-aware: ts must carry tzinfo (IST recommended).
  If tzinfo is absent, UTC is assumed and a warning is logged.
- Refuse to start if any YAML field is the literal string "TODO".
- horizon_prices() returns a list of per-step prices for the optimiser.
  This is the ONLY method the optimiser calls; it never calls price_at
  in a loop itself.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Exception (kept from Phase 1 for backward compatibility with tests)
# ---------------------------------------------------------------------------


class TariffNotReady(RuntimeError):
    """Raised when the tariff config has unfilled TODO fields."""


# ---------------------------------------------------------------------------
# TariffConfig — now a full implementation
# ---------------------------------------------------------------------------


class TariffConfig:
    """
    Parsed and validated tariff configuration.

    Instantiate via load_tariff(); do not construct directly.

    Key public API:
        price_at(ts)                  → float [₹/kWh]
        horizon_prices(start, n, dt)  → list[float]
        effective_date                → str
        version                       → str
        flat_mode                     → bool
    """

    def __init__(self, raw: dict[str, Any]) -> None:
        self._raw = raw
        self._check_todos()
        self._parse()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def version(self) -> str:
        return str(self._raw.get("version", "unknown"))

    @property
    def effective_date(self) -> str:
        return str(self._raw.get("effective_date", "unknown"))

    @property
    def flat_mode(self) -> bool:
        return bool(self._raw.get("flat_mode", False))

    @property
    def energy_charge_rs_per_kwh(self) -> float:
        return self._base_rate

    @property
    def tod_windows(self) -> list[dict[str, Any]]:
        return list(self._raw.get("tod_windows", []))

    @property
    def time_compression_factor(self) -> float:
        return float(self._raw.get("time_compression_factor", 1.0))

    # ------------------------------------------------------------------
    # Core API
    # ------------------------------------------------------------------

    def price_at(self, ts: datetime) -> float:
        """
        Return the effective tariff [₹/kWh] at timestamp ts.

        If flat_mode=True: returns energy_charge_rs_per_kwh for all hours.
        Otherwise: applies ToD fraction for the hour of ts.

        ts must be timezone-aware.  If naive, UTC is assumed.
        """
        if ts.tzinfo is None:
            _log.warning("price_at() received naive datetime; assuming UTC.")
            ts = ts.replace(tzinfo=timezone.utc)

        if self.flat_mode:
            return self._base_rate

        hour = ts.hour  # 0–23 in whatever timezone ts carries
        fraction = self._tod_fraction_at(hour)
        return self._base_rate * (1.0 + fraction)

    def horizon_prices(
        self, start: datetime, steps: int, dt_s: float
    ) -> list[float]:
        """
        Return a list of per-step effective prices [₹/kWh] for the optimiser.

        Parameters
        ----------
        start  : datetime of the CURRENT control step (timezone-aware recommended)
        steps  : number of horizon steps (= optimiser.horizon_steps)
        dt_s   : control period [s]

        Returns
        -------
        list of length `steps`, each element is ₹/kWh for that step
        """
        from datetime import timedelta
        factor = self.time_compression_factor
        return [
            self.price_at(start + timedelta(seconds=i * dt_s * factor))
            for i in range(steps)
        ]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _check_todos(self) -> None:
        from aervyra.config import _check_todos
        todos = _check_todos(self._raw)
        if todos:
            lines = "\n  ".join(todos)
            raise TariffNotReady(
                f"tariff.yaml has unfilled TODO fields — "
                f"fill from the MSEDCL licensee order before running:\n  {lines}"
            )

    def _parse(self) -> None:
        """Parse and cache frequently-accessed fields."""
        self._base_rate: float = float(self._raw["energy_charge_rs_per_kwh"])

        # Build sorted list of (start_h, end_h, fraction) from tod_windows
        self._tod_windows: list[tuple[int, int, float]] = []
        for w in self._raw.get("tod_windows", []):
            self._tod_windows.append(
                (int(w["start_h"]), int(w["end_h"]), float(w["tod_fraction"]))
            )

    def _tod_fraction_at(self, hour: int) -> float:
        """
        Return the ToD fraction (surcharge or rebate) for a given hour (0–23).

        Matching rule: first window where start_h <= hour < end_h.
        If no window matches, returns 0.0 (no adjustment).
        """
        for start_h, end_h, fraction in self._tod_windows:
            if start_h <= hour < end_h:
                return fraction
        return 0.0  # default: no ToD adjustment


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------


def load_tariff(path: str | Path) -> TariffConfig:
    """
    Load and validate tariff.yaml.

    Raises:
        FileNotFoundError  if the file does not exist.
        TariffNotReady     if any field is still TODO.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Tariff config not found: {p.resolve()}")
    raw: dict[str, Any] = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return TariffConfig(raw)
