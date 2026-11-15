/**
 * frontend/src/api/types.ts
 * -------------------------
 * TypeScript interfaces matching Aervyra backend REST contracts.
 */

export type Role = "viewer" | "operator" | "engineer" | "admin";
export type DataSource = "SIMULATOR" | "HARDWARE";
export type LinkState = "CONNECTED" | "HEARTBEAT_LOST" | "LOCAL_THERMOSTAT";

export interface UserProfile {
  user_id: number | null;
  username: string;
  role: Role;
  is_active: boolean;
  is_guest: boolean;
  csrf_token?: string;
}

export interface HealthResponse {
  status: string;
  uptime_seconds: number;
  mode: string;
  database_connected: boolean;
  timestamp: string;
}

export interface RunRecord {
  run_id: string;
  source: DataSource;
  start_ts: string;
  end_ts: string;
  step_count: number;
}

export interface RunSummary {
  run_id: string;
  source: DataSource;
  step_count: number;
  start_ts?: string | null;
  end_ts?: string | null;
  avg_temp_c?: number | null;
  min_temp_c?: number | null;
  max_temp_c?: number | null;
  comfort_band_min?: number;
  comfort_band_max?: number;
  comfort_violation_steps?: number;
  comfort_violation_rate_pct?: number;
  total_energy_kwh: number;
  total_cost_rs?: number;
  total_cost_gbp?: number;
  fallback_count?: number;
  safety_clamp_count?: number;
  sensor_fault_count?: number;
  duration_hours?: number;
  comfort_violations?: number;
}

export interface CycleItem {
  step_id: number;
  ts: string;
  temp_c: number | null;
  humidity_pct?: number | null;
  bus_v?: number | null;
  current_a?: number | null;
  power_w: number | null;
  all_valid: boolean;
  sensor_fault: boolean;
  duty_cycle: number;
  planned_duty?: number;
  u_opt?: number;
  cost_rs?: number;
  fallback?: boolean;
  safety_clamp?: boolean;
}

export interface DecisionResponse {
  run_id: string;
  step_id: number;
  ts: string;
  source: DataSource;
  temp_c: number | null;
  u_opt: number;
  cost_rs: number | null;
  flags: {
    all_valid: boolean;
    sensor_fault: boolean;
    model_ready: boolean;
    model_untrusted: boolean;
    low_excitation: boolean;
    fallback: boolean;
    safety_clamp: boolean;
    ack_accepted: boolean;
  };
  model_metrics: {
    r_hat: number | null;
    c_hat: number | null;
    q_int_hat: number | null;
    cv_rmse_pct: number | null;
    nmbe_pct: number | null;
    rmse_c: number | null;
  };
  current_state?: {
    temp_box: number;
    ambient_temp: number;
    humidity: number;
    cooling_active: boolean;
  };
  mpc_forecast?: {
    u_opt: number;
    u_forecast: number[];
    t_forecast: number[];
  };
  safety_clamps?: {
    clamped: boolean;
    ceiling_applied: boolean;
    ramp_applied: boolean;
    emergency_applied: boolean;
  };
  explanation?: string[];
}

export interface ModelParams {
  run_id?: string | null;
  r_hat?: number | null;
  c_hat?: number | null;
  q_int_hat?: number | null;
  cv_rmse_pct?: number | null;
  nmbe_pct?: number | null;
  rmse_c?: number | null;
  model_ready: boolean;
  model_untrusted: boolean;
  updated_at?: string | null;
  k_cool?: number;
  is_ready?: boolean;
  sample_count?: number;
  version_id?: string;
}

export interface ModelEvaluation {
  cv_rmse_pct: number | null;
  nmbe_pct: number | null;
  rmse_c: number | null;
  cv_rmse_threshold_pct: number;
  nmbe_threshold_pct: number;
  accepted_ashrae: boolean;
  sample_size: number;
  reasons: string[];
}

export interface MvResponse {
  run_id: string;
  evaluated: boolean;
  metrics?: {
    step_count?: number;
    avg_cv_rmse_pct?: number | null;
    avg_nmbe_pct?: number | null;
    mean_temp_c?: number | null;
    total_energy_kwh?: number;
    total_cost_rs?: number;
  } | null;
  message?: string | null;
}

export interface CostWhatIfResponse {
  run_id: string;
  target_time: string;
  source: string;
  label: string;
  energy_kwh: number;
  peak_kw: number;
  tariff_rate_rs_per_kwh: number;
  window_name: string;
  whatif_cost_rs: number;
  baseline_cost_rs: number;
  delta_rs: number;
}

export interface TariffAtResponse {
  time: string;
  clock_mode: string;
  window_name: string;
  rate_rs_per_kwh: number;
  fraction: number;
  season: string;
  version: string;
}

export interface TariffResponse {
  configured: boolean;
  mode: string;
  licensee?: string | null;
  version?: string | null;
  effective_date?: string | null;
  base_energy_charge_rs_per_kwh?: number | null;
  windows: Array<{
    name: string;
    start_hour?: number;
    end_hour?: number;
    rate?: number;
    start?: string;
    end?: string;
    multiplier?: number;
  }>;
  hourly_prices_sample?: Array<Record<string, unknown>>;
  message?: string | null;
  current_window?: string;
  current_rate?: number;
  schedule_24h?: number[];
}

export interface HeatmapData {
  metric: string;
  source: string;
  run_id: string | null;
  time_bins: string[];
  temp_bins: string[];
  matrix: number[][];
  min_value: number;
  max_value: number;
  sample_count: number;
}

export interface SpatialConfig {
  enclosure: {
    length_m: number;
    width_m: number;
    height_m: number;
  };
  sensors: Array<{
    id: string;
    label: string;
    type: string;
    channel?: string;
    position: { x: number | null; y: number | null; z: number | null };
    is_indoor: boolean;
  }>;
  grid: {
    nx: number;
    ny: number;
    nz: number;
    slice_height_m: number | null;
  };
  limits: {
    max_distance_to_sensor_m: number;
    hull_margin_m: number;
    stale_after_s: number;
    min_valid_sensors: number;
    low_confidence_below: number;
  };
}

export interface SpatialSensorStatus {
  id: string;
  label: string;
  position: { x: number; y: number; z: number };
  latest_value: number | null;
  sample_age_s: number;
  is_valid: boolean;
  fault_reason: string | null;
}

export interface SpatialSnapshot {
  run_id: string | null;
  batch_id: string | null;
  source: DataSource;
  timestamp: string;
  enclosure: { length_m: number; width_m: number; height_m: number };
  grid: { nx: number; ny: number; nz: number; z_slice_m: number };
  sensors: SpatialSensorStatus[];
  valid_sensor_count: number;
  reduced_confidence: boolean;
  field: {
    units: string;
    method: string;
    method_description: string;
    parameters: Record<string, unknown>;
    scale: { min_c: number | null; max_c: number | null };
    estimates: (number | null)[][];
    distance_to_nearest_m: number[][];
  };
  tariff_window: string;
}

export interface SpatialSeriesItem {
  timestamp: string;
  valid_sensor_count: number;
  reduced_confidence: boolean;
  scale: { min_c: number | null; max_c: number | null };
  estimates: (number | null)[][];
}

export interface SpatialSeriesResponse {
  run_id: string | null;
  batch_id: string | null;
  source: DataSource;
  total_steps: number;
  returned_steps: number;
  offset: number;
  limit: number;
  series: SpatialSeriesItem[];
}

export interface LoocvSensorError {
  sensor_id: string;
  samples: number;
  mean_measured_c: number;
  mean_estimated_c: number;
  rmse_c: number;
  bias_c: number;
}

export interface SpatialValidationReport {
  run_id: string | null;
  batch_id: string | null;
  source: DataSource;
  method: string;
  evaluation_type: string;
  samples_evaluated: number;
  overall_rmse_c: number;
  overall_bias_c: number;
  sensor_errors: LoocvSensorError[];
}

export interface AuditLogItem {
  id: number;
  ts: string;
  username: string;
  role: Role;
  action: string;
  target: string;
  details: Record<string, unknown>;
  source_context: string;
  ip: string | null;
  success: boolean;
}

export interface AuditLogResponse {
  total: number;
  offset: number;
  limit: number;
  entries: AuditLogItem[];
}
