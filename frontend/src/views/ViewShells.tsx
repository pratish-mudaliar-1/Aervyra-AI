import React from "react";
import { SourceBadge } from "../components/SourceBadge";
import { useRun } from "../context/RunContext";

interface ShellProps {
  title: string;
  minRole: string;
  description: string;
}

const ViewShell: React.FC<ShellProps> = ({ title, minRole, description }) => {
  const { source } = useRun();
  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>{title}</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{description}</div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Role: {minRole}+</span>
          <SourceBadge source={source} />
        </div>
      </div>

      <div className="instrument-section">
        <div className="section-header">Status & Data Interface</div>
        <div className="section-body">
          <div className="notice-panel">
            <strong>Engineering Instrument Panel</strong> — Ready to connect to active telemetry. All data is verified against backend contracts with zero actuation authority.
          </div>
        </div>
      </div>
    </div>
  );
};

export const OverviewView: React.FC = () => (
  <ViewShell title="System Overview" minRole="viewer" description="Live agent state, telemetry, comfort bounds, and fault indicators" />
);

export const LiveRunView: React.FC = () => (
  <ViewShell title="Live Run Telemetry" minRole="viewer" description="Time-aligned stacked charts, safety clamp events, and SSE real-time stream" />
);

export const DecisionView: React.FC = () => (
  <ViewShell title="Decision Breakdown" minRole="viewer" description="Optimization inputs, MPC solver trajectory, tariff pricing, and rule-based rationale" />
);

export const ModelView: React.FC = () => (
  <ViewShell title="Thermal Grey-Box Model & M&V" minRole="viewer" description="Fitted 1R1C parameters (R, C, Q_int), baselines, and versioned refitting" />
);

export const CostView: React.FC = () => (
  <ViewShell title="Cost & Energy Accounting" minRole="viewer" description="kWh, peak kW, and Rupee cost side by side vs modulating baseline" />
);

export const SafetyView: React.FC = () => (
  <ViewShell title="Safety Supervisor & Faults" minRole="viewer" description="3-state firmware link machine, emergency trips, and clamp event timelines" />
);

export const EvidenceView: React.FC = () => (
  <ViewShell title="Evidence Tiers & Validation" minRole="viewer" description="T1/T2/T3 status scorecard, test suite history, and limitations disclosure" />
);

export const ReplayView: React.FC = () => (
  <ViewShell title="Replay Scrubber" minRole="viewer" description="1x to 60x historical time-slider playback for demonstration without live bench" />
);

export const ExperimentsView: React.FC = () => (
  <ViewShell title="Simulated Experiments" minRole="operator" description="Two-step token-confirmed simulation launch (Hardware actuation prohibited)" />
);

export const HeatmapsView: React.FC = () => (
  <ViewShell title="Spatial-Temporal Heatmaps" minRole="viewer" description="2D hour-of-day vs run matrix, comfort-band deviations, and side-by-side compare mode" />
);

export const SpatialView: React.FC = () => (
  <ViewShell title="Spatial 3D Temperature Field" minRole="viewer" description="Three.js 3D chamber visualization, sensor positions, and LOOCV cross-validation" />
);

export const DataImportView: React.FC = () => (
  <ViewShell title="Sensor Data Import" minRole="engineer" description="CSV sensor dataset ingestion, physical validator checks, and rejected-row retention" />
);

export const UsersView: React.FC = () => (
  <ViewShell title="User Administration" minRole="admin" description="Account provisioning, RBAC role reassignment, guest viewer and hardware toggles" />
);

export const AuditLogView: React.FC = () => (
  <ViewShell title="Append-Only Audit Log" minRole="admin" description="Filterable, paged, tamper-proof security log (read-only; no modification)" />
);
