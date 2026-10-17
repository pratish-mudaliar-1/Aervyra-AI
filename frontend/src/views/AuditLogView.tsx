import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { AuditLogItem } from "../api/types";
import { SourceBadge } from "../components/SourceBadge";
import { useAuth } from "../context/AuthContext";
import { useRun } from "../context/RunContext";
import { formatIST } from "../utils/format";

export const AuditLogView: React.FC = () => {
  const { user, hasRole } = useAuth();
  const { source } = useRun();

  const [entries, setEntries] = useState<AuditLogItem[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [limit] = useState<number>(50);
  const [offset, setOffset] = useState<number>(0);
  const [actionFilter, setActionFilter] = useState<string>("");
  const [userFilter, setUserFilter] = useState<string>("");
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const isAdmin = hasRole("admin");

  useEffect(() => {
    if (isAdmin) {
      loadAuditLog();
    }
  }, [offset, actionFilter, userFilter, isAdmin]);

  async function loadAuditLog() {
    setIsLoading(true);
    setError(null);
    try {
      const res = await api.getAuditLog({
        limit,
        offset,
        action: actionFilter || undefined,
        user_id: userFilter || undefined,
      });
      setEntries(res.entries || (res as unknown as { items: AuditLogItem[] }).items || []);
      setTotal(res.total || 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load audit log.");
    } finally {
      setIsLoading(false);
    }
  }

  return (
    <div>
      {/* View Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>Append-Only Audit Log</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Cryptographically sealed, tamper-proof security log (read-only; records cannot be altered or removed)
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Role: {user?.role}</span>
          <SourceBadge source={source} />
        </div>
      </div>

      {!isAdmin ? (
        <div className="error-panel">
          <strong>Access Restricted:</strong> Audit log inspection requires <strong>admin</strong> role. 
          Your current assigned role is <strong>{user?.role}</strong>.
        </div>
      ) : (
        <div>
          {/* Tamper-Proof Banner */}
          <div
            className="notice-panel"
            style={{
              borderLeft: "4px solid var(--color-primary)",
              marginBottom: 16,
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
            }}
          >
            <div>
              <strong>Security Protocol:</strong> Every security event, user authentication, role alteration, model refit, and dataset upload is permanently stamped in SQLite. Zero deletion API exists.
            </div>
            <div className="mono" style={{ fontSize: 12, fontWeight: 600 }}>
              {total} ENTRIES RECORDED
            </div>
          </div>

          {/* Filter Bar */}
          <div className="instrument-section" style={{ padding: "12px 16px", marginBottom: 16 }}>
            <div style={{ display: "flex", gap: 16, alignItems: "center", flexWrap: "wrap" }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <label style={{ fontSize: 12 }}>Filter Action:</label>
                <input
                  type="text"
                  className="input-field"
                  placeholder="e.g. login, refit, upload"
                  value={actionFilter}
                  onChange={(e) => {
                    setActionFilter(e.target.value);
                    setOffset(0);
                  }}
                  style={{ width: 180 }}
                />
              </div>

              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <label style={{ fontSize: 12 }}>Filter User:</label>
                <input
                  type="text"
                  className="input-field"
                  placeholder="e.g. admin"
                  value={userFilter}
                  onChange={(e) => {
                    setUserFilter(e.target.value);
                    setOffset(0);
                  }}
                  style={{ width: 140 }}
                />
              </div>

              <button
                onClick={() => {
                  setActionFilter("");
                  setUserFilter("");
                  setOffset(0);
                }}
                className="btn-secondary"
                style={{ fontSize: 12 }}
              >
                Clear Filters
              </button>

              <button onClick={loadAuditLog} className="btn-primary" style={{ fontSize: 12, marginLeft: "auto" }}>
                Refresh Log
              </button>
            </div>
          </div>

          {error && <div className="error-panel" style={{ marginBottom: 16 }}>{error}</div>}

          {/* Paged Table */}
          <div className="instrument-section" style={{ marginBottom: 16 }}>
            <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Security Event Trail</span>
              <span className="mono" style={{ fontSize: 11 }}>
                Showing {offset + 1}–{Math.min(total, offset + limit)} of {total}
              </span>
            </div>
            <div className="section-body">
              {isLoading && entries.length === 0 ? (
                <div className="mono" style={{ padding: 20, color: "var(--text-muted)" }}>QUERYING TAMPER-PROOF AUDIT TRAIL...</div>
              ) : entries.length === 0 ? (
                <div style={{ padding: "20px 0", textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
                  No audit entries matching filter criteria.
                </div>
              ) : (
                <table className="ruled-table">
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>Timestamp (UTC)</th>
                      <th>User</th>
                      <th>Role</th>
                      <th>Action</th>
                      <th>Target</th>
                      <th>Context</th>
                      <th>IP</th>
                      <th>Status</th>
                      <th>Details</th>
                    </tr>
                  </thead>
                  <tbody>
                    {entries.map((item) => (
                      <React.Fragment key={item.id}>
                        <tr>
                          <td className="mono">#{item.id}</td>
                          <td className="mono" style={{ fontSize: 11 }}>{formatIST(item.ts)}</td>
                          <td className="mono" style={{ fontWeight: 600 }}>{item.username}</td>
                          <td className="mono" style={{ fontSize: 11 }}>{item.role}</td>
                          <td className="mono" style={{ fontWeight: 500 }}>{item.action}</td>
                          <td className="mono" style={{ fontSize: 11 }}>{item.target}</td>
                          <td>
                            <span
                              style={{
                                padding: "2px 4px",
                                fontSize: 10,
                                fontWeight: 600,
                                backgroundColor: item.source_context === "hardware" ? "var(--bg-hardware)" : "var(--bg-panel)",
                                color: item.source_context === "hardware" ? "var(--color-hardware)" : "var(--text-muted)",
                              }}
                            >
                              {item.source_context ? item.source_context.toUpperCase() : "SYSTEM"}
                            </span>
                          </td>
                          <td className="mono" style={{ fontSize: 11 }}>{item.ip || "local"}</td>
                          <td>
                            {item.success ? (
                              <span style={{ color: "var(--color-ok)", fontSize: 11, fontWeight: 600 }}>SUCCESS</span>
                            ) : (
                              <span style={{ color: "var(--color-fault)", fontSize: 11, fontWeight: 600 }}>FAIL</span>
                            )}
                          </td>
                          <td>
                            <button
                              onClick={() => setExpandedId(expandedId === item.id ? null : item.id)}
                              className="btn-secondary"
                              style={{ fontSize: 10, padding: "2px 6px" }}
                            >
                              {expandedId === item.id ? "Hide" : "Inspect"}
                            </button>
                          </td>
                        </tr>

                        {expandedId === item.id && (
                          <tr>
                            <td colSpan={10} style={{ background: "var(--bg-panel)", padding: "8px 16px" }}>
                              <pre
                                className="mono"
                                style={{
                                  fontSize: 11,
                                  margin: 0,
                                  whiteSpace: "pre-wrap",
                                  color: "var(--text-main)",
                                }}
                              >
                                {JSON.stringify(item.details, null, 2)}
                              </pre>
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    ))}
                  </tbody>
                </table>
              )}

              {/* Pagination controls */}
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 14 }}>
                <button
                  disabled={offset === 0}
                  onClick={() => setOffset((prev) => Math.max(0, prev - limit))}
                  className="btn-secondary"
                  style={{ fontSize: 12 }}
                >
                  ← Previous 50
                </button>
                <span className="mono" style={{ fontSize: 12 }}>
                  Page {Math.floor(offset / limit) + 1} of {Math.max(1, Math.ceil(total / limit))}
                </span>
                <button
                  disabled={offset + limit >= total}
                  onClick={() => setOffset((prev) => prev + limit)}
                  className="btn-secondary"
                  style={{ fontSize: 12 }}
                >
                  Next 50 →
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
