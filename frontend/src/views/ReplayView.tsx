import React, { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { CycleItem, RunRecord, TariffResponse } from "../api/types";
import { MetricChart, DataPoint } from "../components/MetricChart";
import { SourceBadge } from "../components/SourceBadge";
import { NoData } from "../components/ErrorPanel";
import { TariffClockSlider } from "../components/TariffClockSlider";
import { useRun } from "../context/RunContext";
import { formatIST } from "../utils/format";

export const ReplayView: React.FC = () => {
  const { runId, setRunId } = useRun();
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [cycles, setCycles] = useState<CycleItem[]>([]);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const [speedMultiplier, setSpeedMultiplier] = useState(1);
  const [tariff, setTariff] = useState<TariffResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // Load runs on mount
  useEffect(() => {
    api.getTariff().then(setTariff).catch(() => null);
    api.getRuns().then((list) => {
      setRuns(list);
      if (!runId && list.length > 0) {
        setRunId(list[0].run_id);
      }
    });
  }, []);

  // Fetch complete cycle history for active run
  useEffect(() => {
    if (!runId) {
      setIsLoading(false);
      return;
    }
    setIsLoading(true);
    setIsPlaying(false);
    api.getRunCycles(runId, 500, 0)
      .then((res) => {
        const items = (res.cycles || []) as CycleItem[];
        setCycles(items);
        setCurrentIndex(0);
      })
      .finally(() => setIsLoading(false));
  }, [runId]);

  // Scrubbing playback timer
  useEffect(() => {
    if (isPlaying) {
      const intervalMs = Math.max(16, Math.floor(1000 / speedMultiplier));
      timerRef.current = setInterval(() => {
        setCurrentIndex((prev) => {
          if (prev >= cycles.length - 1) {
            setIsPlaying(false);
            return prev;
          }
          return prev + 1;
        });
      }, intervalMs);
    } else if (timerRef.current) {
      clearInterval(timerRef.current);
    }

    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [isPlaying, speedMultiplier, cycles.length]);

  if (isLoading) {
    return <div className="mono" style={{ padding: 24, color: "var(--text-muted)" }}>LOADING RECORDED RUN FOR REPLAY...</div>;
  }

  if (!runId || cycles.length === 0) {
    return (
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
          <h2 style={{ margin: 0, fontSize: 18 }}>Historical Replay Scrubber</h2>
        </div>
        <NoData message="No historical runs available for replay. Please run a simulation or import data first." />
      </div>
    );
  }

  const activeRun = runs.find((r) => r.run_id === runId);
  const currentStep = cycles[currentIndex];
  const renderedCycles = cycles.slice(0, currentIndex + 1);

  const tempPoints: DataPoint[] = renderedCycles.map((c) => ({
    ts: c.ts,
    value: c.temp_c,
    isRejected: c.temp_c === 85.0 || c.temp_c === -127.0 || !c.all_valid,
  }));

  const dutyPoints: DataPoint[] = renderedCycles.map((c) => ({
    ts: c.ts,
    value: c.duty_cycle !== undefined ? c.duty_cycle * 100 : null,
    isClamped: c.planned_duty !== undefined && c.planned_duty !== c.duty_cycle,
  }));

  return (
    <div>
      {/* Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>Historical Replay Scrubber</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Offline playback demonstration (Judge-demo mode; 1x to 60x speed with exact timestamp scrubbing)
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          {runs.length > 1 && (
            <select
              className="select-field"
              value={runId}
              onChange={(e) => setRunId(e.target.value)}
            >
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.run_id} ({r.source})
                </option>
              ))}
            </select>
          )}

          <SourceBadge source={activeRun?.source || "SIMULATOR"} />
        </div>
      </div>

      {/* 24-Hour Tariff Clock & ToD Schedule Scrubber */}
      <TariffClockSlider
        tariff={tariff}
        runId={runId}
        currentPowerW={currentStep?.power_w || 0}
      />

      {/* Scrubber Control Console */}
      <div className="instrument-section" style={{ padding: "16px", marginBottom: 16 }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 12 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <button
              onClick={() => setIsPlaying(!isPlaying)}
              className="btn-primary"
              style={{ minWidth: 70 }}
            >
              {isPlaying ? "Pause" : "Play"}
            </button>
            <button
              onClick={() => {
                setIsPlaying(false);
                setCurrentIndex(0);
              }}
              className="btn-secondary"
            >
              Reset
            </button>
            <button
              onClick={() => {
                setIsPlaying(false);
                setCurrentIndex((prev) => Math.min(cycles.length - 1, prev + 1));
              }}
              className="btn-secondary"
              disabled={currentIndex >= cycles.length - 1}
            >
              Step +1
            </button>
          </div>

          {/* Speed Multiplier Buttons */}
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <span style={{ fontSize: 12, color: "var(--text-muted)", marginRight: 4 }}>Speed:</span>
            {[1, 5, 10, 30, 60].map((s) => (
              <button
                key={s}
                onClick={() => setSpeedMultiplier(s)}
                className={speedMultiplier === s ? "btn-primary" : "btn-secondary"}
                style={{ padding: "2px 8px", fontSize: 11 }}
              >
                {s}x
              </button>
            ))}
          </div>
        </div>

        {/* Time Slider */}
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <span className="mono" style={{ fontSize: 12, minWidth: 50 }}>
            {currentIndex + 1} / {cycles.length}
          </span>
          <input
            type="range"
            min={0}
            max={cycles.length - 1}
            value={currentIndex}
            onChange={(e) => {
              setIsPlaying(false);
              setCurrentIndex(Number(e.target.value));
            }}
            style={{ flex: 1 }}
          />
          <span className="mono" style={{ fontSize: 12, minWidth: 180, textAlign: "right" }}>
            {formatIST(currentStep?.ts)}
          </span>
        </div>
      </div>

      {/* Scrubber Values Row */}
      {currentStep && (
        <div className="metrics-row">
          <div className="metric-cell">
            <div className="metric-label">Temperature at Step</div>
            <div className="metric-value">
              {currentStep.temp_c !== null ? currentStep.temp_c.toFixed(2) : "--"}
              <span className="metric-unit">°C</span>
            </div>
          </div>
          <div className="metric-cell">
            <div className="metric-label">PWM Actuation Duty</div>
            <div className="metric-value">
              {(currentStep.duty_cycle * 100).toFixed(0)}
              <span className="metric-unit">%</span>
            </div>
          </div>
          <div className="metric-cell">
            <div className="metric-label">Power Stage Consumption</div>
            <div className="metric-value">
              {currentStep.power_w !== null ? currentStep.power_w.toFixed(1) : "--"}
              <span className="metric-unit">W</span>
            </div>
          </div>
          <div className="metric-cell">
            <div className="metric-label">Validation Flags</div>
            <div className="metric-value" style={{ fontSize: 16 }}>
              {currentStep.all_valid ? (
                <span style={{ color: "var(--color-ok)" }}>All Valid</span>
              ) : (
                <span style={{ color: "var(--color-fault)" }}>Sensor Fault</span>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Rendered Charts Up to Current Scrubber Timestamp */}
      <MetricChart
        title="Scrubbed Temperature vs Comfort Band (18.0 – 26.0 °C)"
        points={tempPoints}
        unit="°C"
        comfortBand={{ low: 18.0, high: 26.0 }}
        strokeColor="#0052CC"
        height={200}
      />

      <MetricChart
        title="Scrubbed Actuator Duty Cycle (% PWM)"
        points={dutyPoints}
        unit="%"
        strokeColor="#111111"
        height={180}
      />
    </div>
  );
};
