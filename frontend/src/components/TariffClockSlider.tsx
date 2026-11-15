/**
 * frontend/src/components/TariffClockSlider.tsx
 * ---------------------------------------------
 * Interactive 24-hour Tariff Clock Slider UX inspired by Aervyra_3D_Digital_Twin_Live.
 *
 * Features:
 *  - 24-hour continuous time scrubber (00:00 to 24:00)
 *  - Proportional multi-window ToD tariff schedule visual bar
 *  - Live clock tracking with "Snap to Live" toggle
 *  - Real-time calculations: active window, timeline rate (₹/kWh), instantaneous burn rate (₹/hr)
 *  - Server-side /cost/whatif calculations for the active run across the timeline
 *  - Zero actuation path (purely informational preview)
 */

import React, { useState, useEffect, useMemo, useRef } from "react";
import { TariffResponse, CostWhatIfResponse } from "../api/types";
import { api } from "../api/client";

interface TariffClockSliderProps {
  tariff: TariffResponse | null;
  currentPowerW?: number;
  runId?: string | null;
  className?: string;
  onHourChange?: (hour: number, whatIfData?: CostWhatIfResponse | null) => void;
}

export const TariffClockSlider: React.FC<TariffClockSliderProps> = ({
  tariff,
  currentPowerW = 0,
  runId,
  className = "",
  onHourChange,
}) => {
  // Initialize to current real-time hour of the day
  const getNowHour = () => {
    const now = new Date();
    return now.getHours() + now.getMinutes() / 60 + now.getSeconds() / 3600;
  };

  const [hour, setHour] = useState<number>(getNowHour);
  const [isLive, setIsLive] = useState<boolean>(true);
  const [whatIfData, setWhatIfData] = useState<CostWhatIfResponse | null>(null);
  const debounceTimerRef = useRef<number | null>(null);

  // Format hour into HH:MM:SS
  const formatClock = (h: number): string => {
    const totalSec = Math.floor((((h % 24) + 24) % 24) * 3600);
    const hh = String(Math.floor(totalSec / 3600)).padStart(2, "0");
    const mm = String(Math.floor((totalSec % 3600) / 60)).padStart(2, "0");
    const ss = String(totalSec % 60).padStart(2, "0");
    return `${hh}:${mm}:${ss}`;
  };

  // Derive tariff windows to display
  const windows = useMemo(() => {
    if (tariff && tariff.windows && tariff.windows.length > 0) {
      return tariff.windows.map((w) => {
        const start = w.start_hour ?? (w.start ? parseInt(w.start.split(":")[0], 10) : 0);
        const end = w.end_hour ?? (w.end ? parseInt(w.end.split(":")[0], 10) : 24);
        return {
          name: w.name,
          start_h: start,
          end_h: end,
          rate: w.rate,
          multiplier: w.multiplier,
        };
      });
    }

    // Default 3-tier structure if unconfigured
    return [
      { name: "Off-Peak Night", start_h: 0, end_h: 9, rate: 6.80, multiplier: -0.2 },
      { name: "Solar Daytime", start_h: 9, end_h: 17, rate: 8.50, multiplier: 0.0 },
      { name: "Evening Peak", start_h: 17, end_h: 24, rate: 10.62, multiplier: 0.25 },
    ];
  }, [tariff]);

  // Determine active window for the currently selected hour
  const activeWindow = useMemo(() => {
    const normHour = ((hour % 24) + 24) % 24;
    return (
      windows.find((w) => normHour >= w.start_h && normHour < w.end_h) ||
      windows[0]
    );
  }, [windows, hour]);

  // Determine effective rate for the active window
  const effectiveRate = useMemo(() => {
    if (activeWindow && typeof activeWindow.rate === "number") {
      return activeWindow.rate;
    }
    if (tariff?.base_energy_charge_rs_per_kwh && activeWindow) {
      const mult = activeWindow.multiplier ?? 0;
      return +(tariff.base_energy_charge_rs_per_kwh * (1 + mult)).toFixed(2);
    }
    return 8.50;
  }, [activeWindow, tariff]);

  // Color helper for window bar segments
  const getWindowBg = (name: string) => {
    const lower = name.toLowerCase();
    if (lower.includes("peak") && !lower.includes("off")) return "#f87171"; // Coral red
    if (lower.includes("solar")) return "#facc15"; // Warm amber
    if (lower.includes("off")) return "#60a5fa"; // Calm blue
    return "#94a3b8"; // Neutral slate
  };

  const getWindowLabel = (w: typeof windows[0]) => {
    const s = `${String(w.start_h).padStart(2, "0")}:00`;
    const e = `${String(w.end_h).padStart(2, "0")}:00`;
    return `${w.name} (${s}–${e})`;
  };

  // Instantaneous power burn rate in ₹/hr
  const burnRateRsPerHr = useMemo(() => {
    if (effectiveRate === null || currentPowerW <= 0) return 0;
    return +((currentPowerW / 1000) * effectiveRate).toFixed(3);
  }, [effectiveRate, currentPowerW]);

  // Fetch what-if calculations when hour or runId changes
  useEffect(() => {
    if (!runId) return;

    if (debounceTimerRef.current) {
      window.clearTimeout(debounceTimerRef.current);
    }

    debounceTimerRef.current = window.setTimeout(async () => {
      try {
        const timeStr = formatClock(hour);
        const res = await api.getCostWhatif(runId, timeStr);
        setWhatIfData(res);
        onHourChange?.(hour, res);
      } catch {
        // Ignored
      }
    }, 150);

    return () => {
      if (debounceTimerRef.current) {
        window.clearTimeout(debounceTimerRef.current);
      }
    };
  }, [hour, runId]);

  // Live clock tick when in live mode
  useEffect(() => {
    if (!isLive) return;
    const interval = setInterval(() => {
      const h = getNowHour();
      setHour(h);
      onHourChange?.(h, whatIfData);
    }, 1000);
    return () => clearInterval(interval);
  }, [isLive, onHourChange, whatIfData]);

  // Handle user dragging the slider
  const handleSliderChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const val = parseFloat(e.target.value);
    setIsLive(false);
    setHour(val);
  };

  const handleResumeLive = () => {
    setIsLive(true);
    const h = getNowHour();
    setHour(h);
  };

  return (
    <div
      className={`instrument-section ${className}`}
      style={{
        padding: "16px 20px",
        marginBottom: 16,
        background: "var(--bg-panel)",
        borderRadius: 4,
        border: "1px solid var(--border-line)",
      }}
    >
      {/* Top Header Row */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
          flexWrap: "wrap",
          gap: 12,
          marginBottom: 12,
        }}
      >
        <div>
          <div
            style={{
              fontSize: 11,
              fontWeight: 700,
              textTransform: "uppercase",
              letterSpacing: 0.5,
              color: "var(--text-muted)",
              marginBottom: 4,
            }}
          >
            Virtual Time of Day (24-Hour Tariff Clock)
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span
              className="mono"
              style={{
                fontSize: 24,
                fontWeight: 800,
                color: "var(--text-main)",
                letterSpacing: 1,
              }}
            >
              {formatClock(hour)}
            </span>
            {isLive ? (
              <span
                style={{
                  fontSize: 10,
                  fontWeight: 700,
                  padding: "3px 8px",
                  borderRadius: 3,
                  background: "var(--bg-ok)",
                  color: "var(--color-ok)",
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 4,
                }}
              >
                ● LIVE CLOCK
              </span>
            ) : (
              <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                <span
                  style={{
                    fontSize: 10,
                    fontWeight: 700,
                    padding: "3px 8px",
                    borderRadius: 3,
                    background: "var(--bg-warning)",
                    color: "var(--color-warning)",
                  }}
                >
                  WHAT-IF TIMELINE PREVIEW
                </span>
                <button
                  type="button"
                  onClick={handleResumeLive}
                  style={{
                    fontSize: 11,
                    padding: "3px 10px",
                    borderRadius: 3,
                    border: "1px solid var(--border-dark)",
                    background: "var(--bg-main)",
                    cursor: "pointer",
                    color: "var(--text-main)",
                    fontWeight: 600,
                  }}
                >
                  Snap to Live
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Right Info Box */}
        <div style={{ textAlign: "right" }}>
          <div
            style={{
              fontSize: 11,
              fontWeight: 700,
              textTransform: "uppercase",
              letterSpacing: 0.5,
              color: "var(--text-muted)",
              marginBottom: 4,
            }}
          >
            {tariff?.licensee || "MSEDCL"} ToD Tariff Schedule
          </div>
          <div
            style={{
              fontSize: 14,
              fontWeight: 800,
              color: getWindowBg(activeWindow.name),
            }}
          >
            {getWindowLabel(activeWindow)}
          </div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
            Timeline Electricity Rate:{" "}
            <strong className="mono" style={{ color: "var(--text-main)", fontSize: 13 }}>
              ₹{effectiveRate.toFixed(2)} / kWh
            </strong>
          </div>
        </div>
      </div>

      {/* Proportional Segmented Tariff Bar */}
      <div
        style={{
          display: "flex",
          height: 14,
          borderRadius: 4,
          overflow: "hidden",
          border: "1px solid var(--border-line)",
          marginBottom: 6,
        }}
      >
        {windows.map((w, idx) => {
          const duration = Math.max(0, w.end_h - w.start_h);
          const pct = (duration / 24) * 100;
          const isCurrent = activeWindow === w;
          return (
            <div
              key={idx}
              title={`${getWindowLabel(w)}: ₹${w.rate ?? (w.multiplier ? (8.5 * (1 + w.multiplier)).toFixed(2) : 8.5)}/kWh`}
              style={{
                width: `${pct}%`,
                background: getWindowBg(w.name),
                opacity: isCurrent ? 1 : 0.4,
                transition: "opacity 0.15s ease",
                borderRight: idx < windows.length - 1 ? "1px solid rgba(0,0,0,0.15)" : "none",
              }}
            />
          );
        })}
      </div>

      {/* Interactive Range Scrubber */}
      <div style={{ position: "relative", marginBottom: 6 }}>
        <input
          type="range"
          min={0}
          max={24}
          step={0.05}
          value={hour}
          onChange={handleSliderChange}
          style={{
            width: "100%",
            margin: 0,
            cursor: "pointer",
          }}
          aria-label="24-Hour Tariff Clock Scrubber"
        />
      </div>

      {/* Timeline Hour Legend */}
      <div
        className="mono"
        style={{
          display: "flex",
          justifyContent: "space-between",
          fontSize: 10,
          color: "var(--text-dim)",
          marginBottom: 12,
        }}
      >
        <span>00:00 (Off-Peak)</span>
        <span>06:00</span>
        <span>09:00 (Solar)</span>
        <span>12:00</span>
        <span>17:00 (Peak)</span>
        <span>21:00</span>
        <span>24:00</span>
      </div>

      {/* Dynamic Timeline Tariff & Cost Calculations Strip */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(4, 1fr)",
          gap: 10,
          padding: "10px 14px",
          background: "var(--bg-main)",
          borderRadius: 4,
          border: "1px solid var(--border-line)",
        }}
      >
        <div>
          <div style={{ fontSize: 10, fontWeight: 700, color: "var(--text-muted)", textTransform: "uppercase" }}>
            Effective Rate
          </div>
          <div className="mono" style={{ fontSize: 15, fontWeight: 800, marginTop: 2 }}>
            ₹{effectiveRate.toFixed(2)}
            <span style={{ fontSize: 10, fontWeight: 500, color: "var(--text-muted)", marginLeft: 3 }}>/ kWh</span>
          </div>
          <div style={{ fontSize: 10, color: "var(--text-muted)", marginTop: 2 }}>
            {activeWindow.multiplier !== undefined && activeWindow.multiplier !== 0 ? (
              <span>Adjustment: {activeWindow.multiplier > 0 ? `+${(activeWindow.multiplier * 100).toFixed(0)}%` : `${(activeWindow.multiplier * 100).toFixed(0)}%`}</span>
            ) : (
              <span>Base Rate Slab</span>
            )}
          </div>
        </div>

        <div>
          <div style={{ fontSize: 10, fontWeight: 700, color: "var(--text-muted)", textTransform: "uppercase" }}>
            Demand Burn Rate
          </div>
          <div className="mono" style={{ fontSize: 15, fontWeight: 800, marginTop: 2 }}>
            ₹{burnRateRsPerHr.toFixed(3)}
            <span style={{ fontSize: 10, fontWeight: 500, color: "var(--text-muted)", marginLeft: 3 }}>/ hr</span>
          </div>
          <div style={{ fontSize: 10, color: "var(--text-muted)", marginTop: 2 }}>
            At current power ({currentPowerW.toFixed(1)} W)
          </div>
        </div>

        <div>
          <div style={{ fontSize: 10, fontWeight: 700, color: "var(--text-muted)", textTransform: "uppercase" }}>
            What-If Run Cost
          </div>
          <div className="mono" style={{ fontSize: 15, fontWeight: 800, marginTop: 2, color: "var(--color-ok)" }}>
            ₹{whatIfData ? whatIfData.whatif_cost_rs.toFixed(4) : (effectiveRate * 0.0035).toFixed(4)}
          </div>
          <div style={{ fontSize: 10, color: "var(--text-muted)", marginTop: 2 }}>
            {whatIfData ? `${whatIfData.energy_kwh.toFixed(4)} kWh consumed` : "Estimated on trajectory"}
          </div>
        </div>

        <div>
          <div style={{ fontSize: 10, fontWeight: 700, color: "var(--text-muted)", textTransform: "uppercase" }}>
            Cost Delta vs Baseline
          </div>
          <div
            className="mono"
            style={{
              fontSize: 15,
              fontWeight: 800,
              marginTop: 2,
              color: whatIfData && whatIfData.delta_rs >= 0 ? "var(--color-ok)" : "var(--color-warning)",
            }}
          >
            {whatIfData ? (
              <span>{whatIfData.delta_rs >= 0 ? `+ ₹${whatIfData.delta_rs.toFixed(4)}` : `- ₹${Math.abs(whatIfData.delta_rs).toFixed(4)}`}</span>
            ) : (
              <span>Arbitrage ready</span>
            )}
          </div>
          <div style={{ fontSize: 10, color: "var(--text-muted)", marginTop: 2 }}>
            {whatIfData && whatIfData.delta_rs >= 0 ? "Cost avoided via arbitrage" : "Peak pricing exposure"}
          </div>
        </div>
      </div>
    </div>
  );
};
