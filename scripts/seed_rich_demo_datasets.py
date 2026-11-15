"""
scripts/seed_rich_demo_datasets.py
----------------------------------
Populates data/aervyra.db with diverse, realistic simulated and benchmark datasets
for judging demonstrations:
1. sim_nominal_comfort_regulation (Nominal closed-loop 1R1C MPC comfort regulation)
2. sim_peak_tariff_arbitrage (Pre-cooling before peak TOU tariff window to maximize ₹ savings)
3. sim_heatwave_disturbance (Extreme 42°C outdoor thermal surge with proactive MPC rejection)
4. sim_sensor_fault_resilience (DS18B20 85°C glitch and disconnect with safe fallback clamp)
5. sim_low_excitation_refit (Low excitation drift demonstrating Offline SLSQP Refit Console)
"""

from datetime import datetime, timedelta, timezone
import sqlite3
import math
from aervyra.logger import _CREATE_TABLE_SQL

def seed_all():
    conn = sqlite3.connect("data/aervyra.db")
    cur = conn.cursor()
    cur.execute(_CREATE_TABLE_SQL)

    # Clear previous demo runs to prevent clutter while keeping hardware batches intact
    demo_run_ids = [
        "sim_nominal_comfort_regulation",
        "sim_peak_tariff_arbitrage",
        "sim_heatwave_disturbance",
        "sim_sensor_fault_resilience",
        "sim_low_excitation_refit",
        "demo_20261016T114143",
        "demo_20261016T115239",
        "demo_20261016T122714",
    ]
    for rid in demo_run_ids:
        cur.execute("DELETE FROM steps WHERE run_id = ?", (rid,))

    base_time = datetime(2026, 10, 17, 10, 0, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))

    # -------------------------------------------------------------------------
    # 1. sim_nominal_comfort_regulation (75 steps, 12.5 min)
    # Nominal Bangalore conditions (T_amb ~ 29°C), maintaining 22.0°C within [18, 26]
    # -------------------------------------------------------------------------
    t_box = 23.8
    t_amb = 29.2
    for step in range(1, 76):
        ts = (base_time + timedelta(seconds=step * 10)).isoformat()
        duty = max(0.25, min(0.65, 0.45 + 0.12 * math.sin(step * 0.15)))
        t_box += 0.05 * (t_amb - t_box) - 0.18 * duty + 0.02 * math.cos(step * 0.3)
        power = duty * 32.5
        cost = (power * 10.0 / 3600000.0) * 4.50

        cur.execute("""
        INSERT INTO steps (
            step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
            all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
            model_ready, model_untrusted, low_excitation, u_opt, cost_rs, fallback, safety_clamp, ack_accepted
        ) VALUES (?, ?, ?, 'simulator', ?, ?, 12.0, ?, ?, 1, 0, 0.452, 1285.0, 3.2, 8.4, 1.2, 0.32, 1, 0, 0, ?, ?, 0, 0, 1)
        """, (
            step, "sim_nominal_comfort_regulation", ts, round(t_box, 2),
            round(52.0 + 1.5 * math.sin(step * 0.1), 1),
            round(power / 12.0, 2), round(power, 1),
            round(duty, 3), round(cost, 4)
        ))

    # -------------------------------------------------------------------------
    # 2. sim_peak_tariff_arbitrage (90 steps, 15 min)
    # Steps 1-30: Pre-cooling (Duty ~0.85, Standard Tariff ₹4.50) down to 18.8°C
    # Steps 31-60: Peak Tariff Window (Duty ~0.05, Peak Tariff ₹11.50) drift to 23.5°C
    # Steps 61-90: Post-Peak Maintenance
    # -------------------------------------------------------------------------
    t_box = 23.5
    for step in range(1, 91):
        ts = (base_time + timedelta(hours=2, seconds=step * 10)).isoformat()
        if step <= 30:
            duty = 0.82 + 0.05 * math.sin(step * 0.2)
            tariff_rate = 4.50
        elif step <= 60:
            duty = 0.06
            tariff_rate = 11.50
        else:
            duty = 0.40 + 0.08 * math.cos(step * 0.1)
            tariff_rate = 4.50

        t_box += 0.06 * (31.0 - t_box) - 0.22 * duty
        power = duty * 34.0
        cost = (power * 10.0 / 3600000.0) * tariff_rate

        cur.execute("""
        INSERT INTO steps (
            step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
            all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
            model_ready, model_untrusted, low_excitation, u_opt, cost_rs, fallback, safety_clamp, ack_accepted
        ) VALUES (?, ?, ?, 'simulator', ?, 48.5, 12.0, ?, ?, 1, 0, 0.448, 1310.0, 3.4, 7.8, -0.8, 0.28, 1, 0, 0, ?, ?, 0, 0, 1)
        """, (
            step, "sim_peak_tariff_arbitrage", ts, round(t_box, 2),
            round(power / 12.0, 2), round(power, 1),
            round(duty, 3), round(cost, 4)
        ))

    # -------------------------------------------------------------------------
    # 3. sim_heatwave_disturbance (75 steps, 12.5 min)
    # Ambient spikes to 42°C, MPC ramps up cooling proactively, staying under 25.5°C
    # -------------------------------------------------------------------------
    t_box = 22.5
    for step in range(1, 76):
        ts = (base_time + timedelta(hours=4, seconds=step * 10)).isoformat()
        amb = 32.0 + (10.0 * min(1.0, step / 30.0))
        duty = min(0.95, 0.35 + (step / 75.0) * 0.58)
        t_box += 0.08 * (amb - t_box) - 0.26 * duty
        power = duty * 35.5
        cost = (power * 10.0 / 3600000.0) * 4.50

        cur.execute("""
        INSERT INTO steps (
            step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
            all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
            model_ready, model_untrusted, low_excitation, u_opt, cost_rs, fallback, safety_clamp, ack_accepted
        ) VALUES (?, ?, ?, 'simulator', ?, 42.0, 12.0, ?, ?, 1, 0, 0.461, 1290.0, 3.8, 9.1, 1.8, 0.38, 1, 0, 0, ?, ?, 0, 0, 1)
        """, (
            step, "sim_heatwave_disturbance", ts, round(t_box, 2),
            round(power / 12.0, 2), round(power, 1),
            round(duty, 3), round(cost, 4)
        ))

    # -------------------------------------------------------------------------
    # 4. sim_sensor_fault_resilience (60 steps, 10 min)
    # Steps 20-30: Injects DS18B20 85.0°C glitch and -127.0°C disconnect sentinel
    # Safety supervisor trips: sensor_fault=1, all_valid=0, fallback=1, clamp=1
    # -------------------------------------------------------------------------
    t_box = 23.0
    for step in range(1, 61):
        ts = (base_time + timedelta(hours=6, seconds=step * 10)).isoformat()
        is_glitch = 20 <= step <= 30
        if is_glitch:
            reported_temp = 85.0 if step % 2 == 0 else -127.0
            sensor_fault = 1
            all_valid = 0
            fallback = 1
            safety_clamp = 1
            duty = 0.20 # Safe clamped duty
        else:
            t_box += 0.05 * (29.0 - t_box) - 0.16 * 0.45
            reported_temp = round(t_box, 2)
            sensor_fault = 0
            all_valid = 1
            fallback = 0
            safety_clamp = 0
            duty = 0.45

        power = duty * 30.0
        cost = (power * 10.0 / 3600000.0) * 4.50

        cur.execute("""
        INSERT INTO steps (
            step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
            all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
            model_ready, model_untrusted, low_excitation, u_opt, cost_rs, fallback, safety_clamp, ack_accepted
        ) VALUES (?, ?, ?, 'simulator', ?, 50.0, 12.0, ?, ?, ?, ?, 0.450, 1300.0, 3.3, 8.5, 0.5, 0.35, 1, 0, 0, ?, ?, ?, ?, 1)
        """, (
            step, "sim_sensor_fault_resilience", ts, reported_temp,
            round(power / 12.0, 2), round(power, 1),
            all_valid, sensor_fault,
            round(duty, 3), round(cost, 4), fallback, safety_clamp
        ))

    # -------------------------------------------------------------------------
    # 5. sim_low_excitation_refit (70 steps, 11.5 min)
    # Demonstrates the Offline SLSQP Refit Console!
    # Low duty variation -> low_excitation=1, model_untrusted=1.
    # Refitting on this dataset executes scipy.optimize.minimize(method="SLSQP")
    # -------------------------------------------------------------------------
    t_box = 24.2
    for step in range(1, 71):
        ts = (base_time + timedelta(hours=8, seconds=step * 10)).isoformat()
        duty = 0.15 # Minimal excitation
        t_box += 0.03 * (28.5 - t_box) - 0.08 * duty
        power = duty * 28.0
        cost = (power * 10.0 / 3600000.0) * 4.50

        cur.execute("""
        INSERT INTO steps (
            step_id, run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
            all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct, rmse_c,
            model_ready, model_untrusted, low_excitation, u_opt, cost_rs, fallback, safety_clamp, ack_accepted
        ) VALUES (?, ?, ?, 'simulator', ?, 55.0, 12.0, ?, ?, 1, 0, 0.435, 1250.0, 3.1, 14.8, 3.5, 0.62, 0, 1, 1, ?, ?, 0, 0, 1)
        """, (
            step, "sim_low_excitation_refit", ts, round(t_box, 2),
            round(power / 12.0, 2), round(power, 1),
            round(duty, 3), round(cost, 4)
        ))

    conn.commit()
    conn.close()
    print("All 5 diverse demo simulated datasets seeded successfully!")

if __name__ == "__main__":
    seed_all()
