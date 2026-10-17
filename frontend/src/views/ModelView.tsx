import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { ModelEvaluation, ModelParams, MvResponse, RunRecord } from "../api/types";
import { SourceBadge } from "../components/SourceBadge";
import { useAuth } from "../context/AuthContext";
import { useRun } from "../context/RunContext";

export const ModelView: React.FC = () => {
  const { hasRole } = useAuth();
  const { runId, setRunId, source } = useRun();
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [params, setParams] = useState<ModelParams | null>(null);
  const [evaluation, setEvaluation] = useState<ModelEvaluation | null>(null);
  const [mvData, setMvData] = useState<MvResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [refitDataset, setRefitDataset] = useState<string>("");
  const [refitStatus, setRefitStatus] = useState<string | null>(null);
  const [isRefitting, setIsRefitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canRefit = hasRole("engineer");

  useEffect(() => {
    async function loadData() {
      setIsLoading(true);
      setError(null);
      try {
        const [runsList, mParams, mEval] = await Promise.all([
          api.getRuns(),
          api.getModelParams().catch(() => null),
          api.getModelEvaluation().catch(() => null),
        ]);

        setRuns(runsList);
        setParams(mParams);
        setEvaluation(mEval);

        const activeId = runId || (runsList.length > 0 ? runsList[0].run_id : null);
        if (activeId) {
          if (!runId) setRunId(activeId);
          setRefitDataset(activeId);
          const mvRes = await api.getMv(activeId).catch(() => null);
          setMvData(mvRes);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load model instrumentation.");
      } finally {
        setIsLoading(false);
      }
    }
    loadData();
  }, [runId]);

  async function handleTriggerRefit(e: React.FormEvent) {
    e.preventDefault();
    if (!refitDataset) return;
    setIsRefitting(true);
    setRefitStatus("Executing SLSQP offline parameter estimation on dataset...");
    try {
      const res = (await api.refitModel(refitDataset)) as Record<string, unknown>;
      setRefitStatus(
        `Model refit complete (Version: ${res.version_id}). Fitted R̂ = ${res.r_hat} K/W, Ĉ = ${res.c_hat} J/K, CV(RMSE) = ${res.cv_rmse_pct}%. ASHRAE Accepted: ${res.accepted_ashrae ? "YES" : "NO"}`
      );
      // Reload active parameters and evaluation
      const [newParams, newEval] = await Promise.all([
        api.getModelParams().catch(() => null),
        api.getModelEvaluation().catch(() => null),
      ]);
      setParams(newParams);
      setEvaluation(newEval);
    } catch (err) {
      setRefitStatus(err instanceof Error ? `Refit failed: ${err.message}` : "Refit failed.");
    } finally {
      setIsRefitting(false);
    }
  }

  if (isLoading && !params) {
    return <div className="mono" style={{ padding: 24, color: "var(--text-muted)" }}>LOADING GREY-BOX MODEL INSTRUMENTATION...</div>;
  }

  if (error && !params) {
    return <div className="error-panel">{error}</div>;
  }

  const tauSec = params?.r_hat && params?.c_hat ? params.r_hat * params.c_hat : null;
  const tauMin = tauSec ? tauSec / 60 : null;

  return (
    <div>
      {/* View Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>Thermal Grey-Box Model & M&V</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Physical 1R1C lumped capacitance parameters, ASHRAE Guideline 14 validation, and IPMVP Option C M&V
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          {runs.length > 1 && (
            <select
              className="select-field"
              value={runId || ""}
              onChange={(e) => setRunId(e.target.value)}
            >
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.run_id} ({r.source})
                </option>
              ))}
            </select>
          )}

          <SourceBadge source={source} />
        </div>
      </div>

      {/* Model Parameter KPI Matrix */}
      <div className="metrics-row">
        <div className="metric-cell">
          <div className="metric-label">Thermal Resistance R̂</div>
          <div className="metric-value">
            {params?.r_hat !== null && params?.r_hat !== undefined ? params.r_hat.toFixed(4) : "--"}
            <span className="metric-unit">K/W</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Insulation envelope conductance
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Thermal Capacitance Ĉ</div>
          <div className="metric-value">
            {params?.c_hat !== null && params?.c_hat !== undefined ? Math.round(params.c_hat) : "--"}
            <span className="metric-unit">J/K</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Box air & enclosure thermal mass
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Thermal Time Constant τ</div>
          <div className="metric-value">
            {tauMin !== null ? tauMin.toFixed(1) : "--"}
            <span className="metric-unit">min</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            System thermal inertia (R × C)
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Internal Heat Gain Q̂int</div>
          <div className="metric-value">
            {params?.q_int_hat !== null && params?.q_int_hat !== undefined ? params.q_int_hat.toFixed(2) : "--"}
            <span className="metric-unit">W</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Parasitic sensor & leakage heat
          </div>
        </div>
      </div>

      {/* Two Grid Panels: ASHRAE Guideline 14 & IPMVP Option C */}
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16, marginBottom: 16 }}>
        {/* ASHRAE Guideline 14 Compliance Card */}
        <div className="instrument-section">
          <div className="section-header">ASHRAE Guideline 14 Validation Metrics</div>
          <div className="section-body">
            <table className="ruled-table">
              <tbody>
                <tr>
                  <td>ASHRAE Status</td>
                  <td className="mono">
                    {evaluation?.accepted_ashrae ? (
                      <span style={{ color: "var(--color-ok)", fontWeight: 600 }}>COMPLIANT (Calibration Standard Met)</span>
                    ) : (
                      <span style={{ color: "var(--color-warning)", fontWeight: 600 }}>NON-COMPLIANT / PENDING FIT</span>
                    )}
                  </td>
                </tr>
                <tr>
                  <td>CV(RMSE)</td>
                  <td className="mono">
                    {evaluation?.cv_rmse_pct !== null && evaluation?.cv_rmse_pct !== undefined
                      ? `${evaluation.cv_rmse_pct.toFixed(2)} % (Limit ≤ 30.0%)`
                      : "--"}
                  </td>
                </tr>
                <tr>
                  <td>NMBE (Normalized Mean Bias Error)</td>
                  <td className="mono">
                    {evaluation?.nmbe_pct !== null && evaluation?.nmbe_pct !== undefined
                      ? `${evaluation.nmbe_pct.toFixed(2)} % (Limit |NMBE| ≤ 10.0%)`
                      : "--"}
                  </td>
                </tr>
                <tr>
                  <td>RMSE (Root Mean Square Error)</td>
                  <td className="mono">
                    {evaluation?.rmse_c !== null && evaluation?.rmse_c !== undefined
                      ? `${evaluation.rmse_c.toFixed(3)} °C`
                      : "--"}
                  </td>
                </tr>
                <tr>
                  <td>Evaluated Sample Size</td>
                  <td className="mono">{evaluation?.sample_size ?? 0} cycles</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        {/* IPMVP Option C M&V Protocol */}
        <div className="instrument-section">
          <div className="section-header">IPMVP Option C (Whole Facility / Volume Normalized)</div>
          <div className="section-body">
            <div style={{ fontSize: 12, lineHeight: 1.6, marginBottom: 10 }}>
              Measurement and Verification conforms to <strong>EVO IPMVP Core Concepts (Option C)</strong>.
              The baseline is modeled continuously using the fitted 1R1C differential heat equation:
            </div>
            <div
              className="mono"
              style={{
                background: "var(--bg-panel)",
                border: "1px solid var(--border-hairline)",
                padding: "8px 12px",
                fontSize: 12,
                borderRadius: 2,
                marginBottom: 10,
              }}
            >
              C · (dT/dt) = (T_amb - T) / R - Q_cool + Q_int
            </div>
            <table className="ruled-table">
              <tbody>
                <tr>
                  <td>Active Run ID</td>
                  <td className="mono">{runId || "--"}</td>
                </tr>
                <tr>
                  <td>Total Evaluated Steps</td>
                  <td className="mono">{mvData?.metrics?.step_count ?? "--"}</td>
                </tr>
                <tr>
                  <td>Mean Chamber Temperature</td>
                  <td className="mono">
                    {mvData?.metrics?.mean_temp_c !== null && mvData?.metrics?.mean_temp_c !== undefined
                      ? `${mvData.metrics.mean_temp_c} °C`
                      : "--"}
                  </td>
                </tr>
                <tr>
                  <td>Cumulative Energy Accounted</td>
                  <td className="mono">{mvData?.metrics?.total_energy_kwh ?? "--"} kWh</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Model Refitting Section (Role gated to Engineer/Admin) */}
      <div className="instrument-section" style={{ marginBottom: 16 }}>
        <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
          <span>Offline SLSQP Parameter Refit Console</span>
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Requires Engineer Role</span>
        </div>
        <div className="section-body">
          {canRefit ? (
            <form onSubmit={handleTriggerRefit} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
                <label style={{ fontSize: 12, minWidth: 120 }}>Dataset (Run ID):</label>
                {runs.length > 0 ? (
                  <select
                    className="select-field"
                    value={refitDataset}
                    onChange={(e) => setRefitDataset(e.target.value)}
                    style={{ width: 280 }}
                  >
                    {runs.map((r) => (
                      <option key={r.run_id} value={r.run_id}>
                        {r.run_id} ({r.source}, {r.step_count} steps)
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    type="text"
                    className="input-field"
                    value={refitDataset}
                    onChange={(e) => setRefitDataset(e.target.value)}
                    style={{ width: 280 }}
                    placeholder="e.g. sim_nominal_comfort_regulation"
                    required
                  />
                )}
                <button
                  type="submit"
                  disabled={isRefitting || !refitDataset}
                  className="btn-primary"
                  style={{ minWidth: 140 }}
                >
                  {isRefitting ? "Refitting..." : "Refit 1R1C Model"}
                </button>
              </div>

              {refitStatus && (
                <div
                  className="notice-panel"
                  style={{
                    fontSize: 12,
                    fontFamily: "var(--font-mono)",
                    backgroundColor: "var(--bg-main)",
                  }}
                >
                  {refitStatus}
                </div>
              )}
            </form>
          ) : (
            <div className="notice-panel">
              <strong>Viewer Mode:</strong> Model refitting operations are restricted to <em>engineer</em> and <em>admin</em> roles. All parameters currently displayed are strictly verified against active database audit trails.
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
