"""
tests/test_phase4_tariff.py
---------------------------
Phase 4 gate tests — TariffConfig (aervyra/tariff.py).

Tests that must PASS for the Phase 4 gate (tariff half):
  1.  load_tariff() raises FileNotFoundError on missing file.
  2.  TariffConfig raises TariffNotReady when any field is TODO.
  3.  Flat-mode price_at() returns energy_charge for all hours.
  4.  ToD price_at() returns base_rate * (1 + fraction) in off_peak window.
  5.  ToD price_at() returns base_rate * (1 + fraction) in evening_peak window.
  6.  ToD price_at() returns base_rate in solar window (fraction=0.0).
  7.  price_at() handles midnight boundary (hour 0).
  8.  price_at() handles last valid hour (23).
  9.  price_at() with no matching window returns base_rate (fraction=0.0).
 10.  horizon_prices() returns list of length = steps.
 11.  horizon_prices() crosses a ToD boundary correctly.
 12.  horizon_prices() in flat_mode returns constant list.
 13.  price_at() on naive datetime logs warning but does not raise.
 14.  time_compression_factor is parsed correctly.
 15.  effective_date and version are parsed as strings.

Run with:   pytest tests/test_phase4_tariff.py -v
"""

from __future__ import annotations

import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aervyra.tariff import TariffConfig, TariffNotReady, load_tariff


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE_RATE = 8.50


def _tariff_text(
    flat_mode: bool = False,
    off_peak_frac: float = -0.20,
    solar_frac: float = 0.0,
    peak_frac: float = 0.25,
    tcf: float = 1.0,
) -> str:
    return textwrap.dedent(f"""\
        version: "2024-04-01"
        effective_date: "2024-04-01"
        source_url: "https://example.com/msedcl-tariff.pdf"
        licensee: "MSEDCL"
        energy_charge_rs_per_kwh: {_BASE_RATE}
        tod_windows:
          - name: "off_peak"
            start_h: 0
            end_h: 9
            tod_fraction: {off_peak_frac}
          - name: "solar"
            start_h: 9
            end_h: 17
            tod_fraction: {solar_frac}
          - name: "evening_peak"
            start_h: 17
            end_h: 24
            tod_fraction: {peak_frac}
        peak_demand_charge_rs_per_kva_month: 120.0
        flat_mode: {str(flat_mode).lower()}
        time_compression_factor: {tcf}
    """)


def _load_from_text(text: str, tmp_path: Path) -> TariffConfig:
    p = tmp_path / "tariff.yaml"
    p.write_text(text, encoding="utf-8")
    return load_tariff(p)


def _ts(hour: int, minute: int = 0) -> datetime:
    """UTC datetime at a given hour:minute today."""
    now = datetime.now(timezone.utc)
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)


# ---------------------------------------------------------------------------
# 1. FileNotFoundError on missing file
# ---------------------------------------------------------------------------


def test_load_tariff_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_tariff(tmp_path / "nonexistent.yaml")


# ---------------------------------------------------------------------------
# 2. TariffNotReady on TODO fields
# ---------------------------------------------------------------------------


def test_tariff_not_ready_on_todo_fields(tmp_path: Path) -> None:
    bad_yaml = textwrap.dedent("""\
        version: TODO
        effective_date: "2024-04-01"
        source_url: "http://example.com"
        licensee: "MSEDCL"
        energy_charge_rs_per_kwh: 8.50
        tod_windows: []
        peak_demand_charge_rs_per_kva_month: 120.0
        flat_mode: false
        time_compression_factor: 1.0
    """)
    p = tmp_path / "tariff_bad.yaml"
    p.write_text(bad_yaml, encoding="utf-8")
    with pytest.raises(TariffNotReady, match="TODO"):
        load_tariff(p)


# ---------------------------------------------------------------------------
# 3. Flat-mode returns same price for all hours
# ---------------------------------------------------------------------------


def test_flat_mode_constant_price(tmp_path: Path) -> None:
    tc = _load_from_text(_tariff_text(flat_mode=True), tmp_path)
    assert tc.flat_mode is True
    prices = [tc.price_at(_ts(h)) for h in range(24)]
    assert all(abs(p - _BASE_RATE) < 1e-9 for p in prices), (
        f"Flat mode must return {_BASE_RATE} for all hours; got {set(prices)}"
    )


# ---------------------------------------------------------------------------
# 4. ToD off-peak hour returns discounted rate
# ---------------------------------------------------------------------------


def test_tod_off_peak_rate(tmp_path: Path) -> None:
    frac = -0.20
    tc = _load_from_text(_tariff_text(off_peak_frac=frac), tmp_path)
    expected = _BASE_RATE * (1 + frac)
    for h in range(0, 9):  # 00:00–08:59 is off-peak
        actual = tc.price_at(_ts(h))
        assert abs(actual - expected) < 1e-9, (
            f"Hour {h}: expected {expected:.4f}, got {actual:.4f}"
        )


# ---------------------------------------------------------------------------
# 5. ToD evening-peak hour returns surcharged rate
# ---------------------------------------------------------------------------


def test_tod_evening_peak_rate(tmp_path: Path) -> None:
    frac = 0.25
    tc = _load_from_text(_tariff_text(peak_frac=frac), tmp_path)
    expected = _BASE_RATE * (1 + frac)
    for h in range(17, 24):  # 17:00–23:59 is evening peak
        actual = tc.price_at(_ts(h))
        assert abs(actual - expected) < 1e-9, (
            f"Hour {h}: expected {expected:.4f}, got {actual:.4f}"
        )


# ---------------------------------------------------------------------------
# 6. Solar window returns base rate (fraction=0.0)
# ---------------------------------------------------------------------------


def test_tod_solar_rate_is_base_rate(tmp_path: Path) -> None:
    tc = _load_from_text(_tariff_text(solar_frac=0.0), tmp_path)
    for h in range(9, 17):
        actual = tc.price_at(_ts(h))
        assert abs(actual - _BASE_RATE) < 1e-9, (
            f"Solar hour {h}: expected base_rate={_BASE_RATE}, got {actual}"
        )


# ---------------------------------------------------------------------------
# 7 & 8. Boundary hours: midnight (0) and 23
# ---------------------------------------------------------------------------


def test_price_at_midnight(tmp_path: Path) -> None:
    frac = -0.20
    tc = _load_from_text(_tariff_text(off_peak_frac=frac), tmp_path)
    expected = _BASE_RATE * (1 + frac)
    assert abs(tc.price_at(_ts(0)) - expected) < 1e-9


def test_price_at_hour_23(tmp_path: Path) -> None:
    frac = 0.25
    tc = _load_from_text(_tariff_text(peak_frac=frac), tmp_path)
    expected = _BASE_RATE * (1 + frac)
    assert abs(tc.price_at(_ts(23)) - expected) < 1e-9


# ---------------------------------------------------------------------------
# 9. No matching window → base rate (fraction=0.0)
# ---------------------------------------------------------------------------


def test_no_matching_window_returns_base_rate(tmp_path: Path) -> None:
    # Config with a single window covering only hours 10-12
    yaml_text = textwrap.dedent(f"""\
        version: "2024-04-01"
        effective_date: "2024-04-01"
        source_url: "http://example.com"
        licensee: "MSEDCL"
        energy_charge_rs_per_kwh: {_BASE_RATE}
        tod_windows:
          - name: "midday"
            start_h: 10
            end_h: 12
            tod_fraction: 0.10
        peak_demand_charge_rs_per_kva_month: 120.0
        flat_mode: false
        time_compression_factor: 1.0
    """)
    tc = _load_from_text(yaml_text, tmp_path)
    # Hours outside 10–12 should return base_rate
    assert abs(tc.price_at(_ts(8)) - _BASE_RATE) < 1e-9
    assert abs(tc.price_at(_ts(15)) - _BASE_RATE) < 1e-9


# ---------------------------------------------------------------------------
# 10. horizon_prices() length == steps
# ---------------------------------------------------------------------------


def test_horizon_prices_length(tmp_path: Path) -> None:
    tc = _load_from_text(_tariff_text(), tmp_path)
    for steps in [1, 10, 48, 96]:
        prices = tc.horizon_prices(start=_ts(6), steps=steps, dt_s=60.0)
        assert len(prices) == steps, (
            f"horizon_prices() returned {len(prices)} values, expected {steps}"
        )


# ---------------------------------------------------------------------------
# 11. horizon_prices() crosses ToD boundary
# ---------------------------------------------------------------------------


def test_horizon_prices_crosses_boundary(tmp_path: Path) -> None:
    """
    Start at 08:50 UTC, step 60s, 20 steps → crosses from off-peak (h<9) to solar (h>=9).
    First 10 steps (08:50–08:59) → off-peak rate.
    Steps 11+ (09:00+) → solar rate.
    """
    tc = _load_from_text(_tariff_text(off_peak_frac=-0.20, solar_frac=0.0), tmp_path)
    start = datetime.now(timezone.utc).replace(hour=8, minute=50, second=0, microsecond=0)
    prices = tc.horizon_prices(start=start, steps=20, dt_s=60.0)

    off_peak_expected = _BASE_RATE * (1 - 0.20)
    solar_expected = _BASE_RATE

    # Steps 0–9 are at 08:50..08:59 → off-peak
    for i in range(10):
        assert abs(prices[i] - off_peak_expected) < 1e-9, (
            f"Step {i} (h=8): expected off_peak={off_peak_expected:.4f}, got {prices[i]:.4f}"
        )
    # Steps 10–19 are at 09:00..09:09 → solar
    for i in range(10, 20):
        assert abs(prices[i] - solar_expected) < 1e-9, (
            f"Step {i} (h=9): expected solar={solar_expected:.4f}, got {prices[i]:.4f}"
        )


# ---------------------------------------------------------------------------
# 12. horizon_prices() flat_mode → constant list
# ---------------------------------------------------------------------------


def test_horizon_prices_flat_mode_constant(tmp_path: Path) -> None:
    tc = _load_from_text(_tariff_text(flat_mode=True), tmp_path)
    prices = tc.horizon_prices(start=_ts(0), steps=48, dt_s=60.0)
    assert all(abs(p - _BASE_RATE) < 1e-9 for p in prices)


# ---------------------------------------------------------------------------
# 13. price_at() on naive datetime logs warning but does not raise
# ---------------------------------------------------------------------------


def test_price_at_naive_datetime_no_raise(tmp_path: Path) -> None:
    import logging
    tc = _load_from_text(_tariff_text(), tmp_path)
    naive_ts = datetime(2024, 6, 1, 8, 0, 0)  # no tzinfo
    # Must not raise; result is a float
    price = tc.price_at(naive_ts)
    assert isinstance(price, float)
    assert price > 0.0


# ---------------------------------------------------------------------------
# 14. time_compression_factor parsed correctly
# ---------------------------------------------------------------------------


def test_time_compression_factor_parsed(tmp_path: Path) -> None:
    tc = _load_from_text(_tariff_text(tcf=60.0), tmp_path)
    assert abs(tc.time_compression_factor - 60.0) < 1e-9


# ---------------------------------------------------------------------------
# 15. effective_date and version are strings
# ---------------------------------------------------------------------------


def test_effective_date_and_version_strings(tmp_path: Path) -> None:
    tc = _load_from_text(_tariff_text(), tmp_path)
    assert isinstance(tc.version, str)
    assert isinstance(tc.effective_date, str)
    assert tc.version == "2024-04-01"
    assert tc.effective_date == "2024-04-01"
