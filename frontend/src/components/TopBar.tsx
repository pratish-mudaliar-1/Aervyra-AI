import React from "react";
import { useAuth } from "../context/AuthContext";
import { useRun } from "../context/RunContext";
import { SourceBadge } from "./SourceBadge";

export const TopBar: React.FC = () => {
  const { user, logout } = useAuth();
  const { runId, source, linkState } = useRun();

  const linkClass =
    linkState === "CONNECTED"
      ? "connected"
      : linkState === "HEARTBEAT_LOST"
      ? "heartbeat-lost"
      : "local-thermostat";

  return (
    <header className="top-bar">
      <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ color: "var(--text-muted)", fontSize: 11, textTransform: "uppercase" }}>Run:</span>
          <span className="mono" style={{ fontWeight: 600 }}>{runId || "None"}</span>
        </div>

        <SourceBadge source={source} />

        <div className="link-state" title={`Firmware Link State: ${linkState}`}>
          <span className={`link-dot ${linkClass}`} />
          <span>{linkState}</span>
        </div>
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
        {user?.is_guest && (
          <span
            style={{
              padding: "2px 8px",
              backgroundColor: "#E2E1DC",
              border: "1px solid var(--border-dark)",
              borderRadius: 2,
              fontSize: 11,
              fontWeight: 600,
            }}
          >
            Guest, read-only
          </span>
        )}

        {user ? (
          <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <span style={{ fontSize: 13 }}>
              <strong>{user.username}</strong>{" "}
              <span style={{ color: "var(--text-muted)" }}>({user.role})</span>
            </span>
            <button
              onClick={logout}
              className="btn-secondary"
              style={{ padding: "3px 8px", fontSize: 12 }}
            >
              Logout
            </button>
          </div>
        ) : (
          <span style={{ color: "var(--text-muted)", fontSize: 13 }}>Unauthenticated</span>
        )}
      </div>
    </header>
  );
};
