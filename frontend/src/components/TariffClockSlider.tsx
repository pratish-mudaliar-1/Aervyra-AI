/**
 * frontend/src/components/TariffClockSlider.tsx
 * ---------------------------------------------
 * Interactive 24-hour Tariff Clock Slider UX inspired by Aervyra_3D_Digital_Twin_Live.
 *
 * Features:
 *  - 24-hour continuous time scrubber (00:00 to 24:00)
 *  - Proportional multi-window ToD tariff schedule visual bar
 *  - Live clock tracking with "Snap to Live" toggle
 *  - Dynamic calculation of active window, effective rate (₹/kWh), and burn rate (₹/hr)
 *  - Zero actuation path (purely informational preview)
 */

import React, { useState, useEffect, useMemo } from "react";
import { TariffResponse } from "../api/types";

interface TariffClockSliderProps {
  tariff: TariffResponse | null;
  currentPowerW?: number;
  className?: string;
  onHourChange?: (hour: number) => void;
}

export const TariffClockSlider: React.FC<TariffClockSliderProps> = ({
  tariff,
  currentPowerW = 0,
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

  // Live clock tick when in live mode
  useEffect(() => {
    if (!isLive) return;
    const interval = setInterval(() => {
      const h = getNowHour();
      setHour(h);
      onHourChange?.(h);
    }, 1000);
    return () => clearInterval(interval);
  }, [isLive, onHourChange]);

  // Handle user dragging the slider
  const handleSliderChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const val = parseFloat(e.target.value);
    setIsLive(false);
    setHour(val);
    onHourChange?.(val);
  };

  const handleResumeLive = () => {
    setIsLive(true);
    const h = getNowHour();
    setHour(h);
    onHourChange?.(h);
  };

  // Format hour into HH:MM:SS
  const formatClock = (h: number): string => {
    const totalSec = Math.floor((h % 24) * 3600);
    const hh = String(Math.floor(totalSec / 3600)).padStart(2, "0");
    const mm = String(Math.floor((totalSec % 3600) / 60)).padStart(2, "0");
    const ss = String(totalSec % 60).padStart(2, "0");
    return `${hh}:${mm}:${ss}`;
  };

  // Derive tariff windows to display (from API or standard ToD structure)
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
      { name: "Off-Peak Night", start_h: 0, end_h: 9, rate: undefined, multiplier: -0.2 },
      { name: "Solar Daytime", start_h: 9, end_h: 17, rate: undefined, multiplier: 0.0 },
      { name: "Evening Peak", start_h: 17, end_h: 24, rate: undefined, multiplier: 0.25 },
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
    return null;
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
    if (effectiveRate === null || currentPowerW <= 0) return null;
    return +((currentPowerW / 1000) * effectiveRate).toFixed(2);
  }, [effectiveRate, currentPowerW]);

  return (
    <div
      className={`instrument-section ${className}`}
      style={{
        padding: "14px 18px",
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
          marginBottom: 10,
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
                fontSize: 22,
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
                  padding: "2px 6px",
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
              <button
                type="button"
                onClick={handleResumeLive}
                style={{
                  fontSize: 11,
                  padding: "2px 8px",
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
              fontSize: 13,
              fontWeight: 700,
              color: getWindowBg(activeWindow.name),
            }}
          >
            {getWindowLabel(activeWindow)}
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
            {effectiveRate !== null ? (
              <span>
                Effective Rate: <strong className="mono">₹{effectiveRate.toFixed(2)}/kWh</strong>
                {burnRateRsPerHr !== null && (
                  <span> · Demand Burn: <strong className="mono">₹{burnRateRsPerHr}/hr</strong></span>
                )}
              </span>
            ) : (
              <span style={{ fontStyle: "italic" }}>
                Order PDF rates pending input in configs/tariff.yaml
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Proportional Segmented Tariff Bar */}
      <div
        style={{
          display: "flex",
          height: 12,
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
              title={getWindowLabel(w)}
              style={{
                width: `${pct}%`,
                background: getWindowBg(w.name),
                opacity: isCurrent ? 1 : 0.45,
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
          step={0.1}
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
        }}
      >
        <span>00:00</span>
        <span>04:00</span>
        <span>08:00</span>
        <span>12:00</span>
        <span>16:00</span>
        <span>20:00</span>
        <span>24:00</span>
      </div>
    </div>
  );
};
