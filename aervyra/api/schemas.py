"""
aervyra/api/schemas.py
----------------------
Pydantic data schemas for backend API requests and responses.
"""

from __future__ import annotations

from typing import Any, Optional
from pydantic import BaseModel, Field

from aervyra.api.auth import Role


# ---------------------------------------------------------------------------
# Auth Schemas
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1)


class LoginResponse(BaseModel):
    user_id: int
    username: str
    role: str
    csrf_token: str
    session_token: str


class CsrfResponse(BaseModel):
    csrf_token: str


class UserProfileResponse(BaseModel):
    user_id: Optional[int]
    username: str
    role: str
    is_active: bool
    is_guest: bool
    csrf_token: Optional[str] = None


# ---------------------------------------------------------------------------
# User Administration Schemas
# ---------------------------------------------------------------------------


class UserCreateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8)
    role: Role = Field(Role.VIEWER)


class UserResponse(BaseModel):
    id: int
    username: str
    role: str
    is_active: bool
    created_at: str
    last_login: Optional[str] = None
    is_locked: bool = False


class RoleUpdateRequest(BaseModel):
    role: Role


class PasswordResetRequest(BaseModel):
    new_password: str = Field(..., min_length=8)


# ---------------------------------------------------------------------------
# System Flags & Generic Messages
# ---------------------------------------------------------------------------


class FlagUpdateRequest(BaseModel):
    enabled: bool


class SystemFlagsResponse(BaseModel):
    guest_viewer_enabled: bool
    hardware_source_enabled: bool


class MessageResponse(BaseModel):
    message: str
    details: Optional[dict[str, Any]] = None


# ---------------------------------------------------------------------------
# Gate B2 Data & Audit Schemas
# ---------------------------------------------------------------------------


class AuditLogEntry(BaseModel):
    id: int
    ts: str
    user_id: Optional[int] = None
    username: str
    role: str
    action: str
    target: str
    details: Optional[dict[str, Any]] = None
    source_context: str
    ip: Optional[str] = None
    success: bool


class AuditLogResponse(BaseModel):

    total: int
    limit: int
    offset: int
    items: list[AuditLogEntry]


class HealthResponse(BaseModel):
    status: str
    uptime_seconds: float
    db_status: str
    mode: str
    guest_mode: bool
    timestamp: str


class RunListItem(BaseModel):
    run_id: str
    source: str
    start_ts: Optional[str] = None
    end_ts: Optional[str] = None
    step_count: int
    avg_temp_c: Optional[float] = None
    total_energy_kwh: Optional[float] = None
    total_cost_rs: Optional[float] = None


class RunSummaryResponse(BaseModel):
    run_id: str
    source: str
    step_count: int
    start_ts: Optional[str] = None
    end_ts: Optional[str] = None
    avg_temp_c: Optional[float] = None
    min_temp_c: Optional[float] = None
    max_temp_c: Optional[float] = None
    comfort_band_min: float
    comfort_band_max: float
    comfort_violation_steps: int
    comfort_violation_rate_pct: float
    total_energy_kwh: float
    total_cost_rs: float
    fallback_count: int
    safety_clamp_count: int
    sensor_fault_count: int


class StepCycleItem(BaseModel):
    step_id: int
    ts: str
    source: str
    temp_c: Optional[float] = None
    humidity_pct: Optional[float] = None
    bus_v: Optional[float] = None
    current_a: Optional[float] = None
    power_w: Optional[float] = None
    u_opt: float
    cost_rs: Optional[float] = None
    fallback: bool
    safety_clamp: bool
    sensor_fault: bool
    model_ready: bool


class RunCyclesResponse(BaseModel):
    run_id: str
    total: int
    limit: int
    offset: int
    items: list[StepCycleItem]


class DecisionResponse(BaseModel):
    run_id: str
    step_id: int
    ts: str
    source: str
    temp_c: Optional[float] = None
    u_opt: float
    cost_rs: Optional[float] = None
    flags: dict[str, bool]
    model_metrics: dict[str, Optional[float]]


class ModelParamsResponse(BaseModel):
    run_id: Optional[str] = None
    r_hat: Optional[float] = None
    c_hat: Optional[float] = None
    q_int_hat: Optional[float] = None
    cv_rmse_pct: Optional[float] = None
    nmbe_pct: Optional[float] = None
    rmse_c: Optional[float] = None
    model_ready: bool
    model_untrusted: bool
    updated_at: Optional[str] = None


class ModelEvaluationResponse(BaseModel):
    cv_rmse_pct: Optional[float] = None
    nmbe_pct: Optional[float] = None
    rmse_c: Optional[float] = None
    cv_rmse_threshold_pct: float
    nmbe_threshold_pct: float
    accepted_ashrae: bool
    sample_size: int
    reasons: list[str]


class TariffCurrentResponse(BaseModel):
    configured: bool
    mode: str
    licensee: Optional[str] = None
    version: Optional[str] = None
    effective_date: Optional[str] = None
    base_energy_charge_rs_per_kwh: Optional[float] = None
    windows: list[dict[str, Any]] = []
    hourly_prices_sample: list[dict[str, Any]] = []
    message: Optional[str] = None


class CostWhatIfResponse(BaseModel):
    run_id: str
    target_time: str
    source: str
    label: str = "WHAT-IF"
    energy_kwh: float
    peak_kw: float
    tariff_rate_rs_per_kwh: float
    window_name: str
    whatif_cost_rs: float
    baseline_cost_rs: float
    delta_rs: float


class TariffScheduleResponse(BaseModel):
    licensee: str
    version: str
    effective_date: str
    order_number: Optional[str] = None
    source_url: Optional[str] = None
    season: str = "general"
    windows: list[dict[str, Any]] = []
    base_rate_rs_per_kwh: Optional[float] = None


class TariffAtResponse(BaseModel):
    time: str
    clock_mode: str
    window_name: str
    rate_rs_per_kwh: float
    fraction: float
    season: str
    version: str


class MvResponse(BaseModel):
    run_id: str
    evaluated: bool
    metrics: Optional[dict[str, Any]] = None
    message: Optional[str] = None


class TierInfo(BaseModel):
    name: str
    level: int
    description: str
    status: str
    safety_isolation: str


class TiersResponse(BaseModel):
    tiers: list[TierInfo]


class TestLastResultsResponse(BaseModel):
    status: str
    passed: Optional[int] = None
    failed: Optional[int] = None
    total: Optional[int] = None
    last_run_ts: Optional[str] = None
    message: Optional[str] = None


# ---------------------------------------------------------------------------
# Gate B3 Experiment & Model Refit Schemas
# ---------------------------------------------------------------------------


class ExperimentTokenResponse(BaseModel):
    token: str
    expires_at: str
    mode: str = "simulated"


class ExperimentStartRequest(BaseModel):
    token: str
    source: str = "simulator"
    steps: int = Field(50, ge=1, le=1000)
    ambient_temp_c: float = 32.0


class ExperimentStartResponse(BaseModel):
    experiment_id: str
    status: str
    source: str
    steps: int
    started_at: str


class ExperimentStopResponse(BaseModel):
    experiment_id: str
    status: str
    stopped_at: str
    message: str


class ModelRefitRequest(BaseModel):
    dataset_id: Optional[str] = Field(None, description="Run ID or batch ID to fit on")
    run_id: Optional[str] = Field(None, description="Alternative alias for dataset_id")
    source: str = Field("simulator", description="simulator or hardware")

    @property
    def target_dataset_id(self) -> str:
        val = self.dataset_id or self.run_id
        if not val:
            raise ValueError("Must specify 'dataset_id' or 'run_id'")
        return val


class ModelRefitResponse(BaseModel):
    version_id: str
    created_at: str
    dataset_id: str
    r_hat: float
    c_hat: float
    q_int_hat: float
    cv_rmse_pct: float
    nmbe_pct: float
    rmse_c: float
    accepted_ashrae: bool
    is_active: bool


# ---------------------------------------------------------------------------
# Gate B4 Data Import Schemas
# ---------------------------------------------------------------------------


class ImportBatchResponse(BaseModel):
    batch_id: str
    uploader: str
    uploaded_at: str
    file_name: str
    file_sha256: str
    total_rows: int
    accepted_rows: int
    rejected_rows: int
    source: str
    is_active: bool


class RejectedRowItem(BaseModel):
    row_index: int
    raw_csv_line: str
    rejection_reasons: list[str]


class ImportReportResponse(BaseModel):
    batch_id: str
    file_name: str
    source: str
    total_rows: int
    accepted_rows: int
    rejected_rows: int
    rejection_rate_pct: float
    is_active: bool
    rejected_samples: list[RejectedRowItem]


# ---------------------------------------------------------------------------
# Gate B5 Heatmap Schemas
# ---------------------------------------------------------------------------


class HeatmapResponse(BaseModel):
    metric: str
    source: str
    run_id: Optional[str] = None
    time_bins: list[str]
    temp_bins: list[str]
    matrix: list[list[float]]
    min_value: float
    max_value: float
    sample_count: int




