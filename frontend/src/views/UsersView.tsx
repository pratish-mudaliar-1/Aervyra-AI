import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { Role } from "../api/types";
import { SourceBadge } from "../components/SourceBadge";
import { useAuth } from "../context/AuthContext";
import { useRun } from "../context/RunContext";

interface UserRecord {
  id: number;
  username: string;
  role: Role;
  is_active: boolean;
  created_at: string;
  last_login: string | null;
  is_locked: boolean;
}

interface SystemFlags {
  guest_viewer_enabled: boolean;
  hardware_source_enabled: boolean;
}

export const UsersView: React.FC = () => {
  const { user, hasRole } = useAuth();
  const { source } = useRun();

  const [users, setUsers] = useState<UserRecord[]>([]);
  const [flags, setFlags] = useState<SystemFlags | null>(null);
  const [newUsername, setNewUsername] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<Role>("viewer");
  const [isCreating, setIsCreating] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const isAdmin = hasRole("admin");

  useEffect(() => {
    loadData();
  }, []);

  async function loadData() {
    setIsLoading(true);
    setError(null);
    try {
      const [uList, sysFlags] = await Promise.all([
        api.getUsers() as Promise<UserRecord[]>,
        api.getSystemFlags(),
      ]);
      setUsers(uList || []);
      setFlags(sysFlags);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load user administration data.");
    } finally {
      setIsLoading(false);
    }
  }

  async function handleCreateUser(e: React.FormEvent) {
    e.preventDefault();
    if (!newUsername || !newPassword) return;

    setIsCreating(true);
    setStatusMessage(`Provisioning account for ${newUsername}...`);
    setError(null);
    try {
      await api.createUser(newUsername, newPassword, newRole);
      setStatusMessage(`Account '${newUsername}' with role '${newRole}' successfully provisioned.`);
      setNewUsername("");
      setNewPassword("");
      setNewRole("viewer");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "User creation failed.");
      setStatusMessage(null);
    } finally {
      setIsCreating(false);
    }
  }

  async function handleRoleChange(username: string, role: Role) {
    setError(null);
    try {
      await api.updateUserRole(username, role);
      setStatusMessage(`Role for '${username}' updated to '${role}'.`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update user role.");
    }
  }

  async function handleDeactivate(username: string) {
    if (!confirm(`Are you sure you want to deactivate account '${username}'?`)) return;
    setError(null);
    try {
      await api.deactivateUser(username);
      setStatusMessage(`Account '${username}' has been deactivated.`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to deactivate user.");
    }
  }

  async function handleToggleGuest(enabled: boolean) {
    setError(null);
    try {
      await api.setGuestFlag(enabled);
      setFlags((prev) => prev ? { ...prev, guest_viewer_enabled: enabled } : null);
      setStatusMessage(`Guest viewer access ${enabled ? "ENABLED" : "DISABLED"}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to toggle guest flag.");
    }
  }

  async function handleToggleHardware(enabled: boolean) {
    setError(null);
    try {
      await api.setHardwareFlag(enabled);
      setFlags((prev) => prev ? { ...prev, hardware_source_enabled: enabled } : null);
      setStatusMessage(`Hardware data source ${enabled ? "ENABLED" : "DISABLED"}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to toggle hardware flag.");
    }
  }

  return (
    <div>
      {/* View Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>User Administration</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            RBAC role assignment, account lifecycle management, and global system flags
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Logged in as: {user?.username} ({user?.role})</span>
          <SourceBadge source={source} />
        </div>
      </div>

      {!isAdmin ? (
        <div className="error-panel">
          <strong>Access Restricted:</strong> User administration requires <strong>admin</strong> role. 
          Your current assigned role is <strong>{user?.role}</strong>.
        </div>
      ) : (
        <div>
          {/* Status and Error banners */}
          {statusMessage && (
            <div className="notice-panel" style={{ marginBottom: 16, fontSize: 12 }}>
              {statusMessage}
            </div>
          )}

          {error && (
            <div className="error-panel" style={{ marginBottom: 16, fontSize: 12 }}>
              {error}
            </div>
          )}

          {/* System Flags Panel */}
          {flags && (
            <div className="instrument-section" style={{ marginBottom: 16 }}>
              <div className="section-header">Global System Security Flags</div>
              <div className="section-body" style={{ display: "flex", gap: 24, alignItems: "center" }}>
                <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer", fontSize: 13 }}>
                  <input
                    type="checkbox"
                    checked={flags.guest_viewer_enabled}
                    onChange={(e) => handleToggleGuest(e.target.checked)}
                  />
                  <span>
                    <strong>Guest Viewer Access:</strong> {flags.guest_viewer_enabled ? "Enabled" : "Disabled"} (Public judge view without credentials)
                  </span>
                </label>

                <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer", fontSize: 13 }}>
                  <input
                    type="checkbox"
                    checked={flags.hardware_source_enabled}
                    onChange={(e) => handleToggleHardware(e.target.checked)}
                  />
                  <span>
                    <strong>Physical Hardware Source:</strong> {flags.hardware_source_enabled ? "Enabled" : "Disabled"} (Live chamber / bench ingest)
                  </span>
                </label>
              </div>
            </div>
          )}

          {/* User Provisioning Form */}
          <div className="instrument-section" style={{ marginBottom: 16 }}>
            <div className="section-header">Provision New User Account</div>
            <div className="section-body">
              <form onSubmit={handleCreateUser} style={{ display: "flex", flexWrap: "wrap", gap: 14, alignItems: "flex-end" }}>
                <div>
                  <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Username:</label>
                  <input
                    type="text"
                    className="input-field"
                    value={newUsername}
                    onChange={(e) => setNewUsername(e.target.value)}
                    placeholder="e.g. j_doe"
                    required
                    style={{ width: 180 }}
                  />
                </div>

                <div>
                  <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Password (≥8 characters):</label>
                  <input
                    type="password"
                    className="input-field"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder="••••••••"
                    required
                    style={{ width: 180 }}
                  />
                </div>

                <div>
                  <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Assigned Role:</label>
                  <select
                    className="select-field"
                    value={newRole}
                    onChange={(e) => setNewRole(e.target.value as Role)}
                  >
                    <option value="viewer">Viewer (Read-only)</option>
                    <option value="operator">Operator (Simulations)</option>
                    <option value="engineer">Engineer (Imports & Models)</option>
                    <option value="admin">Admin (Full Control)</option>
                  </select>
                </div>

                <button
                  type="submit"
                  disabled={isCreating || !newUsername || newPassword.length < 8}
                  className="btn-primary"
                  style={{ minWidth: 140 }}
                >
                  {isCreating ? "Provisioning..." : "Create Account"}
                </button>
              </form>
            </div>
          </div>

          {/* Accounts List Table */}
          <div className="instrument-section" style={{ marginBottom: 16 }}>
            <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Registered System Accounts ({users.length})</span>
              <button onClick={loadData} className="btn-secondary" style={{ fontSize: 11, padding: "2px 8px" }}>
                Refresh
              </button>
            </div>
            <div className="section-body">
              {isLoading && users.length === 0 ? (
                <div className="mono" style={{ padding: 16, color: "var(--text-muted)" }}>LOADING USER DIRECTORY...</div>
              ) : (
                <table className="ruled-table">
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>Username</th>
                      <th>Current Role</th>
                      <th>Active Status</th>
                      <th>Locked</th>
                      <th>Created</th>
                      <th>Last Login</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {users.map((u) => (
                      <tr key={u.id}>
                        <td className="mono">#{u.id}</td>
                        <td className="mono" style={{ fontWeight: 600 }}>{u.username}</td>
                        <td>
                          <select
                            className="select-field"
                            value={u.role}
                            onChange={(e) => handleRoleChange(u.username, e.target.value as Role)}
                            style={{ fontSize: 11, padding: "2px 6px" }}
                            disabled={u.username === user?.username}
                          >
                            <option value="viewer">viewer</option>
                            <option value="operator">operator</option>
                            <option value="engineer">engineer</option>
                            <option value="admin">admin</option>
                          </select>
                        </td>
                        <td>
                          {u.is_active ? (
                            <span style={{ color: "var(--color-ok)", fontSize: 11, fontWeight: 600 }}>ACTIVE</span>
                          ) : (
                            <span style={{ color: "var(--color-fault)", fontSize: 11 }}>DEACTIVATED</span>
                          )}
                        </td>
                        <td>
                          {u.is_locked ? (
                            <span style={{ color: "var(--color-fault)", fontSize: 11 }}>LOCKED (5+ Failures)</span>
                          ) : (
                            <span style={{ color: "var(--text-muted)", fontSize: 11 }}>Normal</span>
                          )}
                        </td>
                        <td className="mono" style={{ fontSize: 11 }}>{u.created_at.slice(0, 10)}</td>
                        <td className="mono" style={{ fontSize: 11 }}>{u.last_login ? u.last_login.slice(0, 16) : "Never"}</td>
                        <td>
                          {u.username !== user?.username && u.is_active && (
                            <button
                              onClick={() => handleDeactivate(u.username)}
                              className="btn-secondary"
                              style={{ fontSize: 11, padding: "2px 6px", color: "var(--color-fault)" }}
                            >
                              Deactivate
                            </button>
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
      )}
    </div>
  );
};
