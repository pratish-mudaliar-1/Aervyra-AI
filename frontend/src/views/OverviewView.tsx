import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { ModelParams, RunRecord, RunSummary, TariffResponse } from "../api/types";
import { SourceBadge } from "../components/SourceBadge";
import { NoData } from "../components/ErrorPanel";
import { TariffClockSlider } from "../components/TariffClockSlider";
import { useRun } from "../context/RunContext";

export const OverviewView: React.FC = () => {
  const { runId, setRunId, linkState } = useRun();
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [summary, setSummary] = useState<RunSummary | null>(null);
  const [modelParams, setModelParams] = useState<ModelParams | null>(null);
  const [tariff, setTariff] = useState<TariffResponse | null>(null);
  const [latestCycle, setLatestCycle] = useState<Record<string, unknown> | null>(null);
  const [liveEsp, setLiveEsp] = useState<Record<string, number> | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const fetchLive = async () => {
      try {
        const res = await fetch("/system/esp/data?ip=auto", { credentials: "include" });
        if (!res.ok) return;
        const j = await res.json();
        if (j.online && j.data) setLiveEsp(j.data as Record<string, number>);
      } catch {}
    };
    fetchLive();
    const id = setInterval(fetchLive, 1000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    async function loadData() {
      setIsLoading(true);
      setError(null);
      try {
        const [runsList, mParams, tData] = await Promise.all([
          api.getRuns(),
          api.getModelParams().catch(() => null),
          api.getTariff().catch(() => null),
        ]);

        setRuns(runsList);
        setModelParams(mParams);
        setTariff(tData);

        const activeId = runId || (runsList.length > 0 ? runsList[0].run_id : null);
        if (activeId) {
          if (!runId) setRunId(activeId);
          const [sum, cyclesRes] = await Promise.all([
            api.getRunSummary(activeId).catch(() => null),
            api.getRunCycles(activeId, 1, 0, "desc").catch(() => null),
          ]);
          setSummary(sum);
          if (cyclesRes && Array.isArray(cyclesRes.cycles) && cyclesRes.cycles.length > 0) {
            setLatestCycle(cyclesRes.cycles[0] as Record<string, unknown>);
          }
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load overview data.");
      } finally {
        setIsLoading(false);
      }
    }
    loadData();
  }, [runId]);

  if (isLoading) {
    return <div className="mono" style={{ padding: 24, color: "var(--text-muted)" }}>LOADING SYSTEM OVERVIEW...</div>;
  }

  if (error) {
    return <div className="error-panel">{error}</div>;
  }

  if (!summary) {
    return (
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
          <h2 style={{ margin: 0, fontSize: 18 }}>System Overview</h2>
        </div>
        <NoData message="No telemetry runs logged yet. Launch a simulation to begin monitoring." />
      </div>
    );
  }

  const tempBox = liveEsp?.t_box !== undefined ? Number(liveEsp.t_box).toFixed(2) : (latestCycle?.temp_c !== undefined ? Number(latestCycle.temp_c).toFixed(2) : "--");
  const powerW = liveEsp?.p !== undefined ? Number(liveEsp.p).toFixed(1) : (latestCycle?.power_w !== undefined ? Number(latestCycle.power_w).toFixed(1) : "--");
  const humidity = liveEsp?.rh !== undefined ? Number(liveEsp.rh).toFixed(1) : (latestCycle?.humidity_pct !== undefined ? Number(latestCycle.humidity_pct).toFixed(1) : "--");
  const duty = liveEsp?.duty !== undefined ? Number(liveEsp.duty).toFixed(0) : (latestCycle?.duty_cycle !== undefined ? (Number(latestCycle.duty_cycle) * 100).toFixed(0) : "--");
  const isFaulted = liveEsp ? liveEsp.fault !== 0 : (latestCycle?.sensor_fault === 1 || latestCycle?.all_valid === 0);

  return (
    <div>
      {/* Top Header with Run Picker and Source Badge */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>System Overview</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Real-time status of closed-loop thermal mass controller and physical environment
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
          <SourceBadge source={summary.source} />
        </div>
      </div>

      {/* Primary KPI Row */}
      <div className="metrics-row">
        <div className="metric-cell">
          <div className="metric-label">Indoor Box Temperature</div>
          <div className="metric-value">
            {tempBox}
            <span className="metric-unit">°C</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Comfort Band: 18.0 – 26.0 °C
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Actuator Power Demand</div>
          <div className="metric-value">
            {powerW}
            <span className="metric-unit">W</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Duty: {duty}% PWM
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Cumulative Energy</div>
          <div className="metric-value">
            {summary.total_energy_kwh.toFixed(3)}
            <span className="metric-unit">kWh</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Duration: {summary.duration_hours !== undefined ? summary.duration_hours.toFixed(1) : ((summary.step_count * 10) / 3600).toFixed(1)} h ({summary.step_count} steps)
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Total Cost</div>
          <div className="metric-value">
            {(summary.total_cost_rs ?? summary.total_cost_gbp ?? 0).toFixed(2)}
            <span className="metric-unit">₹</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Tariff: {tariff?.current_window || "STANDARD"} ({tariff?.current_rate || 0.0} ₹/kWh)
          </div>
        </div>
      </div>

      {/* Peltier Thermal Split & Live Tariff Burn Row */}
      <div className="metrics-row" style={{ marginTop: 12 }}>
        <div className="metric-cell">
          <div className="metric-label">Cold Side (DS#1)</div>
          <div className="metric-value" style={{ color: "#38bdf8" }}>
            {liveEsp?.t_cold !== undefined ? Number(liveEsp.t_cold).toFixed(2) : "--"}
            <span className="metric-unit">°C</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Cold Heatsink Plate
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Hot Side (DS#2)</div>
          <div className="metric-value" style={{ color: "#f97316" }}>
            {liveEsp?.t_hot !== undefined ? Number(liveEsp.t_hot).toFixed(2) : "--"}
            <span className="metric-unit">°C</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Hardware Trip Limit: 65.0 °C
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Peltier &Delta;T (Hot &minus; Cold)</div>
          <div className="metric-value">
            {liveEsp?.t_hot !== undefined && liveEsp?.t_cold !== undefined
              ? (Number(liveEsp.t_hot) - Number(liveEsp.t_cold)).toFixed(2)
              : "--"}
            <span className="metric-unit">°C</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Ambient (DHT11): {liveEsp?.t_amb !== undefined ? Number(liveEsp.t_amb).toFixed(1) : "--"} °C ({humidity}% RH)
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Live Burn Rate (Est.)</div>
          <div className="metric-value" style={{ color: "#eab308" }}>
            {liveEsp?.p !== undefined
              ? ((Number(liveEsp.p) / 1000) * (tariff?.current_rate || 8.5)).toFixed(3)
              : "0.000"}
            <span className="metric-unit">₹/hr</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Bus: {liveEsp?.v !== undefined ? Number(liveEsp.v).toFixed(2) : "--"}V · {liveEsp?.i !== undefined ? Number(liveEsp.i).toFixed(2) : "--"}A
          </div>
        </div>
      </div>

      {/* 24-Hour Tariff Clock & ToD Schedule Scrubber */}
      <TariffClockSlider
        tariff={tariff}
        runId={runId}
        currentPowerW={liveEsp?.p !== undefined ? Number(liveEsp.p) : (latestCycle?.power_w !== undefined ? Number(latestCycle.power_w) : 0)}
      />

      {/* Instrument Panels Grid */}
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
        {/* Firmware & Safety Status */}
        <div className="instrument-section">
          <div className="section-header">Firmware & Safety Link State</div>
          <div className="section-body">
            <table className="ruled-table">
              <tbody>
                <tr>
                  <td>Link State Machine</td>
                  <td className="mono">
                    <span
                      style={{
                        padding: "2px 6px",
                        backgroundColor: linkState === "CONNECTED" ? "var(--bg-ok)" : "var(--bg-fault)",
                        color: linkState === "CONNECTED" ? "var(--color-ok)" : "var(--color-fault)",
                        fontWeight: 600,
                        borderRadius: 2,
                      }}
                    >
                      {linkState}
                    </span>
                  </td>
                </tr>
                <tr>
                  <td>Sensor Fault Status</td>
                  <td className="mono" style={{ color: isFaulted ? "var(--color-fault)" : "var(--color-ok)" }}>
                    {isFaulted ? "FAULT DETECTED" : "NOMINAL (Zero Glitches)"}
                  </td>
                </tr>
                <tr>
                  <td>Chamber Relative Humidity</td>
                  <td className="mono">{humidity} % RH</td>
                </tr>
                <tr>
                  <td>Comfort Band Violations</td>
                  <td className="mono">
                    {(summary.comfort_violation_steps ?? summary.comfort_violations ?? 0) > 0 ? (
                      <span style={{ color: "var(--color-fault)" }}>
                        {summary.comfort_violation_steps ?? summary.comfort_violations} {summary.comfort_violation_steps ? "steps" : "min"}
                      </span>
                    ) : (
                      "0 min (Strict Compliance)"
                    )}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        {/* Thermal Grey-Box Model Status */}
        <div className="instrument-section">
          <div className="section-header">Thermal Grey-Box Model (1R1C)</div>
          <div className="section-body">
            <table className="ruled-table">
              <tbody>
                <tr>
                  <td>Model State</td>
                  <td className="mono">
                    {modelParams?.is_ready ? (
                      <span style={{ color: "var(--color-ok)", fontWeight: 600 }}>READY (Trusted)</span>
                    ) : (
                      <span style={{ color: "var(--color-warning)", fontWeight: 600 }}>WARMUP / PERSISTENCE FALLBACK</span>
                    )}
                  </td>
                </tr>
                <tr>
                  <td>Thermal Resistance R̂</td>
                  <td className="mono">{modelParams?.r_hat?.toFixed(4) ?? "--"} K/W</td>
                </tr>
                <tr>
                  <td>Thermal Capacitance Ĉ</td>
                  <td className="mono">{modelParams?.c_hat ? Math.round(modelParams.c_hat) : "--"} J/K</td>
                </tr>
                <tr>
                  <td>Internal Heat Gain Q̂int</td>
                  <td className="mono">{modelParams?.q_int_hat?.toFixed(2) ?? "--"} W</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
};
