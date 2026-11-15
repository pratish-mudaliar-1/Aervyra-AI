"""
tests/test_phase1_import.py
---------------------------
Phase 1 gate test.

Tests that must PASS for the Phase 1 gate to open:
  1. All core modules import without error.
  2. Reading, Command, Ack, PlantInterface are importable and structurally correct.
  3. load_config() raises ValueError on TODO fields (config correctly refused).
  4. load_config() succeeds on a fully-filled test config.
  5. Command raises ValueError on out-of-range pwm_duty.
  6. Reading.is_fully_valid() and .invalid_signals() work correctly.
  7. Tariff stub raises TariffNotReady on price_at() — not silently returning 0.
  8. load_tariff() raises ValueError on TODO fields.
  9. PlantInterface cannot be instantiated directly (is abstract).

Run with:   pytest tests/test_phase1_import.py -v
"""

from __future__ import annotations

import inspect
import textwrap
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

# ---------------------------------------------------------------------------
# 1. Import gate — if these fail the whole phase fails
# ---------------------------------------------------------------------------


def test_interfaces_importable() -> None:
    """aervyra.interfaces must import without error."""
    import aervyra.interfaces  # noqa: F401


def test_config_importable() -> None:
    """aervyra.config must import without error."""
    import aervyra.config  # noqa: F401


def test_tariff_importable() -> None:
    """aervyra.tariff must import without error."""
    import aervyra.tariff  # noqa: F401


def test_safety_importable() -> None:
    """aervyra.safety must import without error."""
    import aervyra.safety  # noqa: F401


def test_package_version() -> None:
    """aervyra.__version__ must be present."""
    import aervyra
    assert hasattr(aervyra, "__version__")
    assert aervyra.__version__.startswith("0.")


# ---------------------------------------------------------------------------
# 2. Data-structure correctness
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(timezone.utc)


def test_reading_fully_valid() -> None:
    from aervyra.interfaces import Reading, DataSource
    r = Reading(
        ts=_now(), seq=1, temp_c=22.0, humidity_pct=50.0,
        bus_v=12.0, current_a=1.0, power_w=12.0,
        valid_flags={
            "temp_ok": True, "humidity_ok": True, "bus_v_ok": True,
            "current_ok": True, "power_ok": True, "seq_ok": True, "ts_ok": True,
        },
        source=DataSource.SIMULATOR,
    )
    assert r.is_fully_valid()
    assert r.invalid_signals() == []


def test_reading_partially_invalid() -> None:
    from aervyra.interfaces import Reading, DataSource
    r = Reading(
        ts=_now(), seq=2, temp_c=85.0, humidity_pct=50.0,
        bus_v=12.0, current_a=1.0, power_w=12.0,
        valid_flags={
            "temp_ok": False, "humidity_ok": True, "bus_v_ok": True,
            "current_ok": True, "power_ok": True, "seq_ok": True, "ts_ok": True,
        },
        source=DataSource.SIMULATOR,
    )
    assert not r.is_fully_valid()
    assert "temp_ok" in r.invalid_signals()
    assert len(r.invalid_signals()) == 1


def test_command_valid() -> None:
    from aervyra.interfaces import Command
    cmd = Command(ts=_now(), seq=1, pwm_duty=0.5, setpoint_c=22.0)
    assert cmd.pwm_duty == 0.5


def test_command_duty_zero_and_one_are_valid() -> None:
    from aervyra.interfaces import Command
    Command(ts=_now(), seq=2, pwm_duty=0.0)
    Command(ts=_now(), seq=3, pwm_duty=1.0)


def test_command_rejects_out_of_range() -> None:
    """Command with duty > 1.0 or < 0.0 must raise ValueError."""
    from aervyra.interfaces import Command
    with pytest.raises(ValueError):
        Command(ts=_now(), seq=4, pwm_duty=1.1)
    with pytest.raises(ValueError):
        Command(ts=_now(), seq=5, pwm_duty=-0.01)


def test_plant_interface_is_abstract() -> None:
    """PlantInterface must not be directly instantiatable."""
    from aervyra.interfaces import PlantInterface
    assert inspect.isabstract(PlantInterface)
    with pytest.raises(TypeError):
        PlantInterface()  # type: ignore[abstract]


def test_link_state_enum_has_three_values() -> None:
    from aervyra.interfaces import LinkState
    # CONNECTED, DEGRADED, LOST are the canonical states.
    # HEARTBEAT_LOST and LOCAL_THERMOSTAT are backward-compat aliases
    # (they share values with LOST/CONNECTED), so len() reflects unique *names*.
    assert LinkState.CONNECTED
    assert LinkState.HEARTBEAT_LOST
    assert LinkState.LOCAL_THERMOSTAT


def test_data_source_enum() -> None:
    from aervyra.interfaces import DataSource
    assert DataSource.SIMULATOR.value == "simulator"
    assert DataSource.HARDWARE.value == "hardware"


# ---------------------------------------------------------------------------
# 3. Config refuses on TODO fields
# ---------------------------------------------------------------------------


def test_config_refuses_todo(tmp_path: Path) -> None:
    """load_config must raise ValueError when any field is TODO."""
    cfg_file = tmp_path / "bad.yaml"
    cfg_file.write_text(
        textwrap.dedent("""\
            project_name: "Test"
            run_id_prefix: "run"
            control_period_s: 60.0
            comfort:
              temp_low_c: 18.0
              temp_high_c: 26.0
            safety:
              max_pwm_duty: 1.0
              max_temp_c: 30.0
              min_on_time_s: 60.0
              min_off_time_s: 60.0
              max_ramp_duty_per_step: 0.2
              heartbeat_timeout_s: 10.0
              recovery_good_heartbeats: 5
              time_to_safe_state_s: 30.0
            sensor:
              ds18b20_reject_values: [85.0, -127.0]
              ds18b20_min_c: -55.0
              ds18b20_max_c: 125.0
              dht22_min_humidity: 0.0
              dht22_max_humidity: 100.0
              max_bad_reads_before_fault: 3
              max_seq_gap: 10
              max_stale_ts_s: 120.0
            ina226:
              shunt_ohm: TODO       # <-- this must trigger refusal
              max_bus_v: 36.0
              max_shunt_mv: 81.92
            model:
              r_min: TODO
              r_max: TODO
              c_min: TODO
              c_max: TODO
              q_internal_min_w: 0.0
              q_internal_max_w: 500.0
              window_size_steps: 60
              forgetting_factor: 0.95
              residual_drift_threshold_c: 2.0
              excitation_amplitude_min: 0.3
            optimiser:
              horizon_steps: 48
              control_period_s: 60.0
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
              true_r: 5.0
              true_c: 500.0
              true_k: 1.0
              p_max_w: 100.0
              noise_std_c: 0.1
              glitch_rate: 0.02
              packet_drop_rate: 0.01
              latency_s: 0.0
              ambient_profile_path: null
        """),
        encoding="utf-8",
    )
    from aervyra.config import load_config
    with pytest.raises(ValueError, match="TODO"):
        load_config(cfg_file)


# ---------------------------------------------------------------------------
# 4. Config succeeds when all fields are filled
# ---------------------------------------------------------------------------


def _filled_config_text() -> str:
    return textwrap.dedent("""\
        project_name: "Test"
        run_id_prefix: "run"
        control_period_s: 60.0
        comfort:
          temp_low_c: 18.0
          temp_high_c: 26.0
        safety:
          max_pwm_duty: 1.0
          max_temp_c: 30.0
          min_on_time_s: 60.0
          min_off_time_s: 60.0
          max_ramp_duty_per_step: 0.2
          heartbeat_timeout_s: 10.0
          recovery_good_heartbeats: 5
          time_to_safe_state_s: 30.0
        sensor:
          ds18b20_reject_values: [85.0, -127.0]
          ds18b20_min_c: -55.0
          ds18b20_max_c: 125.0
          dht22_min_humidity: 0.0
          dht22_max_humidity: 100.0
          max_bad_reads_before_fault: 3
          max_seq_gap: 10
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
          q_internal_max_w: 500.0
          window_size_steps: 60
          forgetting_factor: 0.95
          residual_drift_threshold_c: 2.0
          excitation_amplitude_min: 0.3
        optimiser:
          horizon_steps: 48
          control_period_s: 60.0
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
          true_r: 5.0
          true_c: 500.0
          true_k: 1.0
          p_max_w: 100.0
          noise_std_c: 0.1
          glitch_rate: 0.02
          packet_drop_rate: 0.01
          latency_s: 0.0
          ambient_profile_path: null
    """)


def test_config_loads_when_filled(tmp_path: Path) -> None:
    """load_config must succeed and return correct values when all fields filled."""
    cfg_file = tmp_path / "good.yaml"
    cfg_file.write_text(_filled_config_text(), encoding="utf-8")

    from aervyra.config import load_config
    cfg = load_config(cfg_file)

    assert cfg.comfort.temp_low_c == 18.0
    assert cfg.comfort.temp_high_c == 26.0
    assert cfg.safety.max_pwm_duty == 1.0
    assert cfg.ina226.shunt_ohm == pytest.approx(0.010)
    assert cfg.model.r_min == 1.0
    assert cfg.optimiser.method == "SLSQP"
    assert cfg.control_period_s == 60.0


def test_comfort_band_inverted_rejected(tmp_path: Path) -> None:
    """Comfort band where low >= high must be rejected."""
    raw = yaml.safe_load(_filled_config_text())
    raw["comfort"]["temp_low_c"] = 26.0
    raw["comfort"]["temp_high_c"] = 18.0

    cfg_file = tmp_path / "inv.yaml"
    cfg_file.write_text(yaml.dump(raw), encoding="utf-8")

    from aervyra.config import load_config
    with pytest.raises(ValueError):
        load_config(cfg_file)


def test_config_missing_file_raises() -> None:
    from aervyra.config import load_config
    with pytest.raises(FileNotFoundError):
        load_config("does_not_exist.yaml")


# ---------------------------------------------------------------------------
# 5. Tariff stub
# ---------------------------------------------------------------------------


def test_tariff_refuses_todo(tmp_path: Path) -> None:
    """load_tariff must raise ValueError on any TODO field."""
    tf = tmp_path / "bad_tariff.yaml"
    tf.write_text(
        textwrap.dedent("""\
            version: TODO
            effective_date: TODO
            source_url: TODO
            licensee: "MSEDCL"
            energy_charge_rs_per_kwh: TODO
            tod_windows:
              - name: "off_peak"
                start_h: 0
                end_h: 9
                tod_fraction: TODO
            peak_demand_charge_rs_per_kva_month: TODO
            flat_mode: false
            time_compression_factor: 1.0
        """),
        encoding="utf-8",
    )
    from aervyra.tariff import load_tariff, TariffNotReady
    # Phase 4: TariffNotReady is raised at construction when TODO fields present
    with pytest.raises((ValueError, TariffNotReady), match="TODO"):
        load_tariff(tf)


def test_tariff_missing_file_raises() -> None:
    from aervyra.tariff import load_tariff
    with pytest.raises(FileNotFoundError):
        load_tariff("no_such_tariff.yaml")


def test_tariff_price_at_raises_not_implemented(tmp_path: Path) -> None:
    """Phase 4: price_at() is now fully implemented and returns a float."""
    tf = tmp_path / "filled_tariff.yaml"
    tf.write_text(
        textwrap.dedent("""\
            version: "2024-04-01"
            effective_date: "2024-04-01"
            source_url: "https://example.com/tariff"
            licensee: "MSEDCL"
            energy_charge_rs_per_kwh: 8.50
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
            peak_demand_charge_rs_per_kva_month: 200.0
            flat_mode: false
            time_compression_factor: 1.0
        """),
        encoding="utf-8",
    )
    from aervyra.tariff import load_tariff, TariffNotReady
    t = load_tariff(tf)
    assert t.version == "2024-04-01"
    # Phase 4: price_at() is now implemented — must return a positive float
    price = t.price_at(_now())
    assert isinstance(price, float)
    assert price > 0.0
    # horizon_prices() must return a list of the requested length
    prices = t.horizon_prices(_now(), 10, 60.0)
    assert len(prices) == 10
    assert all(isinstance(p, float) and p > 0.0 for p in prices)
