# Aervyra Codebase Handoff

## Hardware Adaptation (Sensing + Live Ingest) — Gates R0, R1, R2 Completed

### Real Hardware Bench Truth
- **Peltier (Thermoelectric) Cooler Model**: Central AC bench model. Proves sensing, modeling ($Q_{cool} = a \cdot p - b \cdot \Delta T$), and safe control.
- **Microcontroller**: ESP32 serving JSON over Wi-Fi at `GET http://<ESP32-IP>/data` polled at 1 Hz. The host adds timestamps (ESP32 has no RTC).
- **Sensors**:
  - $T_{cold}, T_{hot}, T_{amb}$: 3 DS18B20 temperature probes. Sentinels 85.0°C and -127.0°C strictly rejected. $T_{hot}$ high warning at 55°C.
  - $rh$: DHT11 relative humidity, nullable (`null` = valid "no reading yet", never zeroed, never forward-filled).
  - $v, i, p, wh$: INA219 power meter. Values arrive pre-computed by firmware.
  - Control state: `duty` (0-100), `mode` (0=off, 1=coast, 2=full), `on` (1 when powered), `fault` (0-5), `rpm` (fan tachometer), `up` (uptime seconds).
- **Actuation**: Sensing-only mode enforced (`actuation_enabled: false` in `configs/default.yaml`). All commands refused with shadow-mode acknowledgement.

### What Changed in Code (R1 & R2)
1. **Interfaces** (`aervyra/interfaces.py`):
   - `Reading` v2: fields for $T_{cold}, T_{hot}, T_{amb}, rh, rh\_age\_s, v, i, p, wh, wh\_delta\_corrected, \Delta T, cost\_rs$, fault name, etc. Backward compatible with v1 property aliases.
   - `Command` v2: `mode` enum (`off`, `coast`, `full`), `reset` flag, `duty`.
2. **Config** (`aervyra/config.py`, `configs/default.yaml`, `configs/sensors.yaml`, `configs/devices.yaml`):
   - `Ina219Config` replaced INA226 shunt calibration math.
   - DHT11 nullable config with warning thresholds.
   - `HttpPlantConfig`, `PollHealthConfig`, `IngestConfig`, and `FeatureFlagsConfig`.
   - `devices.yaml` registry supporting multiple ESP32 devices.
3. **Validation** (`aervyra/validation.py`):
   - Stateful multi-sensor validation covering cold/hot/ambient, nullable RH, INA219 limits, power cross-checks, fault codes, actuator consistency, and calibration offset reporting.
4. **Plant Adapters** (`aervyra/plant/`):
   - Created `HttpPlant` (`aervyra/plant/http_plant.py`) implementing `PlantInterface`.
   - Replaced `serial_plant.py` and `loopback.py` with explicit deprecation stubs.
   - Deferred `bms_plant.py` under `aervyra/plant/_deferred/`.
5. **Live Ingestion Service** (`aervyra/ingest.py`, `aervyra/api/db.py`):
   - 1 Hz polling, single-writer SQLite WAL mode (`readings_v2` table), append-only raw JSONL logs (`data/raw/<device_id>.jsonl`).
   - Monotonic reboot detection & segment isolation (`segment_id` UUID).
6. **Feature Flag Disables**:
   - Spatial 3D (`aervyra/api/routes_spatial.py`) returns HTTP 409 Conflict.
   - Frontend LeftRail and App view updated to hide Spatial View.
7. **Testing & Tools**:
   - `tests/fake_device_server.py`: test-only local HTTP server.
   - `tests/test_reading_v2.py`: R2 gate tests for contracts, sentinels, faults, resets, and stale detection.
   - `tests/test_ingest.py`: live ingest service integration tests.
   - `scripts/live_smoke.py`: 60-second real hardware smoke test script.
   - `docs/FIRMWARE_REQUESTS.md`: feature requests for firmware author.

### Next Gate Steps
- **Gate R3**: Run `python scripts/live_smoke.py` against the real ESP32 at `192.168.0.108` and record a 30-minute session.
- **Gate R4**: Run full validation & derived tariff cost verification on recorded data.
- **Gate R5**: Update frontend Overview/Live Run screens to display all Reading v2 metrics ($T_{cold}, T_{hot}, T_{amb}, \Delta T, rh, v, i, p, wh, \text{fault}, \text{rpm}$, poll latency, stale banner).
- **Gate R6 & R7**: Fit Peltier grey-box model ($M1: C_c \frac{dT_c}{dt} = \frac{T_{amb}-T_c}{R_{leak}} + Q_{cool}$) and deploy rolling accuracy metrics.

---

## Current State & Completed Gates (Prior History)
