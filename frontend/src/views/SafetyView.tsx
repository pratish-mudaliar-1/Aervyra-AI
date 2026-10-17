import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { CycleItem, RunRecord, RunSummary } from "../api/types";
import { SourceBadge } from "../components/SourceBadge";
import { NoData } from "../components/ErrorPanel";
import { useRun } from "../context/RunContext";
import { formatIST } from "../utils/format";

export const SafetyView: React.FC = () => {
  const { runId, setRunId, linkState, source } = useRun();
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [summary, setSummary] = useState<RunSummary | null>(null);
  const [cycles, setCycles] = useState<CycleItem[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    async function loadData() {
      setIsLoading(true);
      setError(null);
      try {
        const runsList = await api.getRuns();
        setRuns(runsList);

        const activeId = runId || (runsList.length > 0 ? runsList[0].run_id : null);
        if (activeId) {
          if (!runId) setRunId(activeId);
          const [sum, cyclesRes] = await Promise.all([
            api.getRunSummary(activeId).catch(() => null),
            api.getRunCycles(activeId, 150, 0).catch(() => null),
          ]);
          setSummary(sum);
          if (cyclesRes && Array.isArray(cyclesRes.cycles)) {
            setCycles(cyclesRes.cycles as CycleItem[]);
          }
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load safety supervisor telemetry.");
      } finally {
        setIsLoading(false);
      }
    }
    loadData();
  }, [runId]);

  if (isLoading && !summary) {
    return <div className="mono" style={{ padding: 24, color: "var(--text-muted)" }}>QUERYING SAFETY SUPERVISOR STATE...</div>;
  }

  if (error && !summary) {
    return <div className="error-panel">{error}</div>;
  }

  if (!summary) {
    return (
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
          <h2 style={{ margin: 0, fontSize: 18 }}>Safety Supervisor & Faults</h2>
        </div>
        <NoData message="No telemetry runs logged yet. Connect hardware or launch simulation to monitor safety interlocks." />
      </div>
    );
  }

  // Filter fault and clamp events
  const faultEvents = cycles.filter((c) => c.sensor_fault || !c.all_valid || (c.temp_c === 85.0 || c.temp_c === -127.0));
  const clampEvents = cycles.filter((c) => c.safety_clamp || (c.planned_duty !== undefined && c.planned_duty !== c.duty_cycle));

  return (
    <div>
      {/* View Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>Safety Supervisor & Faults</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Autonomous hardware safety interlocks, 3-state firmware link machine, and sensor health monitoring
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

      {/* Safety Interlock KPI Row */}
      <div className="metrics-row">
        <div className="metric-cell">
          <div className="metric-label">Firmware Link State</div>
          <div className="metric-value" style={{ fontSize: 18 }}>
            <span
              style={{
                color: linkState === "CONNECTED" ? "var(--color-ok)" : "var(--color-fault)",
                fontWeight: 600,
              }}
            >
              {linkState}
            </span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Heartbeat timeout: 15 seconds
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Safety Clamp Events</div>
          <div className="metric-value">
            {summary.safety_clamp_count ?? clampEvents.length}
            <span className="metric-unit">events</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Slew-rate & envelope limits
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Sensor Fault Invocations</div>
          <div className="metric-value">
            {summary.sensor_fault_count ?? faultEvents.length}
            <span className="metric-unit">events</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Out-of-bounds, 85°C & -127°C checks
          </div>
        </div>

        <div className="metric-cell">
          <div className="metric-label">Fail-Safe Protection</div>
          <div className="metric-value" style={{ fontSize: 18 }}>
            <span style={{ color: "var(--color-ok)", fontWeight: 600 }}>0W IDLE LOCK</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
            Hardware safe-state guarantee
          </div>
        </div>
      </div>

      {/* Link State Machine Diagram & Interlock Specs */}
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16, marginBottom: 16 }}>
        {/* State Machine Panel */}
        <div className="instrument-section">
          <div className="section-header">Firmware 3-State Link Machine Architecture</div>
          <div className="section-body">
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div
                style={{
                  border: linkState === "CONNECTED" ? "2px solid var(--color-ok)" : "1px solid var(--border-hairline)",
                  padding: "8px 12px",
                  background: linkState === "CONNECTED" ? "var(--bg-ok)" : "var(--bg-panel)",
                }}
              >
                <div style={{ fontWeight: 600, fontSize: 13, color: linkState === "CONNECTED" ? "var(--color-ok)" : "inherit" }}>
                  1. CONNECTED (Nominal Link)
                </div>
                <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                  Two-way heartbeat verified within 15s window. Closed-loop grey-box MPC solver actively guides PWM output.
                </div>
              </div>

              <div
                style={{
                  border: linkState === "HEARTBEAT_LOST" ? "2px solid var(--color-warning)" : "1px solid var(--border-hairline)",
                  padding: "8px 12px",
                  background: linkState === "HEARTBEAT_LOST" ? "var(--bg-warning)" : "var(--bg-panel)",
                }}
              >
                <div style={{ fontWeight: 600, fontSize: 13, color: linkState === "HEARTBEAT_LOST" ? "var(--color-warning)" : "inherit" }}>
                  2. HEARTBEAT_LOST (Degraded)
                </div>
                <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                  Heartbeat expired (&gt;15s). Controller suspends optimization and transitions to conservative deterministic idle.
                </div>
              </div>

              <div
                style={{
                  border: linkState === "LOCAL_THERMOSTAT" ? "2px solid var(--color-fault)" : "1px solid var(--border-hairline)",
                  padding: "8px 12px",
                  background: linkState === "LOCAL_THERMOSTAT" ? "var(--bg-fault)" : "var(--bg-panel)",
                }}
              >
                <div style={{ fontWeight: 600, fontSize: 13, color: linkState === "LOCAL_THERMOSTAT" ? "var(--color-fault)" : "inherit" }}>
                  3. LOCAL_THERMOSTAT (Autonomous Fallback)
                </div>
                <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                  Hard failure or prolonged disconnect. Firmware onboard hardwired bang-bang controller assumes exclusive control.
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Physical Sensor Guard Rules */}
        <div className="instrument-section">
          <div className="section-header">DS18B20 & Physical Validation Rules</div>
          <div className="section-body">
            <table className="ruled-table">
              <tbody>
                <tr>
                  <td>Absolute Physical Temperature Limits</td>
                  <td className="mono">-40.0 °C to +85.0 °C</td>
                </tr>
                <tr>
                  <td>DS18B20 Power-on Reset Marker</td>
                  <td className="mono" style={{ color: "var(--color-fault)" }}>85.00 °C (Discarded)</td>
                </tr>
                <tr>
                  <td>Open-Circuit Disconnected Wire Marker</td>
                  <td className="mono" style={{ color: "var(--color-fault)" }}>-127.00 °C (Fault)</td>
                </tr>
                <tr>
                  <td>Maximum Permissible Step ΔT</td>
                  <td className="mono">± 2.0 K per 10s step</td>
                </tr>
                <tr>
                  <td>High-Temp Thermal Emergency Trip</td>
                  <td className="mono" style={{ color: "var(--color-fault)" }}>&gt; 45.0 °C → 0W immediate</td>
                </tr>
                <tr>
                  <td>Actuator Maximum Slew Rate</td>
                  <td className="mono">20 % PWM change / step</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Interlock Event Log */}
      <div className="instrument-section" style={{ marginBottom: 16 }}>
        <div className="section-header">Supervisor Intervention Log (Active Run)</div>
        <div className="section-body">
          {clampEvents.length === 0 && faultEvents.length === 0 ? (
            <div style={{ padding: "16px 0", textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
              Zero safety supervisor trips or clamp interventions logged in this run. Telemetry is fully nominal.
            </div>
          ) : (
            <table className="ruled-table">
              <thead>
                <tr>
                  <th>Step #</th>
                  <th>Timestamp</th>
                  <th>Indoor Temp</th>
                  <th>Executed Duty</th>
                  <th>Supervisor Action</th>
                </tr>
              </thead>
              <tbody>
                {[...faultEvents, ...clampEvents].slice(0, 10).map((ev, idx) => (
                  <tr key={idx}>
                    <td className="mono">#{ev.step_id}</td>
                    <td className="mono">{formatIST(ev.ts, { timeOnly: true })}</td>
                    <td className="mono">{ev.temp_c !== null ? `${ev.temp_c.toFixed(2)} °C` : "--"}</td>
                    <td className="mono">{(ev.duty_cycle * 100).toFixed(0)} %</td>
                    <td>
                      {ev.sensor_fault ? (
                        <span style={{ color: "var(--color-fault)", fontWeight: 600 }}>CRITICAL SENSOR FAULT DETECTED</span>
                      ) : !ev.all_valid ? (
                        <span style={{ color: "var(--color-fault)" }}>READING REJECTED (Out of Range)</span>
                      ) : (
                        <span style={{ color: "var(--color-warning)" }}>ACTUATOR SLEW CLAMPED</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
};
