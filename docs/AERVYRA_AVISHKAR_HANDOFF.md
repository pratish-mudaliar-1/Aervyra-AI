# Aervyra AI · Avishkar 2026 Software & AI Handoff

> **Purpose:** Complete hardware-to-software handoff for the Software / AI developer so the backend, React dashboard, and Grey-Box MPC Tariff Optimizer run **100% on real dual-ESP32 hardware** and are **competition-ready for Avishkar 2026** (including unknown venue WiFi networks).

---

## 1. Verified Hardware Architecture (Frozen)

* **Dual-ESP32 Split:**
  * **SENSE Node (ESP32 #1):**
    * `GPIO 4`: 3× DS18B20 probes (`t_cold`, `t_hot`, `t_box`) with `4.7 kΩ` pull-up to `3V3`
    * `GPIO 15`: `DHT11` ambient temp & humidity (`t_amb`, `rh`)
    * `GPIO 21 / 22`: I2C `1602 LCD` (`0x27`) showing alternating Temps & Cost/Watts
    * `GPIO 17 (TX2)` / `GPIO 16 (RX2)` + `GND`: `115200` baud CRC32-framed UART2 link to CTRL Node
  * **CTRL Node (ESP32 #2):**
    * `GPIO 18`: `IRLZ44N` Logic-Level N-MOSFET Gate (`100 Ω` series + `10 kΩ` pull-down to GND, `1 kHz` PWM) switching `TEC1-12706` Peltier (`+12 V` SMPS, `1N4007` flyback clamp)
    * `GPIO 21 / 22`: `INA219` (`0x40`) upgraded with **`R010` (`0.010 Ω`)** shunt (`5.0 A` max)
    * **No 4-wire fan tachometer:** Both hot and cold fans run directly on 12V (pulling air outward from fins). `fanReady = true` and `fault = 4` (fan stall) are disabled in firmware.
* **Firmware Files (Latest Verified):**
  * CTRL: `c:\Users\thaku\OneDrive\Documents\Arduino\aervyra_ctrl_node\aervyra_ctrl_node.ino`
  * SENSE: `c:\Users\thaku\OneDrive\Documents\Arduino\aervyra_sense_node\aervyra_sense_node.ino`

---

## 2. ESP32 HTTP API & Venue WiFi / IP Handling (Avishkar-Ready)

### Endpoints Served by CTRL ESP32:
* **`GET /data`** (poll at `1 Hz`):
  ```json
  {"t_cold":20.75,"t_hot":32.88,"t_box":28.38,"t_amb":28.60,"rh":52.7,"v":10.12,"i":2.365,"p":23.94,"wh":0.193,"duty":100,"mode":2,"on":1,"fault":0,"rpm":0,"up":1486}
  ```
  * `mode`: `0=OFF`, `1=COAST (35%)`, `2=FULL (100%)`, `3=MANUAL (duty=0..100)`
  * `fault`: `0=OK`, `1=SENSE Link Lost`, `2=Hot > 65°C`, `3=Overcurrent (>6.5A + V<9.5V)`
* **`GET /cmd?...`**:
  * `/cmd?mode=off` | `/cmd?mode=coast` | `/cmd?mode=full`
  * `/cmd?duty=0..100` *(enters `M_MANUAL` mode)*
  * `/cmd?reset=1` *(auto-cleared on `mode=` / `duty=` as well)*

### Zero-Config Network Discovery (When WiFi/IP Changes at Avishkar):
1. **mDNS:** CTRL ESP32 registers **`http://aervyra-ctrl.local`**.
2. **AP Hotspot Fallback:** If saved WiFi (`Anas`) is unavailable after 3s at the venue, CTRL ESP32 automatically creates WiFi hotspot **`Aervyra-Bench`** (password: `aervyra123`) at **`192.168.4.1`**.
3. **Backend Auto-Discovery (`routes_system.py`):** `/system/esp/data?ip=auto` automatically probes `[last_good_ip, "aervyra-ctrl.local", "192.168.4.1", "192.168.0.107"]` and caches the active host.

---

## 3. Real Measured Hardware Physics & Calibrated AI Model

Fitted from actual 25-minute sealed-box step response (`data/bench_logs/test_sealed_full_20261128_042039.csv`) via `scripts/load_our_bench_data.py`:
* **Thermal Resistance ($R_{\text{hat}}$):** `0.805 K/W`
* **Thermal Capacitance ($C_{\text{hat}}$):** `127.7 J/K`
* **Effective Cooling Factor ($k_{\text{cool}}$):** `0.417` (`~10.2 W` net cooling at `24.5 W` electrical input, `10.1–10.4 V`, `~2.4 A`)
* **Validation Metrics:** `RMSE = 0.216 °C` | `CV(RMSE) = 1.01%` | `NMBE = -0.09%`
* **Mumbai MSEDCL ToD Tariff (`configs/tariff.yaml`):**
  * `00:00–09:00` Off-Peak (`-20%`): `₹6.80 / kWh`
  * `09:00–17:00` Solar Hours (`0%`): `₹8.50 / kWh`
  * `17:00–24:00` Evening Peak (`+25%`): `₹10.625 / kWh`

---

## 4. What Was Already Fixed vs. What the Software AI Should Complete for Avishkar

### Already Fixed Locally:
1. `pyproject.toml`: Added `[build-system]` + `include = ["aervyra*"]` + dependencies.
2. `configs/tariff.yaml` & `configs/default.yaml`: Filled MSEDCL ToD values and raised `max_current_a: 5.0` for `R010` shunt.
3. `frontend/postcss.config.js`: Prevented Vite from loading stray parent PostCSS configs.
4. `aervyra/plant/http_plant.py`: Added `duty` (`0..100`) support to `HttpPlant.send()` and set default host to `http://aervyra-ctrl.local/data`.
5. `scripts/seed_backend.py` & `scripts/bringup.py`: Fixed fresh-clone DB/admin initialization and replaced deleted `SerialPlant` / `LoopbackDevice` imports with `HttpPlant`.
6. `firmware/arduino/`: Synced latest verified `aervyra_ctrl_node.ino` (`mDNS`, `Aervyra-Bench` AP fallback, `M_MANUAL`, auto-clear fault) and `aervyra_sense_node.ino` (`DHT11`).
7. `aervyra/api/routes_system.py`: Added `/system/esp/data?ip=auto` and `/system/esp/cmd` live WiFi proxy.
8. `frontend/src/components/LiveEspPanel.tsx` + `App.tsx` + `OverviewView.tsx`: Added global **▶ START / ■ STOP SYSTEM** + **Manual PWM Slider (`0–100%`)** on every page, and wired `OverviewView` KPI cards (Box, Cold, Hot, Peltier ΔT, Power, Live ₹/hr burn rate) to read live ESP32 telemetry every 1s.
9. `data/aervyra.db`: Replaced generic `sim_*` runs with our 4 real hardware/calibrated runs via `scripts/load_our_bench_data.py`.

### Remaining Tasks for the Software Guy's AI (To Make Everything 100% Live):
1. **Add a Background Live Control & DB Logger Loop in `aervyra/api/app.py`:**
   * Poll `HttpPlant.read()` every `1 s` when live mode is active, append real readings into `steps` (`source="hardware"`), and optionally run the `SLSQP` tariff optimizer every `control_period_s` (60s) when **Auto-MPC** is enabled.
2. **Wire `LiveRunView.tsx` & `CostView.tsx` to Live ESP32:**
   * Stream live ESP32 points directly into `LiveRunView.tsx` charts and `CostView.tsx` when live mode is active.
