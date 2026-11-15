import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { CycleItem, DecisionResponse, RunRecord, TariffResponse } from "../api/types";
import { SourceBadge } from "../components/SourceBadge";
import { NoData } from "../components/ErrorPanel";
import { TariffClockSlider } from "../components/TariffClockSlider";
import { useRun } from "../context/RunContext";
import { formatIST } from "../utils/format";
import { MetricChart, DataPoint } from "../components/MetricChart";

export const DecisionView: React.FC = () => {
  const { runId, setRunId, source } = useRun();
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [cycles, setCycles] = useState<CycleItem[]>([]);
  const [selectedTs, setSelectedTs] = useState<string>("");
  const [decision, setDecision] = useState<DecisionResponse | null>(null);
  const [tariff, setTariff] = useState<TariffResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.getTariff().then(setTariff).catch(() => null);
    api.getRuns().then((list) => {
      setRuns(list);
      if (!runId && list.length > 0) {
        setRunId(list[0].run_id);
      }
    }).catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    if (!runId) {
      setIsLoading(false);
      return;
    }
    setIsLoading(true);
    setError(null);
    api.getRunCycles(runId, 200, 0)
      .then((res) => {
        const items = (res.cycles || []) as CycleItem[];
        setCycles(items);
        if (items.length > 0) {
          const initialTs = items[items.length - 1].ts;
          setSelectedTs(initialTs);
          return api.getRunDecision(runId, initialTs);
        }
        return null;
      })
      .then((dec) => {
        setDecision(dec);
      })
      .catch((err) => {
        setError(err.message || "Failed to load decision data");
      })
      .finally(() => setIsLoading(false));
  }, [runId]);

  function handleTimestampChange(ts: string) {
    setSelectedTs(ts);
    if (!runId) return;
    setIsLoading(true);
    api.getRunDecision(runId, ts)
      .then(setDecision)
      .catch((err) => setError(err.message))
      .finally(() => setIsLoading(false));
  }

  if (isLoading && !decision) {
    return <div className="mono" style={{ padding: 24, color: "var(--text-muted)" }}>FETCHING DECISION BREAKDOWN...</div>;
  }

  if (error && !decision) {
    return <div className="error-panel">{error}</div>;
  }

  if (!runId || cycles.length === 0 || !decision) {
    return (
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
          <h2 style={{ margin: 0, fontSize: 18 }}>Decision Breakdown</h2>
        </div>
        <NoData message="No decision logs recorded for this run. Launch a simulation or select another run." />
      </div>
    );
  }

  // Derive human-readable rationale
  const rationaleItems: string[] = [];
  if (decision.flags.sensor_fault) {
    rationaleItems.push("Physical sensor glitch detected. Controller switched to defensive emergency safety clamping.");
  } else if (!decision.flags.all_valid) {
    rationaleItems.push("Telemetry reading rejected out of physical bounds (-40°C to +85°C limit). Clamped to safe idle.");
  } else if (decision.flags.fallback) {
    rationaleItems.push("Model confidence below threshold or low thermal excitation. Engaged rule-based hysteretic fallback.");
  } else if (decision.flags.safety_clamp) {
    rationaleItems.push("Solver proposed duty cycle exceeded maximum slew-rate limit or power envelope. Safety clamp intervened.");
  } else {
    rationaleItems.push("Nominal closed-loop optimal control. 1R1C model is ready, trusted, and predictive MPC solution is active.");
  }

  if (decision.flags.low_excitation) {
    rationaleItems.push("Low thermal excitation detected (delta T < 0.2K). Parameter covariance update paused to avoid estimator drift.");
  }

  // Forecast points for visual representation
  const forecastTempPoints: DataPoint[] =
    decision.mpc_forecast?.t_forecast?.map((temp, i) => ({
      ts: `+${(i + 1)}m`,
      value: temp,
    })) || [];

  const forecastDutyPoints: DataPoint[] =
    decision.mpc_forecast?.u_forecast?.map((u, i) => ({
      ts: `+${(i + 1)}m`,
      value: u * 100,
    })) || [];

  return (
    <div>
      {/* View Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>Decision Breakdown</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Exact mathematical solver state, safety intervention supervisor, and rule-based rationale
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          {runs.length > 1 && (
            <select
              className="select-field"
              value={runId}
              onChange={(e) => setRunId(e.target.value)}
            >
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.run_id} ({r.source})
                </option>
              ))}
            </select>
          )}

          {cycles.length > 0 && (
            <select
              className="select-field"
              value={selectedTs}
              onChange={(e) => handleTimestampChange(e.target.value)}
            >
              {cycles.slice().reverse().map((c) => (
                <option key={c.step_id} value={c.ts}>
                  Step #{c.step_id} ({formatIST(c.ts, { timeOnly: true })})
                </option>
              ))}
            </select>
          )}

          <SourceBadge source={source} />
        </div>
      </div>

      {/* 24-Hour Tariff Clock & ToD Schedule Scrubber */}
      <TariffClockSlider
        tariff={tariff}
        runId={runId}
        currentPowerW={(decision?.u_opt ?? 0.5) * 30.0}
      />

      {/* Decision Summary KPIs */}
      <div className="metrics-row">
        <div className="metric-cell">
          <div className="metric-label">Executed Actuation Duty</div>
          <div className="metric-value">
            {(decision.u_opt * 100).toFixed(1)}
            <span className="metric-unit">% PWM</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Step #{decision.step_id} @ {formatIST(decision.ts, { timeOnly: true })}
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Indoor Enclosure Temp</div>
          <div className="metric-value">
            {decision.temp_c !== null ? decision.temp_c.toFixed(2) : "--"}
            <span className="metric-unit">°C</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Comfort Target: 22.0 – 26.0 °C
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Marginal Step Cost</div>
          <div className="metric-value">
            {decision.cost_rs !== null ? decision.cost_rs.toFixed(4) : "0.0000"}
            <span className="metric-unit">₹</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Calculated at current tariff tier
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Supervisor Status</div>
          <div className="metric-value" style={{ fontSize: 15 }}>
            {decision.flags.safety_clamp ? (
              <span style={{ color: "var(--color-warning)" }}>CLAMP INTERVENED</span>
            ) : decision.flags.fallback ? (
              <span style={{ color: "var(--color-warning)" }}>RULE FALLBACK</span>
            ) : (
              <span style={{ color: "var(--color-ok)" }}>OPTIMAL MPC</span>
            )}
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            {decision.flags.ack_accepted ? "Firmware Link Verified" : "Unverified"}
          </div>
        </div>
      </div>

      {/* Two Columns: Supervisor Flags & Model Snapshot */}
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16, marginBottom: 16 }}>
        {/* Supervisor & Clamp State Machine */}
        <div className="instrument-section">
          <div className="section-header">Supervisor Interlocks & Guard Flags</div>
          <div className="section-body">
            <table className="ruled-table">
              <tbody>
                <tr>
                  <td>All Sensors Valid</td>
                  <td className="mono" style={{ color: decision.flags.all_valid ? "var(--color-ok)" : "var(--color-fault)" }}>
                    {decision.flags.all_valid ? "VALID (No Rejections)" : "REJECTED OUT-OF-BOUNDS"}
                  </td>
                </tr>
                <tr>
                  <td>Physical Sensor Fault</td>
                  <td className="mono" style={{ color: decision.flags.sensor_fault ? "var(--color-fault)" : "var(--color-ok)" }}>
                    {decision.flags.sensor_fault ? "CRITICAL SENSOR FAULT" : "NONE"}
                  </td>
                </tr>
                <tr>
                  <td>Grey-Box Model Ready</td>
                  <td className="mono" style={{ color: decision.flags.model_ready ? "var(--color-ok)" : "var(--color-warning)" }}>
                    {decision.flags.model_ready ? "ESTIMATOR INITIALIZED" : "INITIALIZING (Insufficient Steps)"}
                  </td>
                </tr>
                <tr>
                  <td>Model Untrusted / Degraded</td>
                  <td className="mono" style={{ color: decision.flags.model_untrusted ? "var(--color-fault)" : "var(--color-ok)" }}>
                    {decision.flags.model_untrusted ? "UNTRUSTED (High Residuals)" : "TRUSTED"}
                  </td>
                </tr>
                <tr>
                  <td>Low Thermal Excitation</td>
                  <td className="mono">
                    {decision.flags.low_excitation ? "TRUE (RLS Adapt Filter Paused)" : "FALSE (Excitation Nominal)"}
                  </td>
                </tr>
                <tr>
                  <td>Rule-Based Fallback Mode</td>
                  <td className="mono" style={{ color: decision.flags.fallback ? "var(--color-warning)" : "var(--color-ok)" }}>
                    {decision.flags.fallback ? "ACTIVE (Safety Fallback)" : "INACTIVE (Closed-Loop MPC)"}
                  </td>
                </tr>
                <tr>
                  <td>Safety Clamp Intervened</td>
                  <td className="mono" style={{ color: decision.flags.safety_clamp ? "var(--color-warning)" : "var(--color-ok)" }}>
                    {decision.flags.safety_clamp ? "CLAMP APPLIED (Envelope Protected)" : "NOMINAL (Solver Respected)"}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        {/* 1R1C Parameter Snapshot */}
        <div className="instrument-section">
          <div className="section-header">1R1C Model Parameters at Step #{decision.step_id}</div>
          <div className="section-body">
            <table className="ruled-table">
              <tbody>
                <tr>
                  <td>Estimated Resistance R̂</td>
                  <td className="mono">
                    {decision.model_metrics.r_hat !== null ? decision.model_metrics.r_hat.toFixed(4) : "--"} K/W
                  </td>
                </tr>
                <tr>
                  <td>Estimated Capacitance Ĉ</td>
                  <td className="mono">
                    {decision.model_metrics.c_hat !== null ? Math.round(decision.model_metrics.c_hat) : "--"} J/K
                  </td>
                </tr>
                <tr>
                  <td>Internal Heat Gain Q̂int</td>
                  <td className="mono">
                    {decision.model_metrics.q_int_hat !== null ? decision.model_metrics.q_int_hat.toFixed(2) : "--"} W
                  </td>
                </tr>
                <tr>
                  <td>Thermal Time Constant τ = RC</td>
                  <td className="mono">
                    {decision.model_metrics.r_hat && decision.model_metrics.c_hat
                      ? `${(decision.model_metrics.r_hat * decision.model_metrics.c_hat / 60).toFixed(1)} min`
                      : "--"}
                  </td>
                </tr>
                <tr>
                  <td>CV(RMSE) Precision Metric</td>
                  <td className="mono">
                    {decision.model_metrics.cv_rmse_pct !== null
                      ? `${decision.model_metrics.cv_rmse_pct.toFixed(2)} %`
                      : "--"}
                  </td>
                </tr>
                <tr>
                  <td>Normalized Mean Bias Error (NMBE)</td>
                  <td className="mono">
                    {decision.model_metrics.nmbe_pct !== null
                      ? `${decision.model_metrics.nmbe_pct.toFixed(2)} %`
                      : "--"}
                  </td>
                </tr>
                <tr>
                  <td>Residual RMS Error (RMSE)</td>
                  <td className="mono">
                    {decision.model_metrics.rmse_c !== null
                      ? `${decision.model_metrics.rmse_c.toFixed(3)} °C`
                      : "--"}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Rationale Log */}
      <div className="instrument-section" style={{ marginBottom: 16 }}>
        <div className="section-header">Engineering Decision Rationale</div>
        <div className="section-body">
          {rationaleItems.map((item, idx) => (
            <div key={idx} style={{ marginBottom: 6, fontSize: 13, lineHeight: 1.5 }}>
              • <strong>Audit Rule:</strong> {item}
            </div>
          ))}
        </div>
      </div>

      {/* Forward Forecast Trajectory if MPC available */}
      {forecastTempPoints.length > 0 && (
        <MetricChart
          title="Optimal Forward Horizon Temperature Trajectory (°C)"
          points={forecastTempPoints}
          unit="°C"
          comfortBand={{ low: 22.0, high: 26.0 }}
          strokeColor="#0052CC"
          height={180}
        />
      )}

      {forecastDutyPoints.length > 0 && (
        <MetricChart
          title="Optimal Forward Horizon Actuation Schedule (% PWM)"
          points={forecastDutyPoints}
          unit="%"
          strokeColor="#111111"
          height={160}
        />
      )}
    </div>
  );
};
