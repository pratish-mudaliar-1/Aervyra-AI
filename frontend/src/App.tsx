import React, { useState } from "react";
import { useAuth } from "./context/AuthContext";
import { LeftRail, NAV_ROUTES } from "./components/LeftRail";
import { TopBar } from "./components/TopBar";
import { LiveEspPanel } from "./components/LiveEspPanel";
import { LoginView } from "./views/LoginView";
import { OverviewView } from "./views/OverviewView";
import { LiveRunView } from "./views/LiveRunView";
import { ReplayView } from "./views/ReplayView";
import { DecisionView } from "./views/DecisionView";
import { ModelView } from "./views/ModelView";
import { CostView } from "./views/CostView";
import { SafetyView } from "./views/SafetyView";
import { EvidenceView } from "./views/EvidenceView";
import { ExperimentsView } from "./views/ExperimentsView";
import { DataImportView } from "./views/DataImportView";
import { UsersView } from "./views/UsersView";
import { AuditLogView } from "./views/AuditLogView";
import { HeatmapsView } from "./views/HeatmapsView";

export const App: React.FC = () => {
  const { user, isLoading, hasRole } = useAuth();
  const [currentRoute, setCurrentRoute] = useState("overview");

  if (isLoading) {
    return (
      <div style={{ display: "flex", justifyContent: "center", alignItems: "center", height: "100vh" }}>
        <div className="mono" style={{ fontSize: 13, color: "var(--text-muted)" }}>
          INITIALIZING AERVYRA CONSOLE...
        </div>
      </div>
    );
  }

  if (!user) {
    return <LoginView />;
  }

  const routeDef = NAV_ROUTES.find((r) => r.id === currentRoute);
  const isPermitted = routeDef ? hasRole(routeDef.minRole) : true;

  function renderView() {
    if (!isPermitted && routeDef) {
      return (
        <div className="error-panel" style={{ marginTop: 20 }}>
          <strong>Access Restricted</strong>
          <div style={{ marginTop: 6, fontSize: 13 }}>
            The <em>{routeDef.label}</em> instrument screen requires <strong>{routeDef.minRole}</strong> role or higher.
            Your current assigned role is <strong>{user?.role}</strong>.
          </div>
        </div>
      );
    }

    switch (currentRoute) {
      case "overview": return <OverviewView />;
      case "live": return <LiveRunView />;
      case "decision": return <DecisionView />;
      case "model": return <ModelView />;
      case "cost": return <CostView />;
      case "safety": return <SafetyView />;
      case "evidence": return <EvidenceView />;
      case "replay": return <ReplayView />;
      case "experiments": return <ExperimentsView />;
      case "heatmaps": return <HeatmapsView />;
      case "spatial":
        return (
          <div className="error-panel" style={{ marginTop: 20 }}>
            <strong>Spatial 3D Disabled</strong>
            <div style={{ marginTop: 6, fontSize: 13 }}>
              Spatial field interpolation is not available: bench sensors are functional (cold/hot/ambient), not spatially distributed.
            </div>
          </div>
        );
      case "import": return <DataImportView />;
      case "users": return <UsersView />;
      case "audit": return <AuditLogView />;
      default: return <OverviewView />;
    }
  }

  return (
    <div className="app-container">
      <LeftRail currentRoute={currentRoute} onRouteChange={setCurrentRoute} />
      <div className="main-viewport">
        <TopBar />
        <LiveEspPanel />
        <main className="content-pane">{renderView()}</main>
      </div>
    </div>
  );
};
