import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { subscribeRunTelemetry } from "../api/sse";
import { CycleItem, DecisionResponse, RunRecord } from "../api/types";
import { MetricChart, DataPoint } from "../components/MetricChart";
import { SourceBadge } from "../components/SourceBadge";
import { NoData } from "../components/ErrorPanel";
import { useRun } from "../context/RunContext";
import { formatIST } from "../utils/format";

export const LiveRunView: React.FC = () => {
  const { runId, setRunId, source } = useRun();
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [cycles, setCycles] = useState<CycleItem[]>([]);
  const [latestDecision, setLatestDecision] = useState<DecisionResponse | null>(null);
  const [isLive, setIsLive] = useState(true);
  const [streamStatus, setStreamStatus] = useState<"connecting" | "live" | "complete" | "paused">("connecting");
  const [isLoading, setIsLoading] = useState(true);

  // Load runs list on mount
  useEffect(() => {
    api.getRuns().then((list) => {
      setRuns(list);
      if (!runId && list.length > 0) {
        setRunId(list[0].run_id);
      }
    });
  }, []);

  // Fetch initial cycle batch when runId changes
  useEffect(() => {
    if (!runId) {
      setIsLoading(false);
      return;
    }
    setIsLoading(true);
    api.getRunCycles(runId, 200, 0)
      .then((res) => {
        const items = (res.cycles || []) as CycleItem[];
        setCycles(items);
        setStreamStatus(items.length > 0 ? "live" : "connecting");
        if (items.length > 0) {
          const latestTs = items[items.length - 1].ts;
          api.getRunDecision(runId, latestTs)
            .then(setLatestDecision)
            .catch(() => setLatestDecision(null));
        }
      })
      .finally(() => setIsLoading(false));
  }, [runId]);

  // Connect to SSE live stream or fallback polling when active
  useEffect(() => {
    if (!runId || !isLive) {
      setStreamStatus("paused");
      return;
    }

    setStreamStatus("live");
    const sub = subscribeRunTelemetry(
      runId,
      (newStep) => {
        setCycles((prev) => {
          if (prev.some((c) => c.step_id === newStep.step_id)) return prev;
          const next = [...prev, newStep];
          return next.slice(-250);
        });
        setStreamStatus("live");
      },
      () => {
        // Stream finished historical points; remain listening / monitoring
        setStreamStatus("complete");
      }
    );

    // Periodic live step polling while active (1.5s interval)
    const pollInterval = setInterval(async () => {
      try {
        const espRes = await fetch("/system/esp/data?ip=auto", { credentials: "include" }).catch(() => null);
        if (espRes && espRes.ok) {
          const ej = await espRes.json();
          if (ej.online && ej.data) {
            const d = ej.data;
            const livePoint = {
              step_id: Date.now(),
              ts: new Date().toISOString(),
              temp_c: Number(d.t_box ?? d.t_cold ?? 0),
              power_w: Number(d.p ?? 0),
              duty_cycle: Number(d.duty ?? 0) / 100.0,
              humidity_pct: Number(d.rh ?? 50),
              bus_v: Number(d.v ?? 0),
              current_a: Number(d.i ?? 0),
              sensor_fault: Number(d.fault ?? 0),
              all_valid: Number(d.fault ?? 0) === 0 ? 1 : 0,
            } as unknown as CycleItem;
            setCycles((prev) => [...prev, livePoint].slice(-250));
            setStreamStatus("live");
            return;
          }
        }
        const res = await api.getRunCycles(runId, 10, 0);
        const newItems = (res.cycles || []) as CycleItem[];
        if (newItems.length > 0) {
          setCycles((prev) => {
            const map = new Map(prev.map((c) => [c.step_id, c]));
            let added = false;
            newItems.forEach((it) => {
              if (!map.has(it.step_id)) {
                map.set(it.step_id, it);
                added = true;
              }
            });
            if (!added) return prev;
            return Array.from(map.values()).sort((a, b) => a.step_id - b.step_id).slice(-250);
          });
        }
      } catch {
        // Ignore polling error in background
      }
    }, 1500);

    return () => {
      sub.close();
      clearInterval(pollInterval);
    };
  }, [runId, isLive]);

  if (isLoading) {
    return <div className="mono" style={{ padding: 24, color: "var(--text-muted)" }}>CONNECTING TO LIVE TELEMETRY STREAM...</div>;
  }

  if (!runId || cycles.length === 0) {
    return (
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
          <h2 style={{ margin: 0, fontSize: 18 }}>Live Run Telemetry</h2>
        </div>
        <NoData message="No telemetry points available. Run an experiment or simulation to start streaming." />
      </div>
    );
  }

  // Transform cycles into chart points
  const tempPoints: DataPoint[] = cycles.map((c) => ({
    ts: c.ts,
    value: c.temp_c,
    isRejected: c.temp_c === 85.0 || c.temp_c === -127.0 || !c.all_valid,
  }));

  const powerPoints: DataPoint[] = cycles.map((c) => ({
    ts: c.ts,
    value: c.power_w,
  }));

  const dutyPoints: DataPoint[] = cycles.map((c) => ({
    ts: c.ts,
    value: c.duty_cycle !== undefined ? c.duty_cycle * 100 : null,
    isClamped: c.planned_duty !== undefined && c.planned_duty !== c.duty_cycle,
  }));

  // Build forecast trajectory points from latest MPC decision
  const forecastTempPoints: DataPoint[] =
    latestDecision?.mpc_forecast?.t_forecast?.map((temp, i) => ({
      ts: `+${(i + 1)}m`,
      value: temp,
    })) || [];

  const forecastDutyPoints: DataPoint[] =
    latestDecision?.mpc_forecast?.u_forecast?.map((u, i) => ({
      ts: `+${(i + 1)}m`,
      value: u * 100,
    })) || [];

  return (
    <div>
      {/* View Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>Live Run Telemetry</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Time-aligned temperature, actuator output, safety clamps, and forward MPC projections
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

          <button
            onClick={() => setIsLive((prev) => !prev)}
            className={isLive ? "btn-secondary" : "btn-primary"}
            style={{ fontSize: 12, minWidth: 120 }}
          >
            {isLive ? "Pause Stream" : "Resume Stream"}
          </button>

          <SourceBadge source={source} />
        </div>
      </div>

      {/* Stream Status Banner */}
      <div
        className="notice-panel"
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          padding: "6px 12px",
          marginBottom: 16,
        }}
      >
        <span style={{ fontSize: 12 }}>
          Streaming Mode:{" "}
          <strong style={{ color: isLive ? "var(--color-ok)" : "var(--color-warning)" }}>
            {isLive
              ? streamStatus === "complete"
                ? "Active (Historical Complete, Monitoring Pulses)"
                : "SSE Streaming Active"
              : "Stream Paused"}
          </strong>{" "}
          | Points Loaded: <span className="mono">{cycles.length}</span>
        </span>
        <span className="mono" style={{ fontSize: 12 }}>
          Latest Sample (IST): {formatIST(cycles[cycles.length - 1]?.ts)}
        </span>
      </div>

      {/* 1. Box Temperature Chart with Comfort Band */}
      <MetricChart
        title="Indoor Box Temperature vs Comfort Band (18.0 – 26.0 °C)"
        points={tempPoints}
        forecastPoints={forecastTempPoints}
        unit="°C"
        comfortBand={{ low: 18.0, high: 26.0 }}
        strokeColor="#0052CC"
        height={220}
      />

      {/* 2. Actuator Duty Cycle with Forward Trajectory */}
      <MetricChart
        title="Actuator Duty Cycle (% PWM) — Solid: Executed / Dashed: Forward MPC Forecast"
        points={dutyPoints}
        forecastPoints={forecastDutyPoints}
        unit="%"
        strokeColor="#111111"
        height={180}
      />

      {/* 3. Electrical Power Demand */}
      <MetricChart
        title="Actuator Power Demand (W)"
        points={powerPoints}
        unit="W"
        strokeColor="#BA1A1A"
        height={180}
      />
    </div>
  );
};
