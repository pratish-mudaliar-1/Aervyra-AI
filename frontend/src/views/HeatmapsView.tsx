import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { HeatmapData, RunRecord } from "../api/types";
import { SourceBadge } from "../components/SourceBadge";
import { NoData } from "../components/ErrorPanel";
import { useRun } from "../context/RunContext";

export const HeatmapsView: React.FC = () => {
  const { runId, setRunId } = useRun();
  const [runs, setRuns] = useState<RunRecord[]>([]);

  // Primary Heatmap State
  const [metric, setMetric] = useState<string>("temp_c");
  const [source, setSource] = useState<"simulator" | "hardware">("simulator");
  const [primaryData, setPrimaryData] = useState<HeatmapData | null>(null);

  // Compare Mode State
  const [compareMode, setCompareMode] = useState<boolean>(false);
  const [compareRunId, setCompareRunId] = useState<string>("");
  const [compareSource, setCompareSource] = useState<"simulator" | "hardware">("simulator");
  const [compareData, setCompareData] = useState<HeatmapData | null>(null);

  const [hoverCell, setHoverCell] = useState<{ r: number; c: number; val: number; yLabel: string; xLabel: string } | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.getRuns().then((list) => {
      setRuns(list);
      if (!runId && list.length > 0) setRunId(list[0].run_id);
      if (list.length > 1) setCompareRunId(list[1].run_id);
    }).catch(() => null);
  }, []);

  useEffect(() => {
    loadHeatmap(false);
  }, [runId, source, metric]);

  useEffect(() => {
    if (compareMode) {
      loadHeatmap(true);
    }
  }, [compareMode, compareRunId, compareSource, metric]);

  async function loadHeatmap(isCompare: boolean) {
    setIsLoading(true);
    setError(null);
    try {
      if (!isCompare) {
        const data = await api.getHeatmap({
          source,
          run_id: runId || undefined,
          metric,
        });
        setPrimaryData(data);
      } else {
        const data = await api.getHeatmap({
          source: compareSource,
          run_id: compareRunId || undefined,
          metric,
        });
        setCompareData(data);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load heatmap matrix.");
    } finally {
      setIsLoading(false);
    }
  }

  function getCellColor(val: number, minVal: number, maxVal: number): string {
    if (val === 0 && minVal === 0 && maxVal === 0) return "var(--bg-panel)";
    const range = maxVal - minVal || 1.0;
    const norm = Math.max(0, Math.min(1, (val - minVal) / range));

    // Muted thermal instrument palette:
    // Low: Deep navy (#1B3B6F) -> Mid: Muted Teal (#2E6F7E) -> High: Amber/Ochre (#C25916)
    if (norm < 0.5) {
      const f = norm / 0.5;
      const r = Math.round(27 * (1 - f) + 46 * f);
      const g = Math.round(59 * (1 - f) + 111 * f);
      const b = Math.round(111 * (1 - f) + 126 * f);
      return `rgb(${r}, ${g}, ${b})`;
    } else {
      const f = (norm - 0.5) / 0.5;
      const r = Math.round(46 * (1 - f) + 194 * f);
      const g = Math.round(111 * (1 - f) + 89 * f);
      const b = Math.round(126 * (1 - f) + 22 * f);
      return `rgb(${r}, ${g}, ${b})`;
    }
  }

  function renderHeatmapGrid(data: HeatmapData) {
    if (!data || data.matrix.length === 0) {
      return <NoData message="No telemetry samples logged in selected time/temperature bounds." />;
    }

    return (
      <div style={{ overflowX: "auto" }}>
        <div style={{ display: "grid", gridTemplateColumns: `90px repeat(${data.time_bins.length}, 1fr)`, gap: 1 }}>
          {/* Header row: time bins */}
          <div className="mono" style={{ fontSize: 10, color: "var(--text-muted)", padding: 4 }}>
            Band \ Hour
          </div>
          {data.time_bins.map((t, idx) => (
            <div
              key={idx}
              className="mono"
              style={{ fontSize: 9, textAlign: "center", color: "var(--text-muted)", padding: "2px 0" }}
            >
              {t.slice(0, 2)}
            </div>
          ))}

          {/* Data rows: y_bins (temp bands) top-to-bottom */}
          {data.temp_bins.slice().reverse().map((yLabel, rIdx) => {
            const actualRowIdx = data.temp_bins.length - 1 - rIdx;
            const rowValues = data.matrix[actualRowIdx] || [];

            return (
              <React.Fragment key={rIdx}>
                <div
                  className="mono"
                  style={{
                    fontSize: 9,
                    color: "var(--text-muted)",
                    padding: "4px 6px 4px 0",
                    whiteSpace: "nowrap",
                    textAlign: "right",
                  }}
                >
                  {yLabel.replace(" C", "°")}
                </div>

                {rowValues.map((val, cIdx) => {
                  const bg = getCellColor(val, data.min_value, data.max_value);
                  const isHovered = hoverCell?.r === actualRowIdx && hoverCell?.c === cIdx;

                  return (
                    <div
                      key={cIdx}
                      style={{
                        backgroundColor: bg,
                        minHeight: 20,
                        border: isHovered ? "1px solid #FFFFFF" : "1px solid rgba(0,0,0,0.05)",
                        cursor: "crosshair",
                      }}
                      onMouseEnter={() =>
                        setHoverCell({
                          r: actualRowIdx,
                          c: cIdx,
                          val,
                          yLabel,
                          xLabel: data.time_bins[cIdx],
                        })
                      }
                      onMouseLeave={() => setHoverCell(null)}
                    />
                  );
                })}
              </React.Fragment>
            );
          })}
        </div>
      </div>
    );
  }

  const exportCsvUrl = api.getHeatmapExportUrl({ format: "csv", source, run_id: runId || undefined, metric });
  const exportPngUrl = api.getHeatmapExportUrl({ format: "png", source, run_id: runId || undefined, metric });

  return (
    <div>
      {/* View Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>Spatial-Temporal Heatmaps</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            2D hour-of-day vs temperature distribution matrix with dual-run compare mode and server exports
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <button
            onClick={() => setCompareMode(!compareMode)}
            className={compareMode ? "btn-primary" : "btn-secondary"}
            style={{ fontSize: 12 }}
          >
            {compareMode ? "Exit Compare Mode" : "Compare Mode"}
          </button>

          <a href={exportCsvUrl} download className="btn-secondary" style={{ fontSize: 12, textDecoration: "none" }}>
            Export CSV
          </a>
          <a href={exportPngUrl} target="_blank" rel="noreferrer" className="btn-secondary" style={{ fontSize: 12, textDecoration: "none" }}>
            Export PNG
          </a>
        </div>
      </div>

      {/* Control Console */}
      <div className="instrument-section" style={{ padding: "12px 16px", marginBottom: 16 }}>
        <div style={{ display: "flex", gap: 16, alignItems: "center", flexWrap: "wrap" }}>
          <div>
            <label style={{ fontSize: 12, marginRight: 6 }}>Metric:</label>
            <select
              className="select-field"
              value={metric}
              onChange={(e) => setMetric(e.target.value)}
            >
              <option value="temp_c">Indoor Box Temp (°C)</option>
              <option value="power_w">Actuator Power (W)</option>
              <option value="cost_rs">Marginal Cost (₹)</option>
              <option value="u_opt">PWM Duty Cycle (%)</option>
            </select>
          </div>

          <div>
            <label style={{ fontSize: 12, marginRight: 6 }}>Run ID:</label>
            <select
              className="select-field"
              value={runId || ""}
              onChange={(e) => setRunId(e.target.value)}
            >
              <option value="">All Runs (Aggregated)</option>
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.run_id} ({r.source})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label style={{ fontSize: 12, marginRight: 6 }}>Source:</label>
            <select
              className="select-field"
              value={source}
              onChange={(e) => setSource(e.target.value as "simulator" | "hardware")}
            >
              <option value="simulator">SIMULATOR</option>
              <option value="hardware">HARDWARE</option>
            </select>
          </div>

          {hoverCell && (
            <div
              className="mono"
              style={{
                marginLeft: "auto",
                fontSize: 12,
                background: "var(--bg-main)",
                padding: "4px 8px",
                border: "1px solid var(--border-hairline)",
              }}
            >
              <strong>{hoverCell.xLabel}</strong> | {hoverCell.yLabel}: <strong>{hoverCell.val.toFixed(2)}</strong>
            </div>
          )}
        </div>
      </div>

      {error && <div className="error-panel" style={{ marginBottom: 16 }}>{error}</div>}

      {/* Grid Display: Single vs Compare Mode */}
      <div style={{ display: "grid", gridTemplateColumns: compareMode ? "1fr 1fr" : "1fr", gap: 16 }}>
        {/* Primary Heatmap Panel */}
        <div className="instrument-section">
          <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
            <span>
              Primary Matrix: {runId || "All Runs"} ({metric})
            </span>
            <SourceBadge source={source === "hardware" ? "HARDWARE" : "SIMULATOR"} />
          </div>
          <div className="section-body">
            {isLoading && !primaryData ? (
              <div className="mono" style={{ padding: 24, color: "var(--text-muted)" }}>COMPUTING HEATMAP MATRIX...</div>
            ) : primaryData ? (
              <div>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-muted)", marginBottom: 8 }}>
                  <span>Min: {primaryData.min_value.toFixed(2)}</span>
                  <span>Total Samples: {primaryData.sample_count}</span>
                  <span>Max: {primaryData.max_value.toFixed(2)}</span>
                </div>
                {renderHeatmapGrid(primaryData)}
              </div>
            ) : null}
          </div>
        </div>

        {/* Compare Heatmap Panel */}
        {compareMode && (
          <div className="instrument-section">
            <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <span>Compare:</span>
                <select
                  className="select-field"
                  value={compareRunId}
                  onChange={(e) => setCompareRunId(e.target.value)}
                  style={{ fontSize: 11 }}
                >
                  <option value="">All Runs</option>
                  {runs.map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      {r.run_id} ({r.source})
                    </option>
                  ))}
                </select>
                <select
                  className="select-field"
                  value={compareSource}
                  onChange={(e) => setCompareSource(e.target.value as "simulator" | "hardware")}
                  style={{ fontSize: 11 }}
                >
                  <option value="simulator">SIMULATOR</option>
                  <option value="hardware">HARDWARE</option>
                </select>
              </div>
              <SourceBadge source={compareSource === "hardware" ? "HARDWARE" : "SIMULATOR"} />
            </div>
            <div className="section-body">
              {isLoading && !compareData ? (
                <div className="mono" style={{ padding: 24, color: "var(--text-muted)" }}>COMPUTING COMPARISON MATRIX...</div>
              ) : compareData ? (
                <div>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-muted)", marginBottom: 8 }}>
                    <span>Min: {compareData.min_value.toFixed(2)}</span>
                    <span>Total Samples: {compareData.sample_count}</span>
                    <span>Max: {compareData.max_value.toFixed(2)}</span>
                  </div>
                  {renderHeatmapGrid(compareData)}
                </div>
              ) : null}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
