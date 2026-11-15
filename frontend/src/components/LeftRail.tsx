import React from "react";
import { Role } from "../api/types";
import { useAuth } from "../context/AuthContext";

export interface NavRoute {
  id: string;
  label: string;
  minRole: Role;
}

export const NAV_ROUTES: NavRoute[] = [
  { id: "overview", label: "Overview", minRole: "viewer" },
  { id: "live", label: "Live Run", minRole: "viewer" },
  { id: "decision", label: "Decision", minRole: "viewer" },
  { id: "model", label: "Model & M&V", minRole: "viewer" },
  { id: "cost", label: "Cost & Energy", minRole: "viewer" },
  { id: "safety", label: "Safety & Faults", minRole: "viewer" },
  { id: "evidence", label: "Evidence & Tiers", minRole: "viewer" },
  { id: "replay", label: "Replay Scrubber", minRole: "viewer" },
  { id: "experiments", label: "Experiments", minRole: "operator" },
  { id: "heatmaps", label: "Heatmaps", minRole: "viewer" },
  // Spatial 3D disabled in hardware adaptation (sensors are functional, not spatial)
  // { id: "spatial", label: "Spatial 3D", minRole: "viewer" },
  { id: "import", label: "Data Import", minRole: "engineer" },
  { id: "users", label: "User Accounts", minRole: "admin" },
  { id: "audit", label: "Audit Log", minRole: "admin" },
];

export const LeftRail: React.FC<{
  currentRoute: string;
  onRouteChange: (id: string) => void;
}> = ({ currentRoute, onRouteChange }) => {
  const { hasRole } = useAuth();

  return (
    <nav className="left-rail">
      <div className="nav-brand">AERVYRA CONSOLE</div>
      <ul className="nav-links">
        {NAV_ROUTES.map((item) => {
          const allowed = hasRole(item.minRole);
          // Hides controls above user role, or shows disabled if intended
          if (!allowed) {
            return (
              <li key={item.id}>
                <span
                  className="nav-item disabled"
                  title={`Requires ${item.minRole} role`}
                >
                  {item.label}
                </span>
              </li>
            );
          }

          const isActive = currentRoute === item.id;
          return (
            <li key={item.id}>
              <a
                href={`#${item.id}`}
                className={`nav-item ${isActive ? "active" : ""}`}
                onClick={(e) => {
                  e.preventDefault();
                  onRouteChange(item.id);
                }}
              >
                {item.label}
              </a>
            </li>
          );
        })}
      </ul>
      <div style={{ padding: "12px 16px", borderTop: "1px solid var(--border-line)", fontSize: 11, color: "var(--text-dim)" }}>
        Aavishkar 2026<br />Aervyra v1.0.0
      </div>
    </nav>
  );
};
