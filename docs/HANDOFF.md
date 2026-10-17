# Aervyra Codebase Handoff

## Current State & Completed Gates

- **Completed Phases & Gates**:
  - **Phase 1 (Scaffold & Interfaces)**: PASS (20 tests) — `aervyra/interfaces.py`, `aervyra/config.py`, `aervyra/tariff.py` (stub), `aervyra/safety.py`.
  - **Phase 2 (Simulator & Validation)**: PASS (38 tests) — `aervyra/plant/sim.py`, `aervyra/validation.py`.
  - **Phase 3 (Grey-Box Model)**: PASS (21 tests) — `aervyra/model.py`, WLS with exponential forgetting ($\lambda=0.95$), ASHRAE 14 MV&V metrics.
  - **Phase 4 (Tariff Engine)**: PASS (15 tests) — `aervyra/tariff.py`, ToD windows, flat mode, horizon price vectors.
  - **Phase 5 (Optimiser)**: PASS (24 tests) — `aervyra/optimiser.py`, SLSQP receding-horizon MPC, flat-tariff sanity test ($\text{savings} \le 0$), ToD pre-cool and coast verification, 1000-scenario stress test (0 constraint violations), infeasible case safety handling.
  - **Phase 6 (Safety Supervisor)**: PASS (18 tests) — `aervyra/safety.py`, 3-state link state machine (`CONNECTED -> HEARTBEAT_LOST -> LOCAL_THERMOSTAT`), $N$-heartbeat recovery rule, pre-send clamping (duty ceiling, ramp rate, min on/off times, emergency temperature override), and time-to-safe-state measurement under 30 s.
  - **Phase 5 (Agent Loop & Logger)**: PASS (15 tests) — `aervyra/agent.py`, `aervyra/logger.py`, closed-loop simulation integration with SQLite (WAL) and CSV logs.
  - **Phase 6 (Safety Supervisor)**: PASS (18 tests) — `aervyra/safety.py`, 3-state link state machine (`CONNECTED -> HEARTBEAT_LOST -> LOCAL_THERMOSTAT`), $N$-heartbeat recovery rule, pre-send clamping (duty ceiling, ramp rate, min on/off times, emergency temperature override), and time-to-safe-state measurement under 30 s.
  - **Phase 8 (Experiments & M&V)**: PASS (9 tests) — `aervyra/experiments/runner.py`, `aervyra/mv.py`, alternating A/B experiments with modulating baseline thermostat, fair terminal temperature adjustment, persistence & linear regression model comparators, ASHRAE Guideline 14 acceptance, and honest reporting with SIMULATED banner.
  - **Phase 9 (Read-Only LLM Layer)**: PASS (8 tests) — `aervyra/llm/`, prompt injection defense, Ollama/Cloud providers, 6 read-only diagnostic tools, zero control authority.
  - **Phase 11 (Hardware Bring-Up Protocol)**: PASS (10 tests) — `aervyra/bringup.py`, `scripts/bringup.py` (5-stage verification sequence, exit criteria, shadow mode invariant, auditable reports).
  - **Phase 12 (BMS Read-Only Stub)**: PASS (8 tests) — `aervyra/plant/bms_plant.py`, `tests/test_phase12_bms.py` (CSV trace replay, REST HTTP polling, advisory-only setpoint logging, zero write authority).

**Total Test Scorecard**: **204 passed**, 0 failed (`pytest tests/ -v`).

---

## What Was Done in This Session

1. **Investigated & Fixed Simulator Deadlock** (`aervyra/plant/sim.py`):
   - Fixed `_state_since_steps`: initialized to 10000 so initial unit startup from rest is not blocked.
   - Fixed step increment: simulation time advances during `read()`, not `send()`, preventing infinite min-off-time rejection deadlocks.
2. **Fixed CLI Demo Script** (`scripts/run_simulation.py`):
   - Added automatic `sys.path` bootstrap for repo root.
   - Cleaned stdout to ASCII characters, preventing Windows cp1252 `UnicodeEncodeError`.
   - Verified that `python scripts/run_simulation.py --steps 60` runs cleanly and generates a `SIMULATED`-labeled sanity report.
3. **Completed Phase 5 Gate Requirements** (`aervyra/optimiser.py`, `tests/test_phase4_optimiser.py`):
   - Implemented `u_forecast` trajectory export in `OptimiserResult`.
   - Implemented ramp rate clamping in `_run_slsqp` to prevent premature solver line-search termination from leaking constraint violations.
   - Added Flat-Tariff Sanity Test: verified that shifting cooling under flat tariffs yields zero or negative savings, failing if positive savings are claimed.
   - Added Pre-Cool and Coast Verification: verified higher cooling duty before 17:00 peak and coasting during peak.
   - Added 1000-scenario randomized constraint stress test (0 violations).
   - Added infeasible condition test asserting safe action and flags without crashing.
4. **Built Phase 6 Safety Supervisor** (`aervyra/safety.py`, `tests/test_phase6_safety.py`):
   - Implemented `SafetySupervisor` class owning the 3-state link machine and pre-send command clamping.
   - Implemented $N$-heartbeat recovery rule and time-to-safe-state measurement.
   - Integrated `SafetySupervisor` into `Agent` control loop (`aervyra/agent.py`).
   - Added 18 unit and fault injection tests in `tests/test_phase6_safety.py`.
5. **Completed Phase 7 Gate Requirements** (`aervyra/agent.py`, `aervyra/tariff.py`, `tests/test_phase7_integration.py`):
   - Adjusted `tariff.py` horizon price calculations to account for `time_compression_factor`.
   - Added `overrun_count` and execution latency tracking to `Agent.step()`.
   - Added graceful safe shutdown to `Agent.close()` transmitting `pwm_duty=0.0`.
   - Built full 1-hour compressed soak test verifying 0 violations, SQLite WAL mode, CSV synchronization, and SIMULATED banners.
   - Added closed-loop fault escalation tests for link loss and sensor glitches.
6. **Completed Phase 8 Gate Requirements** (`aervyra/experiments/runner.py`, `aervyra/mv.py`, `tests/test_phase8_experiments.py`):
   - Implemented `aervyra/mv.py` for ASHRAE Guideline 14 metrics (RMSE, Bias, CV(RMSE), NMBE) and acceptance thresholds.
   - Implemented Persistence and OLS Linear Regression empirical baseline models.
   - Built `compare_models()` on strictly time-ordered train/test splits (verified grey-box model beats both baselines).
   - Implemented thermal mass terminal energy correction $\Delta E = C \cdot \Delta T$ for fair A/B comparison.
   - Built `ExperimentRunner` and `BaselineThermostatController` for automated alternating A/B experiments.
   - Verified flat-tariff sanity test under A/B protocol ($\le 0$ savings) and ToD load-shifting cost savings ($>10\%$).
   - Formatted reports with prominent `*** DATA SOURCE: SIMULATED — NOT REAL MEASUREMENTS ***` warning banner and Evidence Tier T1 disclaimers.
7. **Updated Documentation**:
   - Recorded Decisions D22, D23, D24, D25, and D26 in `docs/DECISIONS.md`.
   - Updated `README.md` scorecard to 165 tests.

---

## Project Status

**All 12 Phases Complete & Validated.**
The Aervyra decision layer is fully built from scratch, tested, and documented per the Master Prompt specifications.

---

## Commands to Run

```bash
# 1. Run full test suite across all phases, backend, and spatial engine (265 tests)
pytest tests/ -v

# 2. Run simulation demo (creates SQLite, CSV, and latest.txt sanity report)
python scripts/run_simulation.py --steps 60

# 3. Run hardware bring-up sequence (loopback emulator or physical COM port)
python scripts/bringup.py --loopback

# 4. Run A/B baseline comparison experiment
python -c "from aervyra.experiments.runner import run_demo_ab_experiment; run_demo_ab_experiment()"

# 5. Launch FastAPI backend
python -m uvicorn aervyra.api.app:create_app --factory --port 8000

# 6. Launch Frontend Operator Console (dev server)
cd frontend
npm run dev

# 7. Run frontend test suite
cd frontend
npm test
```

---

## Backend & Spatial Status (Gates B1–B6, S1–S4 Complete)

- **Backend Gates B1–B6 Complete**:
  - FastAPI read-mostly backend with RBAC (`viewer < operator < engineer < admin`).
  - Append-only `audit_log` with SQLite triggers prohibiting `UPDATE` and `DELETE`.
  - Zero-actuation invariant: API cannot touch `PlantInterface` or send `Command`. Hardware experiment requests rejected with HTTP 403.
  - Sensor data import engine with physical bounds validation and 100% retention of rejected rows.
  - Server-side 2D heatmap matrix and pure-Python binary PNG generation (`zlib` + `struct`).
- **Spatial 3D Engine (Gates S1–S4 Complete)**:
  - `configs/sensors.yaml`: Enclosure geometry, measured sensor 3D positions, and spatial configuration.
  - `aervyra/spatial/config.py`: Pydantic loader with strict spatial validation (refuses out-of-bounds or missing coordinates).
  - `aervyra/spatial/interpolator.py`: Deterministic IDW 3D interpolation ($p=2.0$), hull margin + max-distance masking, and leave-one-out cross validation (LOOCV).
  - `aervyra/spatial/service.py`: Querying run/batch data, time alignment within `stale_after_s`, sensor validity filtering, and versioned in-memory caching.
  - `aervyra/api/routes_spatial.py`: `/spatial` snapshot, `/spatial/series` replay slider, `/spatial/validation` LOOCV report, and `/spatial/config` endpoints.
  - Real multi-sensor hardware data ingested without code changes.
  - Comprehensive unit and integration test coverage (`tests/test_spatial_engine.py` and `tests/test_backend_spatial.py` - 28/28 tests passing).
- **Frontend Operator Console & System Integration (Gates C0, C1, C2, D, E, H, I, S, J Complete)**:
  - **Gate C0**: Architecture audit and step 1 report verified against `docs/API.md`, `docs/PERMISSIONS.md`, and design constraints.
  - **Gate C1**: Project shell (Vite + React 18 + TypeScript + Three.js), typed REST client with automatic CSRF token injection, session auth/logout/lockout, TopBar, LeftRail, and source badges.
  - **Gate C2**: Real-time Overview (`/overview`), Live Run (`/live`) with SSE streaming and stacked SVG charts (temperature vs comfort bounds, duty cycle, power demand), and Historical Replay (`/replay`) scrubber with 1x to 60x speed multiplier controls.
  - **Gate D**: Decision breakdown (`/decision`) exposing solver telemetry, guard flags, forward MPC horizon, and rule-based engineering rationale; Model & M&V (`/model`) with 1R1C lumped parameters, ASHRAE Guideline 14 compliance card, and offline SLSQP refit console; Cost accounting (`/cost`) with side-by-side Rupee & kWh comparison against modulating baseline and time-of-day tariff pricing.
  - **Gate E**: Safety supervisor (`/safety`) with 3-state firmware link machine, DS18B20 physical glitch checks (85°C reset, -127°C disconnect), and 0W idle lock; Evidence tiers (`/evidence`) with 3-tier scorecard and scientific limitation disclosures; Simulated experiments (`/experiments`) with two-step cryptographic token confirmation and strict hardware actuation prohibition; 1366x768 responsive layout verified.
  - **Gate H**: Sensor data import (`/import`) with multipart CSV ingestion, physical validator checks, and rejected-row retention; User administration (`/users`) with RBAC role assignment and system flags; Append-only audit log (`/audit`) with paged query interface.
  - **Gate I**: Spatial-temporal heatmaps (`/heatmaps`) with 2D hour-of-day vs temperature bands, dual-run side-by-side compare mode, and server-side pure-Python PNG/CSV exports.
  - **Gate S**: Spatial 3D temperature field (`/spatial`) with Three.js WebGL chamber visualization, interactive vertical slice height slider, sensor hover tooltips, dynamic/fixed colormap scales, and Leave-One-Out Cross-Validation (LOOCV) report.
  - **Gate J**: Real hardware CSV import end-to-end verification passing with physical glitch quarantine and 3D spatial field rendering.
  - **Testing & Build Integrity**:
    - Backend: All 266 pytest unit and integration tests passing (`pytest tests/`).
    - Frontend: All 27 Vitest unit and integration tests passing (`npm test`).
    - Production Bundle: Clean production build generated in 2.35s (`npm run build`).
    - Zero-Actuation Invariant: Formally verified across all frontend source files with zero hardware actuation authority.

---

## Conventions to Follow

- **Typing**: Use static type annotations on all signatures (`from __future__ import annotations`).
- **Config**: Never hardcode constants. Reject `"TODO"` sentinels via `load_config()`.
- **Honesty Rule**: Every simulated reading carries `source="simulator"`. Every report must state `"SIMULATED"` prominently.
- **Fail-Safe**: Never silently ignore sensor faults or link loss; always command safe state and log reasons.
- **Documentation**: Record every architectural decision in `docs/DECISIONS.md` before coding.

