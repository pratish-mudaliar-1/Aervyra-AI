# Aervyra REST API Documentation

Aervyra provides a read-mostly FastAPI backend serving logged telemetry, thermal grey-box model states, audit logs, validated sensor data import, and server-side spatial-temporal heatmap generation.

---

## 1. Core Architecture & Security Invariants

### 1.1 The Zero-Actuation Hard Invariant
- **The API can NEVER actuate physical hardware or send a `Command` through `PlantInterface`**, for any role (including `admin`).
- Any API request attempting physical actuation (e.g., `source="hardware"`) is unconditionally rejected with `403 Forbidden` and logged as a security alert.
- Simulation runs are executed in detached background worker threads (`aervyra/experiments/worker.py`), keeping the API service entirely decoupled from plant control loops.
- Active agent telemetry is accessed read-only (`mode=ro` in SQLite) to guarantee zero lock contention or database corruption.

### 1.2 Role-Based Access Control (RBAC) Hierarchy
Permissions operate on a strict **deny-by-default** model:
```
viewer (Tier 1) < operator (Tier 2) < engineer (Tier 3) < admin (Tier 4)
```

| Role | Description |
|---|---|
| **viewer** | Read-only access to telemetry, runs, summaries, SSE stream, model parameters, and heatmaps. |
| **operator** | All viewer privileges plus requesting confirmation tokens and starting/stopping simulated experiments. |
| **engineer** | All operator privileges plus triggering grey-box model refitting, uploading sensor datasets, and deactivating own imports. |
| **admin** | All engineer privileges plus user management, role modification, guest mode toggles, audit log inspection, and system-wide batch deactivations. |

### 1.3 Authentication & Session Security
- **Passwords**: Hashed with Argon2id (`argon2-cffi`), requiring $\ge 10$ characters (or $\ge 14$ characters for `admin`).
- **Sessions**: Signed session cookies (`aervyra_session`) via `itsdangerous`, configured with `HttpOnly`, `SameSite=Lax`, and `Secure` (in production).
- **CSRF Protection**: All mutating methods (`POST`, `PUT`, `DELETE`) require a valid `X-CSRF-Token` matching the token in the signed session cookie. A dedicated endpoint `GET /auth/csrf` provides tokens for SPAs.
- **Lockout Mechanism**: Exponential lockout after 5 consecutive failed login attempts locks the user account for 15 minutes.
- **Append-Only Audit Log**: Every login, privilege escalation, guest mode change, simulation run, and import event is recorded in `audit_log`, protected by SQLite triggers preventing `UPDATE` and `DELETE`.

### 1.4 Unauthenticated Guest Mode
- Governed by `allow_guest_viewer` in `configs/api.yaml` and dynamic database flag `guest_mode_enabled`.
- When guest mode is active, unauthenticated requests automatically receive `viewer` permissions.
- All guest responses include the HTTP header:
  ```http
  X-Aervyra-Guest: read-only
  ```

---

## 2. Authentication & User Management Endpoints

### `POST /auth/login`
- **Minimum Role**: None (public).
- **Request Body**:
  ```json
  {
    "username": "operator_jane",
    "password": "SecurePassword123!"
  }
  ```
- **Responses**:
  - `200 OK`: Sets `aervyra_session` cookie; returns user profile (`username`, `role`).
  - `401 Unauthorized`: Invalid credentials or account locked.

### `POST /auth/logout`
- **Minimum Role**: `viewer` (Authenticated). Requires CSRF.
- **Response**: `200 OK`: Clears session cookie; invalidates session.

### `GET /auth/me`
- **Minimum Role**: None (returns authenticated user profile or guest status).
- **Response `200 OK`**:
  ```json
  {
    "username": "guest",
    "role": "viewer",
    "is_guest": true
  }
  ```

### `GET /auth/csrf`
- **Minimum Role**: None.
- **Response `200 OK`**:
  ```json
  {
    "csrf_token": "a1b2c3d4e5f6..."
  }
  ```

### `POST /users`
- **Minimum Role**: `admin`. Requires CSRF.
- **Request Body**:
  ```json
  {
    "username": "new_engineer",
    "password": "StrongPassword456!",
    "role": "engineer"
  }
  ```
- **Response**: `201 Created`.

### `PUT /users/{username}/role`
- **Minimum Role**: `admin`. Requires CSRF.
- **Request Body**: `{"role": "operator"}`
- **Constraint**: Cannot demote the last remaining active administrator.
- **Response**: `200 OK`.

### `DELETE /users/{username}/deactivate`
- **Minimum Role**: `admin`. Requires CSRF.
- **Constraint**: Cannot deactivate the last remaining active administrator.
- **Response**: `200 OK`.

---

## 3. System & Audit Endpoints

### `POST /system/guest-mode`
- **Minimum Role**: `admin`. Requires CSRF.
- **Request Body**: `{"enabled": true}`
- **Response**: `200 OK`. Records action in `audit_log`.

### `GET /audit`
- **Minimum Role**: `admin`.
- **Query Parameters**:
  - `user_id` (str, optional)
  - `action` (str, optional)
  - `success` (bool, optional)
  - `from_ts` (ISO-8601 str, optional)
  - `to_ts` (ISO-8601 str, optional)
  - `limit` (int, default 100, max 1000)
  - `offset` (int, default 0)
- **Response `200 OK`**: Returns paginated audit log entries with tamper-proof IDs.

---

## 4. Telemetry & Read-Only Data Endpoints

### `GET /health`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**:
  ```json
  {
    "status": "healthy",
    "uptime_seconds": 3612.4,
    "mode": "simulation",
    "database_connected": true,
    "timestamp": "2026-10-16T12:00:00Z"
  }
  ```

### `GET /runs`
- **Minimum Role**: `viewer`.
- **Query Parameters**: `limit` (int, default 50), `offset` (int, default 0).
- **Response `200 OK`**: List of run records with start/end timestamps and step counts.

### `GET /runs/{id}/summary`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**:
  ```json
  {
    "run_id": "run-001",
    "source": "SIMULATOR",
    "step_count": 1440,
    "duration_hours": 24.0,
    "mean_temp_box": 23.4,
    "min_temp_box": 21.8,
    "max_temp_box": 25.6,
    "comfort_violations": 0,
    "total_energy_kwh": 3.84,
    "total_cost_gbp": 0.96
  }
  ```

### `GET /runs/{id}/cycles`
- **Minimum Role**: `viewer`.
- **Query Parameters**: `limit` (default 500), `offset` (default 0).
- **Response `200 OK`**: Detailed per-step time-series containing sensor readings, actuator state, and electrical telemetry.

### `GET /runs/{id}/decision/{timestamp}`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**: Optimization decision context for a specific step timestamp, including MPC horizon forecast and constraint status.

### `GET /runs/{id}/stream`
- **Minimum Role**: `viewer`.
- **Protocol**: Server-Sent Events (`text/event-stream`).
- **Events**:
  - `step`: Emits real-time step payload `{"ts": ..., "temp_box": ..., "duty": ..., "power_w": ...}`.
  - `end`: Emitted when run stream finishes.

---

## 5. Thermal Grey-Box Model & Control Tiers

### `GET /model/params`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**: Current fitted grey-box 1R1C model parameters ($R$, $C$, $Q_{int}$, $k_{cool}$) and confidence intervals.

### `GET /model/evaluation`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**:
  ```json
  {
    "cv_rmse": 8.42,
    "nmbe": -1.15,
    "ashrae_compliant": true,
    "sample_count": 1440,
    "max_residual": 0.85
  }
  ```
  *(Compliance criteria: CV-RMSE $\le 30.0\%$, $|NMBE| \le 10.0\%$.)*

### `POST /model/refit`
- **Minimum Role**: `engineer`. Requires CSRF.
- **Request Body**:
  ```json
  {
    "run_id": "run-001",
    "initial_R": 0.05,
    "initial_C": 50000.0,
    "initial_Q_int": 5.0
  }
  ```
- **Response `200 OK`**: Returns new fitted parameters, ASHRAE evaluation, and new immutable `version_id`.

### `GET /tariff/current`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**: Current 24-hour tariff schedule and peak windows.

### `GET /tiers`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**: Architectural summary of control tiers:
  - **Tier 1 (Firmware)**: ESP32 hard safety bounds, watchdog, sensor sampling.
  - **Tier 2 (Agent)**: Model-Predictive Control (MPC) optimiser solving grey-box ODE.
  - **Tier 3 (LLM/API)**: Strategy analysis, telemetry serving, zero actuation.

### `GET /tests/last-results`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**: Test suite execution summary and pass/fail counts.

---

## 6. Simulated Experiments Endpoints

### `POST /experiments/simulated/token`
- **Minimum Role**: `operator`.
- **Response `200 OK`**: Single-use cryptographic token with a 5-minute time-to-live.
  ```json
  {
    "token": "tok_9a8b7c6d5e4f3a2b...",
    "expires_at": "2026-10-16T12:05:00Z"
  }
  ```

### `POST /experiments/simulated/start`
- **Minimum Role**: `operator`. Requires CSRF.
- **Request Body**:
  ```json
  {
    "confirmation_token": "tok_9a8b7c6d5e4f3a2b...",
    "duration_minutes": 60,
    "scenario": "peak_shaving"
  }
  ```
- **Constraint**: Consumes the token immediately. Refuses `source="hardware"` with `403 Forbidden`.
- **Response `202 Accepted`**:
  ```json
  {
    "run_id": "sim-20261016-120000",
    "status": "started",
    "source": "SIMULATOR"
  }
  ```

### `POST /experiments/{id}/stop`
- **Minimum Role**: `operator`. Requires CSRF.
- **Response `200 OK`**: Halts active background simulation.

---

## 7. Validated Sensor Data Import Endpoints

### `POST /imports`
- **Minimum Role**: `engineer`. Requires CSRF.
- **Content-Type**: `multipart/form-data`.
- **Form Fields**:
  - `file`: CSV file containing sensor rows.
  - `source`: `"simulator"` or `"hardware"`.
- **Validation**:
  - SHA-256 hash computed and recorded.
  - Line-by-line validation against physical limits (`aervyra.validation.Validator`).
  - Valid rows stored in `import_rows`; rejected rows retained in `rejected_rows`.
- **Response `201 Created`**:
  ```json
  {
    "batch_id": "batch-3c9f28a1",
    "total_rows": 1000,
    "valid_rows": 988,
    "rejected_rows": 12,
    "sha256": "4b9e..."
  }
  ```

### `GET /imports`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**: List of uploaded batches, row counts, and status.

### `GET /imports/{id}/report`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**: Summary of valid vs rejected counts, including line numbers and failure reasons for rejected rows.

### `POST /imports/{id}/deactivate`
- **Minimum Role**: `engineer` (for own batches) or `admin` (for any batch). Requires CSRF.
- **Response `200 OK`**: Marks batch inactive; excludes it from future model refitting.

---

## 8. Heatmap & Matrix Visualization Endpoints

### `GET /heatmap`
- **Minimum Role**: `viewer`.
- **Query Parameters**:
  - `run_id` (str, optional)
  - `time_bins` (int, default 24, range 6–96)
  - `temp_bins` (int, default 10, range 5–30)
  - `start_time` (ISO str, optional)
  - `end_time` (ISO str, optional)
  - `min_temp` (float, default 15.0)
  - `max_temp` (float, default 35.0)
- **Response `200 OK`**:
  ```json
  {
    "matrix": [[0, 2, ...], [5, 12, ...]],
    "time_labels": ["00:00", "01:00", ...],
    "temp_labels": [15.0, 17.0, ...],
    "total_samples": 1440,
    "comfort_band": {"min": 22.0, "max": 26.0}
  }
  ```

### `GET /heatmap/export`
- **Minimum Role**: `viewer`.
- **Query Parameters**: Same as `/heatmap`, plus:
  - `format`: `"csv"` or `"png"`.
- **Responses**:
  - `format=csv`: Returns `text/csv` with descriptive metadata header and 2D matrix data.
  - `format=png`: Returns pure-Python rendered binary `image/png` with thermal colormap and comfort band boundaries.

---

## 9. Spatial (3D Temperature Field) Engine Endpoints

### `GET /spatial/config`
- **Minimum Role**: `viewer`.
- **Response `200 OK`**: Enclosure geometry, sensor 3D coordinates, grid definitions, and interpolation limits.

### `GET /spatial`
- **Minimum Role**: `viewer`.
- **Query Parameters**:
  - `source`: `"simulator"` | `"hardware"` (mandatory)
  - `run_id`: string (mutually exclusive with `batch_id`)
  - `batch_id`: string (mutually exclusive with `run_id`)
  - `ts`: ISO 8601 string (optional)
  - `z_slice`: float (optional horizontal slice height in meters)
- **Response `200 OK`**:
  - Sensors list with positions, sample ages, latest values, and fault reasons.
  - 2D or 3D estimated temperature matrix (cells outside hull or beyond `max_distance_to_sensor_m` are `null`).
  - Distance to nearest sensor per cell.
  - Valid sensor count and `reduced_confidence` flag.
- **Refusal `409 Conflict`**: Returned if fewer than `min_valid_sensors` (3) are available, detailing which sensors are faulted.
- **Audit Logging**: Recorded as `SPATIAL_REFUSAL` on 409/422.

### `GET /spatial/series`
- **Minimum Role**: `viewer`.
- **Query Parameters**:
  - `source`: `"simulator"` | `"hardware"` (mandatory)
  - `run_id` or `batch_id`: string
  - `from_ts`, `to_ts`: ISO 8601 strings (optional)
  - `step_s`: decimation interval in seconds (default 60)
  - `limit`: pagination limit (default 30, max 120)
  - `offset`: pagination offset
  - `z_slice`: float (optional)
- **Response `200 OK`**: Paginated time-series for frontend replay slider.
- **Audit Logging**: Recorded as `SPATIAL_EXPORT` on completion.

### `GET /spatial/validation`
- **Minimum Role**: `viewer`.
- **Query Parameters**:
  - `source`: `"simulator"` | `"hardware"` (mandatory)
  - `run_id` or `batch_id`: string
  - `from_ts`, `to_ts`: ISO 8601 strings (optional)
- **Response `200 OK`**: Leave-one-sensor-out cross-validation (LOOCV) metrics, including per-sensor measured vs estimated temperatures, RMSE, bias, and overall dataset RMSE.
- **Audit Logging**: Recorded as `SPATIAL_EXPORT` on completion.
