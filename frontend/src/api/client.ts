/**
 * frontend/src/api/client.ts
 * -------------------------
 * Robust, typed REST client for Aervyra backend.
 * Enforces CSRF token injection, cookie transmission, and zero actuation authority.
 */

import {
  AuditLogResponse,
  CostWhatIfResponse,
  DecisionResponse,
  HealthResponse,
  HeatmapData,
  ModelEvaluation,
  ModelParams,
  MvResponse,
  Role,
  RunRecord,
  RunSummary,
  SpatialConfig,
  SpatialSnapshot,
  SpatialSeriesResponse,
  SpatialValidationReport,
  TariffResponse,
  UserProfile,
} from "./types";

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, detail: unknown) {
    const message =
      typeof detail === "string"
        ? detail
        : typeof detail === "object" && detail !== null && "message" in detail
        ? String((detail as { message: unknown }).message)
        : `API Error ${status}`;
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

class ApiClient {
  private csrfToken: string | null = null;
  private onUnauthorizedCallback: (() => void) | null = null;

  setCsrfToken(token: string | null) {
    this.csrfToken = token;
  }

  getCsrfToken(): string | null {
    return this.csrfToken;
  }

  onUnauthorized(cb: () => void) {
    this.onUnauthorizedCallback = cb;
  }

  async request<T>(path: string, options: RequestInit = {}): Promise<T> {
    const headers: Record<string, string> = {
      Accept: "application/json",
      ...(options.headers as Record<string, string>),
    };

    const method = (options.method || "GET").toUpperCase();
    if (["POST", "PUT", "DELETE", "PATCH"].includes(method) && this.csrfToken) {
      headers["X-CSRF-Token"] = this.csrfToken;
    }

    const response = await fetch(path, {
      ...options,
      headers,
      credentials: "include",
    });

    if (response.status === 401) {
      if (this.onUnauthorizedCallback) {
        this.onUnauthorizedCallback();
      }
    }

    if (!response.ok) {
      let detail: unknown = "Unknown error";
      try {
        const errJson = await response.json();
        detail = errJson.detail || errJson;
      } catch {
        detail = await response.text();
      }
      throw new ApiError(response.status, detail);
    }

    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      return (await response.json()) as T;
    }
    return (await response.text()) as unknown as T;
  }

  // Auth Endpoints
  async fetchCsrf(): Promise<string> {
    const res = await this.request<{ csrf_token: string }>("/auth/csrf");
    this.setCsrfToken(res.csrf_token);
    return res.csrf_token;
  }

  async login(username: string, password: string): Promise<UserProfile> {
    const res = await this.request<{
      user_id: number;
      username: string;
      role: Role;
      csrf_token: string;
      session_token: string;
    }>("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    this.setCsrfToken(res.csrf_token);
    return {
      user_id: res.user_id,
      username: res.username,
      role: res.role,
      is_active: true,
      is_guest: false,
      csrf_token: res.csrf_token,
    };
  }

  async logout(): Promise<void> {
    await this.request("/auth/logout", { method: "POST" });
    this.setCsrfToken(null);
  }

  async getMe(): Promise<UserProfile> {
    return this.request<UserProfile>("/auth/me");
  }

  // Telemetry & Monitoring
  async getHealth(): Promise<HealthResponse> {
    return this.request<HealthResponse>("/health");
  }

  async getRuns(): Promise<RunRecord[]> {
    return this.request<RunRecord[]>("/runs");
  }

  async getRunSummary(runId: string): Promise<RunSummary> {
    return this.request<RunSummary>(`/runs/${runId}/summary`);
  }

  async getRunCycles(runId: string, limit = 100, offset = 0, order: "asc" | "desc" = "asc") {
    const res = await this.request<{
      run_id: string;
      source?: string;
      total?: number;
      total_steps?: number;
      returned_steps?: number;
      items?: unknown[];
      cycles?: unknown[];
    }>(`/runs/${runId}/cycles?limit=${limit}&offset=${offset}&order=${order}`);
    const rawItems = (res.items || res.cycles || []) as Array<Record<string, unknown>>;
    const normalized = rawItems.map((it) => ({
      ...it,
      duty_cycle: it.duty_cycle !== undefined ? Number(it.duty_cycle) : (it.u_opt !== undefined ? Number(it.u_opt) : 0),
    }));
    return {
      run_id: res.run_id,
      source: res.source || "simulator",
      total: res.total ?? res.total_steps ?? normalized.length,
      limit,
      offset,
      items: normalized,
      cycles: normalized,
    };
  }

  async getRunDecision(runId: string, ts: string): Promise<DecisionResponse> {
    return this.request<DecisionResponse>(`/runs/${runId}/decision/${encodeURIComponent(ts)}`);
  }

  // Model & Tariff
  async getModelParams(): Promise<ModelParams> {
    return this.request<ModelParams>("/model/params");
  }

  async getModelEvaluation(): Promise<ModelEvaluation> {
    return this.request<ModelEvaluation>("/model/evaluation");
  }

  async refitModel(runId: string, initialR?: number, initialC?: number, initialQ?: number) {
    return this.request("/model/refit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        dataset_id: runId,
        run_id: runId,
        source: "simulator",
        initial_R: initialR,
        initial_C: initialC,
        initial_Q_int: initialQ,
      }),
    });
  }

  async getTariff(): Promise<TariffResponse> {
    return this.request<TariffResponse>("/tariff/current");
  }

  async getTariffAt(time: string): Promise<any> {
    return this.request(`/tariff/at?time=${encodeURIComponent(time)}`);
  }

  async getCostWhatif(runId: string, time?: string): Promise<CostWhatIfResponse> {
    const timeParam = time ? `&time=${encodeURIComponent(time)}` : "";
    return this.request<CostWhatIfResponse>(`/cost/whatif?run=${encodeURIComponent(runId)}${timeParam}`);
  }

  async getMv(runId: string): Promise<MvResponse> {
    return this.request<MvResponse>(`/mv/${runId}`);
  }

  async getTiers() {
    return this.request<{ tiers: unknown[] }>("/tiers");
  }

  async getLastTestResults() {
    return this.request<{
      status: string;
      passed?: number;
      failed?: number;
      total?: number;
      last_run_ts?: string;
      timestamp?: string;
      message?: string;
    }>("/tests/last-results");
  }

  // Heatmap Endpoints
  async getHeatmap(params: {
    source: "simulator" | "hardware";
    run_id?: string;
    metric?: string;
    temp_min_c?: number;
    temp_max_c?: number;
    temp_bins_count?: number;
    time_bins_count?: number;
  }): Promise<HeatmapData> {
    const sp = new URLSearchParams();
    sp.set("source", params.source);
    if (params.run_id) sp.set("run_id", params.run_id);
    if (params.metric) sp.set("metric", params.metric);
    if (params.temp_min_c !== undefined) sp.set("temp_min_c", String(params.temp_min_c));
    if (params.temp_max_c !== undefined) sp.set("temp_max_c", String(params.temp_max_c));
    if (params.temp_bins_count !== undefined) sp.set("temp_bins_count", String(params.temp_bins_count));
    if (params.time_bins_count !== undefined) sp.set("time_bins_count", String(params.time_bins_count));
    return this.request<HeatmapData>(`/heatmap?${sp.toString()}`);
  }

  getHeatmapExportUrl(params: {
    format: "csv" | "png";
    source: "simulator" | "hardware";
    run_id?: string;
    metric?: string;
  }): string {
    const sp = new URLSearchParams();
    sp.set("format", params.format);
    sp.set("source", params.source);
    if (params.run_id) sp.set("run_id", params.run_id);
    if (params.metric) sp.set("metric", params.metric);
    return `/heatmap/export?${sp.toString()}`;
  }

  // Spatial Endpoints
  async getSpatialConfig(): Promise<SpatialConfig> {
    return this.request<SpatialConfig>("/spatial/config");
  }

  async getSpatialSnapshot(params: {
    source: "simulator" | "hardware";
    run_id?: string;
    batch_id?: string;
    ts?: string;
    z_slice?: number;
  }): Promise<SpatialSnapshot> {
    const sp = new URLSearchParams();
    sp.set("source", params.source);
    if (params.run_id) sp.set("run_id", params.run_id);
    if (params.batch_id) sp.set("batch_id", params.batch_id);
    if (params.ts) sp.set("ts", params.ts);
    if (params.z_slice !== undefined) sp.set("z_slice", String(params.z_slice));
    return this.request<SpatialSnapshot>(`/spatial?${sp.toString()}`);
  }

  async getSpatialSeries(params: {
    source: "simulator" | "hardware";
    run_id?: string;
    batch_id?: string;
    from_ts?: string;
    to_ts?: string;
    step_s?: number;
    limit?: number;
    offset?: number;
    z_slice?: number;
  }): Promise<SpatialSeriesResponse> {
    const sp = new URLSearchParams();
    sp.set("source", params.source);
    if (params.run_id) sp.set("run_id", params.run_id);
    if (params.batch_id) sp.set("batch_id", params.batch_id);
    if (params.from_ts) sp.set("from_ts", params.from_ts);
    if (params.to_ts) sp.set("to_ts", params.to_ts);
    if (params.step_s) sp.set("step_s", String(params.step_s));
    if (params.limit) sp.set("limit", String(params.limit));
    if (params.offset) sp.set("offset", String(params.offset));
    if (params.z_slice !== undefined) sp.set("z_slice", String(params.z_slice));
    return this.request<SpatialSeriesResponse>(`/spatial/series?${sp.toString()}`);
  }

  async getSpatialValidation(params: {
    source: "simulator" | "hardware";
    run_id?: string;
    batch_id?: string;
    from_ts?: string;
    to_ts?: string;
  }): Promise<SpatialValidationReport> {
    const sp = new URLSearchParams();
    sp.set("source", params.source);
    if (params.run_id) sp.set("run_id", params.run_id);
    if (params.batch_id) sp.set("batch_id", params.batch_id);
    if (params.from_ts) sp.set("from_ts", params.from_ts);
    if (params.to_ts) sp.set("to_ts", params.to_ts);
    return this.request<SpatialValidationReport>(`/spatial/validation?${sp.toString()}`);
  }

  // Audit & Users
  async getAuditLog(params: {
    limit?: number;
    offset?: number;
    user_id?: string;
    action?: string;
    from_ts?: string;
    to_ts?: string;
  }): Promise<AuditLogResponse> {
    const sp = new URLSearchParams();
    if (params.limit) sp.set("limit", String(params.limit));
    if (params.offset) sp.set("offset", String(params.offset));
    if (params.user_id) sp.set("user_id", params.user_id);
    if (params.action) sp.set("action", params.action);
    if (params.from_ts) sp.set("from_ts", params.from_ts);
    if (params.to_ts) sp.set("to_ts", params.to_ts);
    return this.request<AuditLogResponse>(`/audit?${sp.toString()}`);
  }

  async getUsers() {
    return this.request<unknown[]>("/users");
  }

  async createUser(username: string, password: string, role: Role) {
    return this.request("/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password, role }),
    });
  }

  async updateUserRole(username: string, role: Role) {
    return this.request(`/users/${username}/role`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role }),
    });
  }

  async deactivateUser(username: string) {
    return this.request(`/users/${username}/deactivate`, { method: "DELETE" });
  }

  // System Flags
  async getSystemFlags() {
    return this.request<{ guest_viewer_enabled: boolean; hardware_source_enabled: boolean }>("/system/flags");
  }

  async setGuestFlag(enabled: boolean) {
    return this.request("/system/flags/guest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
  }

  async setHardwareFlag(enabled: boolean) {
    return this.request("/system/flags/hardware", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
  }

  // Experiments
  async requestExperimentToken() {
    return this.request<{ token: string; expires_at: string }>("/experiments/simulated/token", { method: "POST" });
  }

  async startExperiment(token: string, steps = 60, ambientTempC = 32.0) {
    return this.request<{ experiment_id: string; status: string; source: string; steps: number }>(
      "/experiments/simulated/start",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token, steps, ambient_temp_c: ambientTempC, source: "SIMULATOR" }),
      }
    );
  }

  async stopExperiment(runId: string) {
    return this.request(`/experiments/${runId}/stop`, { method: "POST" });
  }

  // Data Imports
  async getImports() {
    return this.request<unknown[]>("/imports");
  }

  async getImportReport(batchId: string) {
    return this.request<unknown>(`/imports/${batchId}/report`);
  }

  async deactivateImport(batchId: string) {
    return this.request(`/imports/${batchId}/deactivate`, { method: "POST" });
  }

  async uploadImport(formData: FormData) {
    return this.request<{ batch_id: string; total_rows: number; accepted_rows: number; rejected_rows: number }>(
      "/imports",
      {
        method: "POST",
        body: formData,
      }
    );
  }
}

export const api = new ApiClient();
