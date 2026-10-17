# Aervyra API Permissions & Role-Based Access Control (RBAC)

> [!IMPORTANT]
> **Scope Disclaimer**: This permission matrix protects a prototype demo and experimental test bench. It is **not** an enterprise security review or certified industrial security framework. Real field pilots or live BMS write access require a comprehensive, independent cyber-physical security review.

---

## 1. Role Hierarchy (Deny by Default)

Access control operates on a strict progressive inheritance model:
$$\text{viewer} < \text{operator} < \text{engineer} < \text{admin}$$

- **Public**: Unauthenticated visitors. Permitted only to access login (`/auth/login`) and public CSRF token acquisition (`/auth/csrf`). When `guest_viewer_enabled=True` in config/flags, public requests are treated as `viewer` with `X-Aervyra-Guest: read-only` response headers.
- **viewer**: Read-only access to monitoring dashboards, heatmaps, telemetry playback, M&V reports, and export endpoints.
- **operator**: Inherits **viewer** permissions, plus authorization to request confirmation tokens and start/stop **SIMULATED** experiments. Starting experiments on `source=hardware` is refused with `403 Forbidden` for all roles.
- **engineer**: Inherits **operator** permissions, plus authorization to import sensor datasets, view batch validation reports, deactivate own import batches, and trigger grey-box model re-fits on stored datasets.
- **admin**: Inherits **engineer** permissions, plus authorization to create and manage users, change roles, deactivate any batch, toggle guest viewer and hardware data source flags, and inspect the append-only audit log.

---

## 2. Definitive Route Permission Table

The test suite parses this table to generate exhaustive test matrices, ensuring docs and code never drift.

| Route | Method | Required Role | State Changing | Description |
|:---|:---:|:---:|:---:|:---|
| `/auth/login` | POST | public | yes | Authenticate credentials and establish session |
| `/auth/logout` | POST | viewer | yes | Invalidate active server session |
| `/auth/me` | GET | viewer | no | Current user profile, role, and CSRF token |
| `/auth/csrf` | GET | public | no | Obtain CSRF token for guest/viewer sessions |
| `/users` | GET | admin | no | List user accounts, roles, and lockout status |
| `/users` | POST | admin | yes | Create new user account with specific role |
| `/users/{id}/role` | PUT | admin | yes | Update user role (protects last active admin) |
| `/users/{id}/deactivate` | POST | admin | yes | Deactivate user account (protects last active admin) |
| `/system/flags` | GET | viewer | no | Query system flags (guest viewer, hardware source) |
| `/system/flags/guest` | POST | admin | yes | Toggle unauthenticated guest viewer access |
| `/system/flags/hardware` | POST | admin | yes | Toggle hardware data source access permission |
| `/audit` | GET | admin | no | Query append-only audit log with filters and paging |
| `/health` | GET | viewer | no | Service health check and database read status |
| `/tiers` | GET | viewer | no | Evidence tier definitions (T1, T2, T3) and disclaimers |
| `/tests/last-results` | GET | viewer | no | Latest pytest test scorecard and summary status |
| `/tariff/current` | GET | viewer | no | Active tariff schedule, ToD windows, and rates |
| `/model/params` | GET | viewer | no | Active 1R1C model parameters (R, C, Q_int) |
| `/model/evaluation` | GET | viewer | no | Latest model M&V evaluation against ASHRAE 14 |
| `/model/refit` | POST | engineer | yes | Refit grey-box model on stored dataset; save new version |
| `/mv/{run_id}` | GET | viewer | no | Run M&V summary, CV(RMSE), NMBE, baseline comparisons |
| `/runs` | GET | viewer | no | List distinct recorded runs with step counts and sources |
| `/runs/{id}/summary` | GET | viewer | no | High-level metrics: kWh, peak kW, cost in Rs, violations |
| `/runs/{id}/cycles` | GET | viewer | no | Timeseries steps with mandatory source filter |
| `/runs/{id}/decision/{ts}` | GET | viewer | no | Full MPC optimizer inputs, solver trajectories, clamp states |
| `/runs/{id}/stream` | GET | viewer | no | Server-Sent Events (SSE) live step stream with poll fallback |
| `/experiments/simulated/token` | POST | operator | yes | Issue single-use confirmation token to launch experiment |
| `/experiments/simulated/start` | POST | operator | yes | Start simulated A/B run (403 if source=hardware) |
| `/experiments/{id}/stop` | POST | operator | yes | Halt active simulated experiment |
| `/imports` | POST | engineer | yes | Multipart upload of sensor CSV with validation.py |
| `/imports` | GET | engineer | no | List uploaded sensor batches with status |
| `/imports/{id}/report` | GET | engineer | no | Ingestion report: total, accepted, and rejected rows |
| `/imports/{id}/deactivate` | POST | engineer | yes | Deactivate batch (engineer: own; admin: any) |
| `/heatmap` | GET | viewer | no | Server-computed heatmap matrix with bins and metrics |
| `/heatmap/export` | GET | viewer | no | Export computed heatmap as CSV or PNG with source badge |
| `/spatial/config` | GET | viewer | no | Sensor layout and enclosure geometry |
| `/spatial` | GET | viewer | no | 3D spatial field snapshot at target timestamp |
| `/spatial/series` | GET | viewer | no | Paged spatial time series for replay slider |
| `/spatial/validation` | GET | viewer | no | Leave-one-sensor-out cross-validation metrics |

---

## 3. Strict Security Invariants

1. **Deny by Default & Route Introspection**: Every FastAPI route is annotated with `require_role(...)`. During startup, the application inspects `app.routes` and raises an unrecoverable `RuntimeError` if any route lacks an explicit role declaration.
2. **Zero Actuation Authority**: No route, under any role (including admin), imports `PlantInterface.send()` or sends a `Command`. Physical control exists exclusively within the autonomous agent process supervised by `SafetySupervisor`.
3. **Hardware Actuation Refusal**: Any experiment start request targeting `source=hardware` returns HTTP 403 Forbidden across all roles.
4. **Data Source Separation**: Datasets, batches, and queries for `simulator` and `hardware` are strictly isolated. No endpoint allows merging or querying across sources without explicit discrimination.
