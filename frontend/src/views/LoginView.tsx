import React, { useState } from "react";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../api/client";

export const LoginView: React.FC = () => {
  const { login } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!username || !password) return;
    setErrorMsg(null);
    setIsSubmitting(true);

    try {
      await login(username, password);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 423) {
          setErrorMsg(err.message || "Account is locked due to repeated failed login attempts.");
        } else if (err.status === 401) {
          setErrorMsg("Invalid username or password.");
        } else {
          setErrorMsg(err.message);
        }
      } else {
        setErrorMsg("Failed to connect to backend server.");
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        height: "100vh",
        backgroundColor: "var(--bg-main)",
      }}
    >
      <div
        className="instrument-section"
        style={{ width: "360px", maxWidth: "90vw", padding: "24px" }}
      >
        <div style={{ marginBottom: "20px", textAlign: "center" }}>
          <h2 style={{ margin: "0 0 6px 0", fontSize: "18px", letterSpacing: "0.5px" }}>
            AERVYRA OPERATOR CONSOLE
          </h2>
          <div style={{ fontSize: "12px", color: "var(--text-muted)" }}>
            Autonomous Micro-Climate Decision Platform
          </div>
        </div>

        {errorMsg && (
          <div className="error-panel" style={{ marginBottom: "16px", fontSize: "12px" }}>
            {errorMsg}
          </div>
        )}

        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
          <div>
            <label
              style={{ display: "block", fontSize: "12px", fontWeight: 600, marginBottom: "4px" }}
            >
              Username
            </label>
            <input
              type="text"
              autoComplete="username"
              className="input-field"
              style={{ width: "100%" }}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              disabled={isSubmitting}
              required
            />
          </div>

          <div>
            <label
              style={{ display: "block", fontSize: "12px", fontWeight: 600, marginBottom: "4px" }}
            >
              Password
            </label>
            <input
              type="password"
              autoComplete="current-password"
              className="input-field"
              style={{ width: "100%" }}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              disabled={isSubmitting}
              required
            />
          </div>

          <button
            type="submit"
            className="btn-primary"
            style={{ width: "100%", marginTop: "8px", padding: "8px" }}
            disabled={isSubmitting}
          >
            {isSubmitting ? "Authenticating..." : "Sign In"}
          </button>
        </form>

        <div style={{ marginTop: "24px", paddingTop: "12px", borderTop: "1px solid var(--border-line)", fontSize: "11px", color: "var(--text-dim)", textAlign: "center" }}>
          Physical Plant Actuation: Strict Zero-Authority Isolation
        </div>
      </div>
    </div>
  );
};
