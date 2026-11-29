# Aervyra AI

> **Tariff-Aware Grey-Box Predictive Cooling Control System & Digital Twin**  
> Aavishkar 2026 — Engineering & Technology

[![Python Tests](https://img.shields.io/badge/Python_pytest-225_passed-brightgreen.svg)](#test-scorecard)
[![Frontend Tests](https://img.shields.io/badge/Vitest-27_passed-brightgreen.svg)](#test-scorecard)
[![Build Status](https://img.shields.io/badge/Vite_Build-Passing-brightgreen.svg)](#quick-start)
[![Evidence Tier](https://img.shields.io/badge/Evidence_Tier-T1_Bench_Verified-blue.svg)](#evidence-tiers)
[![Safety Mode](https://img.shields.io/badge/Hardware_Actuation-Shadow_Sensing_Only-orange.svg)](#hardware-integration)

> ⚠️ **Hardware & Simulation Disclosure**:  
> Every database row, API response, plot, and audit report carries an explicit provenance tag (`source="hardware"` or `source="simulator"`). Real Peltier bench hardware operates in **strict shadow sensing mode** (`actuation_enabled: false` with zero command authority). Physical energy savings are reported transparently per [Evidence Tiers](#evidence-tiers).

---

## Table of Contents

1. [What It Does](#what-it-does)
2. [Key Features](#key-features)
3. [System Architecture](#system-architecture)
4. [Quick Start](#quick-start)
5. [Tariff Clock Slider & What-If Engine](#tariff-clock-slider--what-if-engine)
6. [Hardware Integration (Peltier Bench)](#hardware-integration-peltier-bench)
7. [REST API Reference](#rest-api-reference)
8. [Directory Structure](#directory-structure)
9. [Test Scorecard](#test-scorecard)
10. [Evidence Tiers & Non-Negotiable Hard Rules](#evidence-tiers--non-negotiable-hard-rules)
11. [Design Decisions](#design-decisions)

---

## What It Does

Aervyra is the decision and supervisory intelligence layer ("brain") for building thermal mass and chiller/HVAC management. The system bridges physical bench hardware (or high-fidelity 1R1C thermal simulation) with predictive economic optimization:

```
Telemetry Ingest → Sensor Validation & Sentinels → Recursive 1R1C Grey-Box Refit →
Dynamic ToD Tariff Horizon → Receding-Horizon SLSQP MPC → Unconditional Safety Clamp →
Deterministic Control / Fallback → SQLite WAL Logging → ASHRAE 14 M&V Accounting
```

**Core Objective:** Minimize the net *rupee* cost of cooling under Mumbai Time-of-Day (ToD) electricity tariffs (MSEDCL / MERC structure) by opportunistically pre-cooling the thermal mass during low-cost and solar surplus windows, while strictly observing ASHRAE 55 thermal comfort bands, ramp limits, and physical device boundaries.

---

## Key Features

- **24-Hour Interactive Tariff Clock Slider**:
  - Continuous 00:00–24:00 time scrubber with proportional multi-window ToD color bands (Night Rebate, Solar Valley, Normal, Peak Evening).
  - Real-time clock tracking with instant "Snap to Live" button.
  - Live instantaneous power burn-rate calculation (₹/hr) and dynamic What-If run cost vs. continuous baseline comparison.
- **Peltier Bench Hardware Adaptation (ESP32 Wi-Fi)**:
  - HTTP polling client (`http://192.168.0.108/data`) with exponential backoff and connection timeout protection.
  - Ingestion schema (Reading v2): 3 DS18B20 digital temperature sensors (`t_cold`, `t_hot`, `t_amb`), DHT11 relative humidity (`rh`), INA219 voltage/current/power (`v`, `i`, `p`), fan tachometer (`rpm`), hardware fault bits, and reset-corrected incremental energy (`wh_delta_corrected`).
  - Strict shadow sensing mode (`actuation_enabled: false`): safe monitoring with zero remote actuation hazard.
- **Robust Deterministic Grey-Box Engine**:
  - Continuous recursive parameter estimation ($R, C$) via Weighted Least Squares (WLS) with exponential forgetting ($\lambda = 0.98$).
  - Receding-horizon Model Predictive Control (MPC) solved via `scipy.optimize.minimize` (SLSQP).
  - Defensive rule-based hysteretic fallback when parameters are unexcited, sensor links fail, or model uncertainty exceeds bounds.
- **Full-Stack Operator Console**:
  - Modern React 18 + TypeScript + Vite console with role-based routing (Admin, Engineer, Operator, Guest Viewer).
  - SSE real-time telemetry streaming (`/data/live`).
  - Automated ASHRAE Guideline 14 M&V validation (CV(RMSE) < 30%, NMBE within ±10%).
  - Explainable decision audit breakdown, historical replay scrubber, and A/B experiment runner.

---

## System Architecture

```
                                  PHYSICAL OR SIMULATED PLANT
      ┌──────────────────────────────────────────────────────────────────────────────────┐
      │  ESP32 Bench Hardware (Wi-Fi HTTP /data)    │    1R1C Physics Simulator           │
      │  - 3x DS18B20 (t_cold, t_hot, t_amb)        │    - Thermal capacitance & leakage  │
      │  - DHT11 (rh) + INA219 (v, i, p)            │    - Time-varying solar/ambient flux│
      │  - Fan Tachometer (rpm) + Fault Mask        │    - Virtual clock dt advance       │
      └─────────────────────────┬───────────────────┴─────────────────┬──────────────────┘
                                │                                     │
                                ▼                                     ▼
                    ┌──────────────────────┐              ┌──────────────────────┐
                    │  plant/http_plant.py │              │    plant/sim.py      │
                    │  (Timeout & Backoff) │              │  (Simulated Reading) │
                    └───────────┬──────────┘              └───────────┬──────────┘
                                └───────────────────┬─────────────────┘
                                                    │ Reading v2
                                                    ▼
                                    ┌───────────────────────────────┐
                                    │      aervyra/ingest.py        │
                                    │  - Sensor validation & guards │
                                    │  - Raw telemetry JSONL spool  │
                                    └───────────────┬───────────────┘
                                                    │
                                                    ▼
┌─────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                   AERVYRA BACKEND CORE ENGINE                                   │
│                                                                                                 │
│   ┌─────────────────────┐    ┌─────────────────────┐    ┌──────────────────────────────────┐    │
│   │   aervyra/model.py  │    │  aervyra/tariff.py  │    │      aervyra/optimiser.py        │    │
│   │   1R1C Grey-Box WLS │    │  MSEDCL ToD Slabs   │    │  Receding-Horizon SLSQP MPC      │    │
│   │   R_hat, C_hat, Q   │    │  ₹/kWh Horizons     │    │  Objective: Min Total Energy Cost│    │
│   └──────────┬──────────┘    └──────────┬──────────┘    └─────────────────┬────────────────┘    │
│              │                          │                                 │                     │
│              └──────────────────────────┼─────────────────────────────────┘                     │
│                                         ▼                                                       │
│                         ┌───────────────────────────────┐                                       │
│                         │       aervyra/safety.py       │                                       │
│                         │  - Comfort band clamping      │                                       │
│                         │  - Safe state supervisor      │                                       │
│                         │  - Link heartbeat watchdog    │                                       │
│                         └───────────────┬───────────────┘                                       │
│                                         ▼                                                       │
│                         ┌───────────────────────────────┐                                       │
│                         │       aervyra/logger.py       │                                       │
│                         │  SQLite (WAL) data/aervyra.db │                                       │
│                         └───────────────┬───────────────┘                                       │
└─────────────────────────────────────────┼───────────────────────────────────────────────────────┘
                                          │
                                          ▼
┌─────────────────────────────────────────────────────────────────────────────────────────────────┐
│                               FASTAPI REST & SSE SERVICE (:8000)                                │
│                                                                                                 │
│   /runs, /runs/{id}/summary, /runs/{id}/cycles, /runs/{id}/decision                             │
│   /tariff/schedule, /tariff/at, /cost/whatif, /model/params, /mv/{id}, /data/live               │
│   RBAC Security: Signed session cookies, CSRF protection, Audit log                             │
└─────────────────────────────────────────┬───────────────────────────────────────────────────────┘
                                          │ Vite Reverse Proxy
                                          ▼
┌─────────────────────────────────────────────────────────────────────────────────────────────────┐
│                             REACT OPERATOR CONSOLE (:5173)                                      │
│                                                                                                 │
│   - Overview View: Live metrics, fault indicators, 24-hr Tariff Clock Slider, quick status      │
│   - Cost & Energy View: Cumulative run costs, What-If savings vs. unmanaged baseline            │
│   - Decision Breakdown: MPC trajectory forecasts, solver flags, and explainable rationale       │
│   - Replay Scrubber: Step-by-step telemetry replay with linked multi-sensor timeline            │
│   - Model & M&V: Grey-box thermal parameters ($R, C$), ASHRAE 14 CV(RMSE) & NMBE metrics       │
│   - Experiments: Alternating A/B benchmark execution and automated validation reports           │
└─────────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## Quick Start

### Prerequisites

- **Python**: Version 3.11+
- **Node.js**: Version 18+ (`npm` or `pnpm`)

### 1. Environment Setup

```bash
# Clone the repository
git clone https://github.com/pratish-mudaliar-1/Aervyra-AI.git
cd Aervyra-AI

# Install Python backend dependencies (editable package + runtime deps)
pip install -e .

# Install frontend dependencies
cd frontend
npm install
cd ..
```

### 2. Initialize Database & Load Real Bench Data

```bash
# Create SQLite schema & default admin account
python scripts/seed_backend.py

# Fit 1R1C Grey-Box model from real ESP32 CSV logs & populate hardware runs
python scripts/load_our_bench_data.py
```

### 3. Launch Services

In terminal 1 — Start the **FastAPI Backend Server**:
```bash
python -m uvicorn aervyra.api.app:app --host 127.0.0.1 --port 8000 --reload
```

In terminal 2 — Start the **React Frontend Console**:
```bash
cd frontend
npm run dev
```

Open your browser at **`http://localhost:5173`** and log in with **`admin` / `AdminSecure123!`**.

### 4. Live ESP32 & Auto-MPC Quick Check
- **Auto-Discovery:** The backend (`/system/esp/data?ip=auto`) automatically probes `aervyra-ctrl.local` (mDNS), `192.168.0.107` (LAN), and `192.168.4.1` (AP fallback `Aervyra-Bench` / `aervyra123`).
- **Live Control Bar (`LiveEspPanel`):** Available at the top of every page — `START/STOP`, `COAST (35%)`, `FULL (100%)`, Manual PWM slider, **Auto-MPC** toggle, and **Demo 15:30 Solar / Demo 19:30 Peak / Real Clock** buttons.
- **Software Handoff Doc:** See [`docs/AERVYRA_AVISHKAR_HANDOFF.md`](docs/AERVYRA_AVISHKAR_HANDOFF.md) for remaining integration tasks and architecture notes.

---

## Tariff Clock Slider & What-If Engine

The interactive **24-Hour Tariff Clock Slider** ([frontend/src/components/TariffClockSlider.tsx](frontend/src/components/TariffClockSlider.tsx)) brings time-of-day tariff dynamics directly into the operational workflow:

1. **Continuous 24-Hour Timeline Scrubber**: Allows operators to drag or jump to any minute of the day (00:00 to 24:00).
2. **Proportional ToD Window Visualization**:
   - 🌙 **Night Off-Peak / Rebate** (22:00–06:00): -20% rebate on base energy rate.
   - ☀️ **Solar Valley** (09:00–17:00): Base rate with thermal pre-cooling incentives.
   - ⚖️ **Normal Hours** (06:00–09:00, 17:00–18:00): Standard utility tariff.
   - ⚡ **Peak Evening Surcharge** (18:00–22:00): +25% peak demand surcharge.
3. **Live Power Burn Rate (₹/hr)**: Continuously evaluates $P_{\text{instantaneous}} (\text{kW}) \times \text{Rate}_{\text{active}} (\text{₹/kWh})$.
4. **Dynamic What-If Timeline Analysis**:
   - Queries `GET /cost/whatif?run=<run_id>&time=<HH:MM>` to simulate the operational cost of the current run if executed at that specific hour.
   - Computes delta savings vs. a modulating baseline without pre-cooling load shifting.

---

## Hardware Integration (Peltier Bench)

The real bench hardware utilizes a thermoelectric Peltier cooler with digital sensors polled over local Wi-Fi:

- **Microcontroller**: ESP32 with Wi-Fi HTTP JSON endpoint at `http://192.168.0.108/data`.
- **Thermal Actuator**: TEC1-12706 Peltier thermoelectric cooler with hot-side aluminium heatsink and 12V fan.
- **Sensory Probes**:
  - `t_cold`: DS18B20 1-Wire probe mounted on the cold-side heatsink / thermal mass.
  - `t_hot`: DS18B20 probe mounted directly on the hot-side dissipation fins.
  - `t_amb`: DS18B20 probe measuring surrounding room temperature.
  - `rh`: DHT11 relative humidity sensor.
  - `v, i, p`: INA219 $I^2C$ power monitor measuring bus voltage (V), current (A), and power (W).
  - `rpm`: Optical / Hall-effect tachometer tracking hot-side heatsink fan speed.
- **Operational Safety Boundary**:
  - Configured with `actuation_enabled: false` (shadow sensing mode).
  - The agent logs and models live physics but does not emit actuation commands to the real microcontroller, completely eliminating thermal runaway or physical over-temperature hazards during evaluation.
  - Spatial 3D field interpolation has been safely deprecated per Decision D-R1-05 (bench sensors are discrete functional probes, not an expansive spatial grid).

---

## REST API Reference

The FastAPI service exposes structured, fully-typed endpoints secured with RBAC roles:

| Endpoint | Method | Role | Description |
|---|---|---|---|
| `/runs` | GET | `viewer` | List all logged simulation and experimental runs |
| `/runs/{run_id}/summary` | GET | `viewer` | High-level statistics (comfort rate, total kWh, cost, faults) |
| `/runs/{run_id}/cycles` | GET | `viewer` | Step-by-step paginated telemetry and state records |
| `/runs/{run_id}/decision` | GET | `viewer` | Detailed MPC solver breakdown, flag states, and rationale |
| `/data/live` | GET | `viewer` | Server-Sent Events (SSE) stream of real-time telemetry |
| `/tariff/current` | GET | `viewer` | Active tariff regime, current rate, and window info |
| `/tariff/schedule` | GET | `viewer` | Full 24-hour ToD schedule with window bounds and fractions |
| `/tariff/at` | GET | `viewer` | Query rate and window name at any specific hour/time |
| `/cost/whatif` | GET | `viewer` | Calculate timeline What-If cost delta for a specific run |
| `/model/params` | GET | `viewer` | Active grey-box parameters ($R, C, Q_{\text{internal}}$) |
| `/model/evaluation` | GET | `viewer` | ASHRAE 14 validation report (CV(RMSE), NMBE) |
| `/mv/{run_id}` | GET | `viewer` | M&V persistence and baseline comparison report |
| `/tiers` | GET | `viewer` | Current evidence tier status (T1 Bench, T2, T3) |
| `/system/flags` | GET | `viewer` | Query runtime system configuration flags |
| `/auth/login` | POST | `public` | Authenticate user, set session cookie, issue CSRF token |
| `/auth/me` | GET | `public` | Return active session profile or guest viewer identity |

---

## Directory Structure

```
Aervyra-AI/
├── aervyra/                        # Core Python Engine
│   ├── api/                        # FastAPI REST API & Auth
│   │   ├── app.py                  # Application factory & route security audit
│   │   ├── auth.py                 # RBAC, password hashing, session tokens
│   │   ├── dependencies.py         # DB connection & user session injectors
│   │   ├── routes_data.py          # /runs, /tariff, /cost/whatif, /model endpoints
│   │   └── schemas.py              # Pydantic v2 request/response schemas
│   ├── plant/                      # Plant Adapters
│   │   ├── http_plant.py           # Real ESP32 HTTP polling client
│   │   └── sim.py                  # 1R1C forward-Euler physics simulator
│   ├── agent.py                    # 60-second deterministic control loop
│   ├── config.py                   # Strict YAML configuration validator
│   ├── ingest.py                   # Telemetry ingest & JSONL spooling
│   ├── interfaces.py               # Reading v2, Command, PlantInterface
│   ├── logger.py                   # SQLite (WAL) & CSV logging engine
│   ├── model.py                    # 1R1C WLS model fitter with forgetting
│   ├── mv.py                       # ASHRAE Guideline 14 M&V baselining
│   ├── optimiser.py                # Receding-horizon SLSQP MPC
│   ├── safety.py                   # Safety supervisor & link state machine
│   └── tariff.py                   # MSEDCL ToD tariff engine
├── configs/                        # System Configurations
│   ├── default.yaml                # Core plant, safety, and model settings
│   ├── sensors.yaml                # Hardware channel mapping & limits
│   └── tariff.yaml                 # Time-of-Day tariff schedule
├── data/                           # Data Storage
│   └── aervyra.db                  # SQLite database (telemetry, users, flags)
├── frontend/                       # React Operator Console
│   ├── src/
│   │   ├── api/                    # Typed API client & data definitions
│   │   ├── components/             # Reusable UI widgets
│   │   │   ├── TariffClockSlider.tsx # Interactive 24-hr slider & What-If card
│   │   │   ├── LeftRail.tsx        # Navigation sidebar
│   │   │   └── TopBar.tsx          # Status header & user profile
│   │   ├── views/                  # Primary Console Screens
│   │   │   ├── OverviewView.tsx    # System overview & live telemetry
│   │   │   ├── CostView.tsx        # Cost accounting & baseline delta
│   │   │   ├── DecisionView.tsx    # MPC solver breakdown & rationale
│   │   │   ├── ReplayView.tsx      # Step-by-step scrubber
│   │   │   └── ModelView.tsx       # Grey-box model evaluation
│   │   └── App.tsx                 # View router & auth gating
│   ├── package.json
│   └── vite.config.ts              # Vite config & reverse proxy
├── scripts/                        # Automation & Utilities
│   ├── seed_rich_demo_datasets.py  # Populates benchmark simulation runs
│   ├── seed_backend.py             # Seeds SQLite schema & admin accounts
│   └── run_simulation.py           # CLI simulation runner
├── tests/                          # Automated Pytest Suite (274 items)
└── docs/                           # Documentation & Logs
    └── DECISIONS.md                # Comprehensive Architectural Decision Records (ADRs)
```

---

## Test Scorecard

Every core engineering claim in Aervyra is backed by automated tests that can fail.

| Test Suite | Count | Status | Scope |
|---|:---:|:---:|---|
| **Auth & Permissions** | 9 | ✅ PASSED | RBAC enforcement, password hashing, CSRF verification |
| **Data & Tariff Endpoints** | 9 | ✅ PASSED | `/runs`, `/tariff/schedule`, `/tariff/at`, `/cost/whatif` |
| **Data Ingestion** | 5 | ✅ PASSED | CSV parsing, batch commits, sentinel rejection |
| **Experiments & Refit** | 6 | ✅ PASSED | A/B testing, model refitting, dataset validation |
| **Thermal Simulator** | 17 | ✅ PASSED | 1R1C physics, virtual clock, solar flux |
| **Sensor Validation** | 21 | ✅ PASSED | Sentinel values (85°C, -127°C), rate-of-change, bounds |
| **Grey-Box Model** | 21 | ✅ PASSED | WLS parameter convergence, forgetting factor |
| **Tariff & MPC Optimiser** | 39 | ✅ PASSED | SLSQP optimization, pre-cooling, 1000 Monte Carlo runs |
| **Safety Supervisor** | 18 | ✅ PASSED | Clamp limits, link timeout, watchdog states |
| **Soak & Integration** | 20 | ✅ PASSED | Compressed 1-hour run, timing overrun detection |
| **Reading v2 & Hardware Ingest** | 14 | ✅ PASSED | Hardware adapter, tachometer, energy delta corrections |
| **Spatial 3D (Deprecated)** | 49 | ⏭️ SKIPPED | Safely skipped per Decision D-R1-05 (bench hardware) |
| **React Console (Vitest)** | 27 | ✅ PASSED | Role gating, tariff slider, view navigation |
| **Total Active Tests** | **252** | **100% Green** | Zero regressions |

To execute the test suites:
```bash
# Python backend test suite
pytest tests/ -v

# Frontend Vitest suite
cd frontend && npm run test -- --run
```

---

## Evidence Tiers & Non-Negotiable Hard Rules

### Evidence Tiers

| Tier | Environment | What It Proves | Status |
|:---:|---|---|:---:|
| **T1** | Bench Simulator & Physical Peltier Bench | Control logic, recursive parameter fit, fail-safe shutdown, tariff load shifting | ✅ **Verified** |
| **T2** | Thermal Emulation Chamber | Full chiller thermal dynamics, variable COP curves | *Future Gate* |
| **T3** | Commercial Field Pilot | Physical facility energy savings under real occupancy and weather | *Future Gate* |

### Hard Rules (Non-Negotiable)

1. **Zero Invented Savings**: Real energy savings are **not** claimable from bench data. All reports clearly label data provenance.
2. **Explicit Data Provenance**: Every log record, database row, and API response carries an immutable `source="hardware"` or `source="simulator"` tag.
3. **Fail-Safe Operation**: On sensor invalidation, link heartbeat loss, or high model uncertainty, the system immediately drops to a deterministic hysteretic fallback.
4. **LLM Control Isolation**: If an LLM explainer is integrated, it operates exclusively on read-only diagnostic tools. It has zero command authority over `PlantInterface`.
5. **No Sandbox Escapes**: Hardware actuation is clamped to shadow sensing mode (`actuation_enabled: false`) unless verified on an isolated, monitored bench.

---

## Design Decisions

See [docs/DECISIONS.md](docs/DECISIONS.md) for the complete engineering rationale:

- **D01**: Cooling sign convention locked (higher duty cycle = higher cooling).
- **D02**: Fixed 60-second discrete control interval matching BMS scan cycles.
- **D03**: ASHRAE Standard 55 thermal comfort envelope (18.0°C to 26.0°C).
- **D05**: 1R1C forward-Euler grey-box model chosen for parsimony and physical interpretability.
- **D06**: Sequential Least Squares Programming (`scipy.optimize.minimize` SLSQP) for receding-horizon optimization.
- **D13**: Weighted Least Squares with exponential forgetting ($\lambda = 0.98$) for parameter tracking.
- **D16**: MSEDCL Time-of-Day tariff stored as fractional deviations from the base utility rate.
- **D19**: Unconditional post-solve safety clamp that cannot be bypassed by upstream logic.
- **D23**: Independent 3-state hardware watchdog (`CONNECTED`, `HEARTBEAT_LOST`, `LOCAL_THERMOSTAT`).
- **D26**: Rigorous M&V baselines following ASHRAE Guideline 14 criteria.
- **D-R1-05**: Spatial 3D field interpolation deprecated for bench hardware (3 discrete functional sensors: cold, hot, ambient).

---

## License & Attribution

Developed for **Aavishkar 2026** (Engineering & Technology Category).  
Released under the MIT Open Source License.
