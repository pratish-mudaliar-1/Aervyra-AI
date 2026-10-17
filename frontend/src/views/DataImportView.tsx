import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { SourceBadge } from "../components/SourceBadge";
import { useAuth } from "../context/AuthContext";

interface ImportBatch {
  batch_id: string;
  uploader: string;
  uploaded_at: string;
  file_name: string;
  file_sha256: string;
  total_rows: number;
  accepted_rows: number;
  rejected_rows: number;
  source: string;
  is_active: boolean;
}

interface RejectedRow {
  row_index: number;
  raw_csv_line: string;
  rejection_reasons: string[];
}

interface ImportReport {
  batch_id: string;
  file_name: string;
  source: string;
  total_rows: number;
  accepted_rows: number;
  rejected_rows: number;
  rejection_rate_pct: number;
  rejected_samples: RejectedRow[];
}

export const DataImportView: React.FC = () => {
  const { hasRole, user } = useAuth();
  const [batches, setBatches] = useState<ImportBatch[]>([]);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [sourceType, setSourceType] = useState<"simulator" | "hardware">("simulator");
  const [isUploading, setIsUploading] = useState(false);
  const [selectedReport, setSelectedReport] = useState<ImportReport | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  const canImport = hasRole("engineer");

  useEffect(() => {
    loadBatches();
  }, []);

  async function loadBatches() {
    setIsLoading(true);
    setError(null);
    try {
      const res = (await api.getImports()) as ImportBatch[];
      setBatches(res || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load import batches.");
    } finally {
      setIsLoading(false);
    }
  }

  async function handleUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedFile) return;

    setIsUploading(true);
    setStatusMessage("Validating and ingesting sensor dataset rows...");
    setError(null);

    const formData = new FormData();
    formData.append("file", selectedFile);
    formData.append("source", sourceType);

    try {
      const res = await api.uploadImport(formData);
      setStatusMessage(
        `Batch '${res.batch_id}' successfully processed: ${res.accepted_rows} accepted, ${res.rejected_rows} rejected (${res.total_rows} total rows).`
      );
      setSelectedFile(null);
      await loadBatches();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Dataset upload failed.");
      setStatusMessage(null);
    } finally {
      setIsUploading(false);
    }
  }

  async function handleViewReport(batchId: string) {
    setError(null);
    try {
      const rep = (await api.getImportReport(batchId)) as ImportReport;
      setSelectedReport(rep);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load batch report.");
    }
  }

  async function handleDeactivate(batchId: string) {
    setError(null);
    try {
      await api.deactivateImport(batchId);
      await loadBatches();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to deactivate batch.");
    }
  }

  return (
    <div>
      {/* View Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>Sensor Data Import</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            CSV telemetry dataset ingestion, physical validator boundary checks, and rejected-row retention
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Role: {user?.role}</span>
          <SourceBadge source={sourceType === "hardware" ? "HARDWARE" : "SIMULATOR"} />
        </div>
      </div>

      {/* Role Protection Warning */}
      {!canImport ? (
        <div className="error-panel">
          <strong>Access Restricted:</strong> Sensor dataset import and physical validator ingestion requires <strong>engineer</strong> role or higher. 
          Your current assigned role is <strong>{user?.role}</strong>.
        </div>
      ) : (
        <div>
          {/* Upload Console */}
          <div className="instrument-section" style={{ marginBottom: 16 }}>
            <div className="section-header">Upload New Telemetry CSV Dataset</div>
            <div className="section-body">
              <form onSubmit={handleUpload} style={{ display: "flex", flexWrap: "wrap", gap: 16, alignItems: "flex-end" }}>
                <div>
                  <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>CSV Telemetry File:</label>
                  <input
                    type="file"
                    accept=".csv"
                    onChange={(e) => setSelectedFile(e.target.files ? e.target.files[0] : null)}
                    required
                    style={{ fontSize: 12 }}
                  />
                </div>

                <div>
                  <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Declared Data Source:</label>
                  <select
                    className="select-field"
                    value={sourceType}
                    onChange={(e) => setSourceType(e.target.value as "simulator" | "hardware")}
                  >
                    <option value="simulator">SIMULATOR (Synthetic Runs)</option>
                    <option value="hardware">HARDWARE (Physical Bench / Chamber)</option>
                  </select>
                </div>

                <button
                  type="submit"
                  disabled={isUploading || !selectedFile}
                  className="btn-primary"
                  style={{ minWidth: 160 }}
                >
                  {isUploading ? "Ingesting..." : "Upload & Validate CSV"}
                </button>
              </form>

              {statusMessage && (
                <div className="notice-panel" style={{ marginTop: 12, fontSize: 12 }}>
                  {statusMessage}
                </div>
              )}

              {error && (
                <div className="error-panel" style={{ marginTop: 12, fontSize: 12 }}>
                  {error}
                </div>
              )}
            </div>
          </div>

          {/* Historical Batches Table */}
          <div className="instrument-section" style={{ marginBottom: 16 }}>
            <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Uploaded Dataset Batches</span>
              <button onClick={loadBatches} className="btn-secondary" style={{ fontSize: 11, padding: "2px 8px" }}>
                Refresh
              </button>
            </div>
            <div className="section-body">
              {isLoading && batches.length === 0 ? (
                <div className="mono" style={{ padding: 16, color: "var(--text-muted)" }}>LOADING IMPORT BATCHES...</div>
              ) : batches.length === 0 ? (
                <div style={{ padding: "16px 0", textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
                  No sensor datasets uploaded yet. Choose a CSV file above to ingest.
                </div>
              ) : (
                <table className="ruled-table">
                  <thead>
                    <tr>
                      <th>Batch ID</th>
                      <th>File Name</th>
                      <th>Source</th>
                      <th>Accepted / Total</th>
                      <th>Rejected</th>
                      <th>Uploader</th>
                      <th>Status</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batches.map((b) => (
                      <tr key={b.batch_id}>
                        <td className="mono" style={{ fontWeight: 600 }}>{b.batch_id}</td>
                        <td style={{ fontSize: 12 }}>{b.file_name}</td>
                        <td>
                          <span
                            style={{
                              padding: "2px 6px",
                              backgroundColor: b.source.toUpperCase() === "HARDWARE" ? "var(--bg-hardware)" : "var(--bg-sim)",
                              color: b.source.toUpperCase() === "HARDWARE" ? "var(--color-hardware)" : "var(--color-sim)",
                              fontWeight: 600,
                              fontSize: 10,
                              borderRadius: 2,
                            }}
                          >
                            {b.source.toUpperCase()}
                          </span>
                        </td>
                        <td className="mono">
                          {b.accepted_rows} / {b.total_rows}
                        </td>
                        <td className="mono">
                          {b.rejected_rows > 0 ? (
                            <span style={{ color: "var(--color-fault)" }}>{b.rejected_rows}</span>
                          ) : (
                            <span style={{ color: "var(--color-ok)" }}>0</span>
                          )}
                        </td>
                        <td className="mono" style={{ fontSize: 12 }}>{b.uploader}</td>
                        <td>
                          {b.is_active ? (
                            <span style={{ color: "var(--color-ok)", fontSize: 11 }}>Active</span>
                          ) : (
                            <span style={{ color: "var(--text-muted)", fontSize: 11 }}>Deactivated</span>
                          )}
                        </td>
                        <td>
                          <div style={{ display: "flex", gap: 6 }}>
                            <button
                              onClick={() => handleViewReport(b.batch_id)}
                              className="btn-secondary"
                              style={{ fontSize: 11, padding: "2px 6px" }}
                            >
                              Report
                            </button>
                            {b.is_active && (
                              <button
                                onClick={() => handleDeactivate(b.batch_id)}
                                className="btn-secondary"
                                style={{ fontSize: 11, padding: "2px 6px", color: "var(--color-fault)" }}
                              >
                                Deactivate
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>

          {/* Detailed Batch Validation Report Drawer */}
          {selectedReport && (
            <div className="instrument-section" style={{ marginBottom: 16 }}>
              <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
                <span>Validation Report: {selectedReport.batch_id} ({selectedReport.file_name})</span>
                <button
                  onClick={() => setSelectedReport(null)}
                  className="btn-secondary"
                  style={{ fontSize: 11, padding: "2px 8px" }}
                >
                  Close Report
                </button>
              </div>
              <div className="section-body">
                <div className="metrics-row" style={{ marginBottom: 14 }}>
                  <div className="metric-cell">
                    <div className="metric-label">Total Rows</div>
                    <div className="metric-value">{selectedReport.total_rows}</div>
                  </div>
                  <div className="metric-cell">
                    <div className="metric-label">Accepted Valid Rows</div>
                    <div className="metric-value" style={{ color: "var(--color-ok)" }}>
                      {selectedReport.accepted_rows}
                    </div>
                  </div>
                  <div className="metric-cell">
                    <div className="metric-label">Rejected Glitched Rows</div>
                    <div className="metric-value" style={{ color: "var(--color-fault)" }}>
                      {selectedReport.rejected_rows}
                    </div>
                  </div>
                  <div className="metric-cell">
                    <div className="metric-label">Rejection Rate</div>
                    <div className="metric-value">
                      {selectedReport.rejection_rate_pct.toFixed(2)}
                      <span className="metric-unit">%</span>
                    </div>
                  </div>
                </div>

                {selectedReport.rejected_samples.length > 0 ? (
                  <div>
                    <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 8 }}>
                      Quarantined Rejected Row Samples (First {selectedReport.rejected_samples.length}):
                    </div>
                    <table className="ruled-table">
                      <thead>
                        <tr>
                          <th>Row #</th>
                          <th>Raw CSV Data</th>
                          <th>Physical Validation Failure Reasons</th>
                        </tr>
                      </thead>
                      <tbody>
                        {selectedReport.rejected_samples.map((r, idx) => (
                          <tr key={idx}>
                            <td className="mono">{r.row_index}</td>
                            <td className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                              {r.raw_csv_line}
                            </td>
                            <td>
                              {r.rejection_reasons.map((reason, ridx) => (
                                <div key={ridx} style={{ color: "var(--color-fault)", fontSize: 11 }}>
                                  • {reason}
                                </div>
                              ))}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div style={{ color: "var(--color-ok)", fontSize: 12 }}>
                    ✓ 100% of rows passed physical range, DS18B20 glitch, and sequence consistency checks with zero rejections.
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
