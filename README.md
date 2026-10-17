# Aervyra

> **Tariff-aware grey-box cooling control agent**  
> Aavishkar 2026 — Engineering & Technology

> ⚠️ All results from the simulation phases are produced on a 1R1C bench simulator.  
> Every log row, plot and report carries `source="simulator"` or `"SIMULATED"`.  
> Real energy savings are **NOT** claimable from bench data (see Evidence Tiers below).

---

## What it does

Aervyra is the decision layer ("brain") for a BMS/chiller plant.  
Hardware supplies measurements; the brain does everything in between:

```
read → validate → update grey-box model → forecast inputs →
optimise cost under tariff → safety clamp → send setpoint/PWM →
log and compare vs baseline
```

**Goal:** Lower the *rupee* cost of cooling under Mumbai time-of-day (ToD) tariffs
by shifting cooling in time using the building's thermal mass — without
breaking comfort, minimum run-time, or safety limits.

The controller is **deterministic Python**. An LLM is **not** in the control
path. The differentiators are: transparent grey-box model, verifiable M&V
with stated limits, honest evidence tiers, and a fail-safe local fallback.

---

## Quick Start

### Prerequisites

```bash
Python 3.11+
pip install pydantic pyyaml numpy scipy pytest
```

### 1. Run the simulation demo (no hardware needed)

```bash
cd "c:\Users\Pratish\Documents\Aervyra AI"
python scripts/run_simulation.py --steps 120
```

This generates demo config files automatically, runs 2 hours of simulated cooling,
and writes a sanity report to `data/reports/latest.txt`.

### 2. Run all tests

```bash
pytest tests/ -v
```

Expected: **173 passed**, 0 failed.

### 3. Fill config for a real run (REQUIRED before hardware use)

1. Open [`configs/default.yaml`](configs/default.yaml)
2. Fill `ina226.shunt_ohm` (measure your shunt with a multimeter)
3. Fill `model.r_min`, `r_max`, `c_min`, `c_max` from your box size
4. Open [`configs/tariff.yaml`](configs/tariff.yaml)
5. Download the current MSEDCL order from https://www.mahadiscom.in/tariff-order/
6. Fill every `TODO` field

> The agent **refuses to start** until all `TODO` fields are filled.

---

## Architecture

```
                        ┌────────────────────────────────────┐
                        │          aervyra/agent.py           │
                        │  60-second loop, run_id,            │
                        │  AgentHealth state machine          │
                        └──────────────┬─────────────────────┘
                                       │
          ┌────────────────────────────┼──────────────────────────┐
          │                            │                          │
          ▼                            ▼                          ▼
 ┌────────────────┐          ┌──────────────────┐      ┌──────────────────┐
 │ validation.py  │          │   model.py        │      │   tariff.py      │
 │ reject 85.0,   │          │   1R1C grey-box   │      │  price_at(ts)    │
 │ -127, NaN,     │          │   WLS + forgetting│      │  horizon_prices  │
 │ out-of-range,  │          │   ModelFitter     │      │  flat_mode       │
 │ stale seq/ts   │          │   model_untrusted │      │  ToD windows     │
 └───────┬────────┘          └────────┬─────────┘      └────────┬─────────┘
         │                            │                          │
         └────────────────────────────┼──────────────────────────┘
                                      │
                         ┌────────────▼────────────┐
                         │     optimiser.py         │
                         │  receding-horizon SLSQP  │
                         │  comfort + ramp + safety │
                         │  fallback when untrusted │
                         └────────────┬─────────────┘
                                      │  u_opt → safety clamp
                         ┌────────────▼──────────────┐
                         │    interfaces.py            │
                         │    PlantInterface           │
                         └────────┬──────────┬────────┘
                                  │          │
                 ┌────────────────┘          └──────────────┐
                 ▼                                           ▼
        ┌────────────────┐                     ┌─────────────────────┐
        │ plant/sim.py   │                     │ plant/serial_plant   │
        │ 1R1C SIMULATED │                     │ ESP32 real hardware  │
        │ source=sim     │                     │ source=hardware      │
        └────────────────┘                     └─────────────────────┘

        ┌────────────────────────────────────────────────────────────┐
        │                     logger.py                              │
        │  SQLite (WAL) + CSV: reading, validity, model, u_opt,      │
        │  cost_rs, fallback, safety_clamp, source per step          │
        └────────────────────────────────────────────────────────────┘
```

---

## Directory Structure

```
aervyra/
  __init__.py
  interfaces.py     Reading, Command, Ack, PlantInterface (abstract base)
  config.py         Pydantic-validated YAML loader (strict: TODO → error)
  tariff.py         MSEDCL ToD tariff engine; TariffNotReady on TODO fields
  validation.py     Sensor validation: sentinels, range, stale/future ts, seq
  model.py          1R1C grey-box model fitter (WLS, forgetting, MV&V flags)
  optimiser.py      Receding-horizon MPC via scipy SLSQP; fallback controller
  safety.py         Safety supervisor & link state machine; time-to-safe-state
  agent.py          Fixed-period control loop; AgentHealth state machine
  logger.py         SQLite (WAL) + CSV logger; write_sanity_report()
  mv.py             ASHRAE Guideline 14 M&V engine; persistence & linear baselines
  experiments/
    runner.py       Alternating A/B experiment runner; fair comparison & reports
  llm/
    base.py         Provider-agnostic interface & prompt-injection defense
    tools.py        Read-only diagnostic tools (tariff, summary, decisions)
    ollama.py       Local open model provider (zero cost, offline tolerant)
    cloud.py        Free-tier cloud provider adapter (env-var API key, 429 backoff)
    explainer.py    Conversational explainer with honesty labeling
  plant/
    sim.py          1R1C thermal simulator; source=SIMULATOR on every Reading
    serial_plant.py Serial ESP32 adapter (Phase 10, future)
configs/
  default.yaml      Main config (fill TODO fields before real use)
  tariff.yaml       Tariff config (fill from MSEDCL licensee order)
docs/
  DECISIONS.md      Full design decision log (D01–D27)
scripts/
  run_simulation.py End-to-end simulation demo; writes report with SIMULATED label
tests/
  test_phase1_import.py   Phase 1 gate (20 tests)
  test_phase2_simulator.py Phase 2 simulator gate (17 tests)
  test_phase2_validation.py Phase 2 validator gate (21 tests)
  test_phase3_model.py     Phase 3 model gate (21 tests)
  test_phase4_tariff.py    Phase 4 tariff gate (15 tests)
  test_phase4_optimiser.py Phase 4 optimiser gate (24 tests)
  test_phase5_integration.py Phase 5 integration gate (15 tests)
  test_phase6_safety.py    Phase 6 safety gate (18 tests)
  test_phase7_integration.py Phase 7 soak & integration gate (5 tests)
  test_phase8_experiments.py Phase 8 experiments & M&V gate (9 tests)
  test_phase9_llm.py       Phase 9 LLM explainer & security gate (8 tests)
data/
  aervyra.db        SQLite log (created at first run)
  csv/              Per-run CSV logs
  reports/          Sanity reports (contain SIMULATED label)
README.md
```

---

## Test Scorecard

| Phase | Tests | Key modules |
|-------|-------|-------------|
| 1 – Scaffold | 20 | interfaces, config, tariff scaffold, safety import |
| 2 – Simulator + Validator | 38 | plant/sim.py, validation.py |
| 3 – Grey-box model | 21 | model.py, MV&V |
| 4 – Tariff + MPC | 39 | tariff.py, optimiser.py (flat-tariff, ToD pre-cool, 1000 scenarios) |
| 5 – Agent + Logger | 15 | agent.py, logger.py |
| 6 – Safety Supervisor | 18 | safety.py, link state machine, time-to-safe-state |
| 7 – Soak & Integration | 5 | agent.py, logger.py (1-hr compressed soak, overrun, safe shutdown) |
| 8 – Experiments & M&V | 9 | experiments/runner.py, mv.py (A/B testing, ASHRAE acceptance, ToD savings) |
| 9 – Read-Only LLM Layer | 8 | llm/explainer.py, llm/tools.py (injection defense, offline mode) |
| 10 – Serial + ESP32 Firmware | 13 | plant/serial_plant.py, plant/loopback.py, firmware/ (CRC32, watchdog) |
| 11 – Hardware Bring-Up Protocol | 10 | bringup.py, scripts/bringup.py (5-stage verification, exit criteria) |
| 12 – BMS Read-Only Stub | 8 | plant/bms_plant.py (CSV replay, REST polling, advisory logging) |
| **Total** | **204** | **all green** |

Run: `pytest tests/ -v` → expected 204 passed, 0 failed.

---

## Evidence Tiers

| Tier | What it proves | Status |
|------|----------------|--------|
| **T1 Bench sim** | Control logic, model fit, fault behaviour | ✅ Complete (Phase 9) |
| **T2 Emulation** | Chiller thermal model, COP curves | Planned |
| **T3 Field pilot** | Real energy savings, humidity, occupancy | Planned |

**No savings claim is made beyond the tier that produced it.**
Chiller efficiency, humidity effects and real kWh savings are **not claimable
from T1 bench simulation data**.

---

## Design Decisions

See [`docs/DECISIONS.md`](docs/DECISIONS.md) for the full log.  
Key decisions for judges:

| Code | Decision | Rationale |
|------|----------|-----------|
| D01 | Heater ON = cooling analogue; higher duty = more cooling | Sign convention locked Q1 |
| D02 | Control period = 60 s | BMS scan rate, locked Q2 |
| D03 | Comfort band = 18–26 °C | ASHRAE 55 standard office, locked Q3 |
| D05 | 1R1C forward-Euler model; upgrade to 2R2C only if data justifies | Parsimony |
| D06 | Optimiser = scipy SLSQP | Handles nonlinear ODE constraints; zero extra dependency |
| D13 | WLS with exponential forgetting (λ = 0.98) | Faster tracking of time-varying R,C |
| D16 | MSEDCL ToD stored as fractional deviation from base rate | Matches licensee order format |
| D17 | MPC objective = Σ price_k × P_max × u_k × dt | Physically meaningful ₹ cost |
| D18 | Fallback: T>T_high→full cooling; T<T_low→off; else→hold | Hysteresis avoids chattering |
| D19 | Unconditional post-solve safety clamp | Cannot be bypassed by code path changes |
| D20 | Every DB row tagged source; SIMULATED in every report | Non-negotiable honesty rule |
| D21 | Virtual clock in simulator | Timestamps advance dt/step for correct validation |
| D22 | Flat-tariff sanity guarantee & ToD load-shifting test | Prevents negative savings claims; proves pre-cooling |
| D23 | Independent Safety Supervisor & Link State Machine | Hardware-independent safety bounds & 3-state watchdog |
| D24 | Overrun detection, graceful shutdown & 1-hour soak | Real-time deadline monitoring & zero-power exit state |
| D25 | A/B Experiment Protocol, Modulating Baseline & Fair Adjustment | Fair comparison with identical initial states & thermal correction |
| D26 | M&V Baselines (Persistence & Linear) & ASHRAE 14 Acceptance | Strict time-ordered evaluation & engineering standard limits |
| D27 | Optional Read-Only LLM Layer & Prompt-Injection Immunity | Zero control path access, 6 read-only tools, honesty banners |

---

## Hard Rules (non-negotiable)

1. **NO FAKE RESULTS.** Simulated data carries `source="simulator"` in every
   log row and `"SIMULATED"` in every report and plot header.
2. **No silent fallbacks.** Invalid sensor or lost link → log the reason and
   enter the defined safe state.
3. **Every module ships with pytest tests that can genuinely fail.**
4. **The LLM (if used) never touches PlantInterface.**
5. **Pass criteria are written in config BEFORE evaluation.**

---

## Filling `configs/tariff.yaml`

Download the latest MSEDCL tariff order (LT-II Commercial category):  
https://www.mahadiscom.in/tariff-order/

Then fill the file as follows:

```yaml
version: "2024-04-01"           # version string from the order date
effective_date: "2024-04-01"    # when the order takes effect
source_url: "<paste URL>"
licensee: "MSEDCL"
energy_charge_rs_per_kwh: 8.50  # base energy charge per kWh
tod_windows:
  - name: "off_peak"
    start_h: 0
    end_h: 9
    tod_fraction: -0.20         # -20% rebate from base rate
  - name: "solar"
    start_h: 9
    end_h: 17
    tod_fraction: 0.0
  - name: "evening_peak"
    start_h: 17
    end_h: 24
    tod_fraction: 0.25          # +25% surcharge
peak_demand_charge_rs_per_kva_month: 200.0
flat_mode: false
time_compression_factor: 1.0
```

The agent raises `TariffNotReady` until every `TODO` is replaced.

---

*Last updated: Phase 9 — 173/173 tests passing*

