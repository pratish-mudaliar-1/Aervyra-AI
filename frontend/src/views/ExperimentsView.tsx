import React, { useState } from "react";
import { api } from "../api/client";
import { SourceBadge } from "../components/SourceBadge";
import { useAuth } from "../context/AuthContext";
import { useRun } from "../context/RunContext";
import { formatIST } from "../utils/format";

export const ExperimentsView: React.FC = () => {
  const { hasRole, user } = useAuth();
  const { setRunId } = useRun();

  const [token, setToken] = useState<string | null>(null);
  const [tokenExpiresAt, setTokenExpiresAt] = useState<string | null>(null);
  const [steps, setSteps] = useState<number>(60);
  const [ambientTempC, setAmbientTempC] = useState<number>(32.0);
  const [isRequestingToken, setIsRequestingToken] = useState(false);
  const [isLaunching, setIsLaunching] = useState(false);
  const [activeExperimentId, setActiveExperimentId] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const canOperate = hasRole("operator");

  async function handleRequestToken() {
    setError(null);
    setIsRequestingToken(true);
    setStatusMessage("Requesting ephemeral confirmation token from safety interlock...");
    try {
      const res = await api.requestExperimentToken();
      setToken(res.token);
      setTokenExpiresAt(res.expires_at);
      setStatusMessage("Single-use token issued. Review parameters and confirm execution.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to obtain experiment token.");
      setStatusMessage(null);
    } finally {
      setIsRequestingToken(false);
    }
  }

  async function handleLaunchExperiment(e: React.FormEvent) {
    e.preventDefault();
    if (!token) return;

    setError(null);
    setIsLaunching(true);
    setStatusMessage("Launching isolated background simulation worker...");
    try {
      const res = await api.startExperiment(token, steps, ambientTempC);
      setActiveExperimentId(res.experiment_id);
      setRunId(res.experiment_id);
      setStatusMessage(
        `Simulation '${res.experiment_id}' successfully initiated (${res.steps} steps @ ${ambientTempC}°C ambient). Telemetry is streaming to Live Run.`
      );
      setToken(null);
      setTokenExpiresAt(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to launch simulation.");
      setStatusMessage(null);
    } finally {
      setIsLaunching(false);
    }
  }

  async function handleStopExperiment() {
    if (!activeExperimentId) return;
    setStatusMessage(`Stopping active simulation '${activeExperimentId}'...`);
    try {
      await api.stopExperiment(activeExperimentId);
      setStatusMessage(`Simulation '${activeExperimentId}' halted successfully.`);
      setActiveExperimentId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to stop simulation.");
    }
  }

  return (
    <div>
      {/* View Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>Simulated Experiments</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Two-step token-confirmed simulation launch (Hardware actuation strictly prohibited)
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Role: {user?.role}</span>
          <SourceBadge source="SIMULATOR" />
        </div>
      </div>

      {/* Zero Actuation Security Notice */}
      <div
        className="notice-panel"
        style={{
          borderLeft: "4px solid var(--color-warning)",
          marginBottom: 16,
        }}
      >
        <strong>Safety Guard Invariant:</strong> The Aervyra Operator Console can only spawn <em>SIMULATED</em> experiments in an isolated worker thread. 
        Hardware actuation is completely disabled and returning 403 Forbidden across all API endpoints. No physical device will ever be actuated from this interface.
      </div>

      {/* Role Gate Check */}
      {!canOperate ? (
        <div className="error-panel">
          <strong>Access Restricted:</strong> Simulated experiment operations require <strong>operator</strong> role or higher. 
          Your current assigned role is <strong>{user?.role}</strong>. Please contact an administrator to request operator credentials.
        </div>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
          {/* Step 1: Request Confirmation Token */}
          <div className="instrument-section">
            <div className="section-header">Step 1: Cryptographic Confirmation Token</div>
            <div className="section-body">
              <div style={{ fontSize: 12, lineHeight: 1.6, marginBottom: 14 }}>
                To prevent accidental experiment execution or concurrent worker contention, a single-use cryptographically signed token must be requested prior to launching.
              </div>

              {!token ? (
                <button
                  onClick={handleRequestToken}
                  disabled={isRequestingToken}
                  className="btn-primary"
                  style={{ width: "100%", padding: "8px 16px" }}
                >
                  {isRequestingToken ? "Requesting Token..." : "Request Simulation Token"}
                </button>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div style={{ fontSize: 11, color: "var(--color-ok)", fontWeight: 600 }}>
                    ACTIVE TOKEN GRANTED (5-Minute Expiry)
                  </div>
                  <div
                    className="mono"
                    style={{
                      background: "var(--bg-main)",
                      padding: "8px 12px",
                      border: "1px solid var(--border-hairline)",
                      fontSize: 11,
                      wordBreak: "break-all",
                    }}
                  >
                    {token}
                  </div>
                  <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    Expires at: {tokenExpiresAt ? formatIST(tokenExpiresAt, { timeOnly: true }) : "--"}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Step 2: Configure & Launch */}
          <div className="instrument-section">
            <div className="section-header">Step 2: Simulation Parameters & Launch</div>
            <div className="section-body">
              <form onSubmit={handleLaunchExperiment} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                <div>
                  <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>
                    Simulation Duration (Steps @ 10s per step):
                  </label>
                  <input
                    type="number"
                    className="input-field"
                    min={10}
                    max={360}
                    value={steps}
                    onChange={(e) => setSteps(Number(e.target.value))}
                    style={{ width: "100%" }}
                  />
                  <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                    {steps} steps = {((steps * 10) / 60).toFixed(1)} minutes of simulated thermal mass dynamics
                  </div>
                </div>

                <div>
                  <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>
                    Ambient Exterior Temperature (°C):
                  </label>
                  <input
                    type="number"
                    className="input-field"
                    step="0.5"
                    min={15.0}
                    max={48.0}
                    value={ambientTempC}
                    onChange={(e) => setAmbientTempC(Number(e.target.value))}
                    style={{ width: "100%" }}
                  />
                  <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                    Drives heat infiltration into enclosure based on fitted thermal resistance R̂
                  </div>
                </div>

                <button
                  type="submit"
                  disabled={!token || isLaunching}
                  className="btn-primary"
                  style={{
                    width: "100%",
                    padding: "8px 16px",
                    backgroundColor: token ? "var(--color-primary)" : "var(--border-hairline)",
                    cursor: token ? "pointer" : "not-allowed",
                  }}
                >
                  {isLaunching ? "Initiating Worker..." : "Confirm & Launch Simulation"}
                </button>
              </form>
            </div>
          </div>
        </div>
      )}

      {/* Active Experiment Monitor */}
      {activeExperimentId && (
        <div className="instrument-section" style={{ marginTop: 16 }}>
          <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
            <span>Active Worker Process</span>
            <span style={{ color: "var(--color-ok)", fontWeight: 600 }}>RUNNING</span>
          </div>
          <div className="section-body" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <div>
              <div style={{ fontSize: 13 }}>
                Experiment ID: <span className="mono" style={{ fontWeight: 600 }}>{activeExperimentId}</span>
              </div>
              <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                Simulating closed-loop 1R1C model with MPC optimization. View live stream in <em>Live Run</em> screen.
              </div>
            </div>
            <button
              onClick={handleStopExperiment}
              className="btn-secondary"
              style={{ color: "var(--color-fault)", borderColor: "var(--color-fault)" }}
            >
              Halt Experiment
            </button>
          </div>
        </div>
      )}

      {/* Status & Error Alerts */}
      {statusMessage && (
        <div className="notice-panel" style={{ marginTop: 16, fontSize: 12 }}>
          {statusMessage}
        </div>
      )}

      {error && (
        <div className="error-panel" style={{ marginTop: 16, fontSize: 12 }}>
          {error}
        </div>
      )}
    </div>
  );
};
