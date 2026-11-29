import React, { useEffect, useState } from "react";

interface EspTelemetry {
  t_cold: number;
  t_hot: number;
  t_box: number;
  t_amb: number;
  v: number;
  i: number;
  p: number;
  wh: number;
  duty: number;
  mode: number;
  on: number;
  fault: number;
  up: number;
}

export const LiveEspPanel: React.FC = () => {
  const [ip, setIp] = useState("auto");
  const [resolvedIp, setResolvedIp] = useState("");
  const [online, setOnline] = useState(false);
  const [data, setData] = useState<EspTelemetry | null>(null);
  const [sliderDuty, setSliderDuty] = useState(50);
  const [autoMpc, setAutoMpc] = useState(false);
  const [demoHour, setDemoHour] = useState<number | null>(null);
  const [mpcEnv, setMpcEnv] = useState<"indoor" | "outdoor">("indoor");
  const [mpcReason, setMpcReason] = useState("");

  const pollEsp = async (targetIp: string) => {
    try {
      const [res, mpcRes] = await Promise.all([
        fetch(`/system/esp/data?ip=${encodeURIComponent(targetIp)}`, { credentials: "include" }),
        fetch("/system/esp/auto-mpc", { credentials: "include" }).catch(() => null),
      ]);
      if (mpcRes && mpcRes.ok) {
        const mj = await mpcRes.json();
        setAutoMpc(Boolean(mj.enabled));
        setDemoHour(mj.demo_hour ?? null);
        if (mj.env === "indoor" || mj.env === "outdoor") setMpcEnv(mj.env);
        if (mj.last_decision?.reason) setMpcReason(String(mj.last_decision.reason));
      }
      if (!res.ok) {
        setOnline(false);
        return;
      }
      const json = await res.json();
      setOnline(Boolean(json.online));
      if (json.ip) setResolvedIp(String(json.ip));
      if (json.online && json.data) {
        const d = json.data as EspTelemetry;
        setData(d);
      }
    } catch {
      setOnline(false);
    }
  };

  const toggleAutoMpc = async () => {
    const next = !autoMpc;
    const res = await fetch(`/system/esp/auto-mpc?enabled=${next}`, { credentials: "include" }).catch(() => null);
    if (res && res.ok) {
      const mj = await res.json();
      setAutoMpc(Boolean(mj.enabled));
      if (mj.last_decision?.reason) setMpcReason(String(mj.last_decision.reason));
    }
  };

  const setDemoClock = async (hr: number) => {
    const res = await fetch(`/system/esp/auto-mpc?enabled=true&demo_hour=${hr}`, { credentials: "include" }).catch(() => null);
    if (res && res.ok) {
      const mj = await res.json();
      setAutoMpc(Boolean(mj.enabled));
      setDemoHour(mj.demo_hour ?? null);
      if (mj.env === "indoor" || mj.env === "outdoor") setMpcEnv(mj.env);
      if (mj.last_decision?.reason) setMpcReason(String(mj.last_decision.reason));
    }
  };

  const toggleMpcEnv = async (nextEnv: "indoor" | "outdoor") => {
    const res = await fetch(`/system/esp/auto-mpc?env=${nextEnv}`, { credentials: "include" }).catch(() => null);
    if (res && res.ok) {
      const mj = await res.json();
      if (mj.env === "indoor" || mj.env === "outdoor") setMpcEnv(mj.env);
      if (mj.last_decision?.reason) setMpcReason(String(mj.last_decision.reason));
    }
  };

  useEffect(() => {
    pollEsp(ip);
    const id = setInterval(() => pollEsp(ip), 1000);
    return () => clearInterval(id);
  }, [ip]);

  const sendCmd = async (q: string) => {
    await fetch(`/system/esp/cmd?ip=${encodeURIComponent(ip)}&q=${encodeURIComponent(q)}`, {
      credentials: "include",
    }).catch(() => {});
    pollEsp(ip);
  };

  const isRunning = data ? data.mode !== 0 : false;
  const modeLabel =
    data?.mode === 3 ? "MANUAL" : data?.mode === 2 ? "FULL" : data?.mode === 1 ? "COAST" : "OFF";

  return (
    <div
      style={{
        margin: "12px 20px 0 20px",
        padding: "12px 16px",
        border: `1px solid ${online ? "rgba(16, 185, 129, 0.45)" : "rgba(239, 68, 68, 0.35)"}`,
        borderRadius: 10,
        background: "rgba(15, 23, 42, 0.85)",
      }}
    >
      <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 10, marginBottom: 10 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <span
            className="mono"
            style={{
              padding: "3px 8px",
              borderRadius: 6,
              fontSize: 11,
              fontWeight: 700,
              background: online ? "rgba(16, 185, 129, 0.18)" : "rgba(239, 68, 68, 0.18)",
              color: online ? "#34d399" : "#f87171",
            }}
          >
            {online ? `● ESP32 LIVE${resolvedIp ? ` (${resolvedIp})` : ""}` : "○ ESP32 OFFLINE"}
          </span>
          <strong style={{ fontSize: 14 }}>Live Peltier Control &amp; Telemetry</strong>
          {data && (
            <span className="mono" style={{ fontSize: 12, color: "#cbd5e1" }}>
              Cold: <b style={{ color: "#38bdf8" }}>{data.t_cold.toFixed(1)}°C</b> ·
              Hot: <b style={{ color: "#f97316" }}>{data.t_hot.toFixed(1)}°C</b> ·
              Box: <b>{data.t_box.toFixed(1)}°C</b> ·
              Power: <b style={{ color: "#eab308" }}>{data.p.toFixed(1)}W ({data.duty}%)</b> ·
              Bus: <b>{data.v.toFixed(2)}V / {data.i.toFixed(2)}A</b> ·
              Fault: <b style={{ color: data.fault === 0 ? "#34d399" : "#f87171" }}>{data.fault}</b>
            </span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <label className="mono" style={{ fontSize: 11, color: "#94a3b8" }}>IP:</label>
          <input
            value={ip}
            onChange={(e) => setIp(e.target.value)}
            className="mono"
            style={{
              padding: "4px 8px",
              borderRadius: 6,
              border: "1px solid #334155",
              background: "#0f172a",
              color: "#e2e8f0",
              width: 120,
              fontSize: 11,
            }}
          />
        </div>
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
        <button
          onClick={() => sendCmd(isRunning ? "mode=off" : "mode=coast")}
          style={{
            padding: "8px 16px",
            borderRadius: 8,
            border: 0,
            fontWeight: 800,
            fontSize: 12,
            cursor: "pointer",
            background: isRunning ? "#ef4444" : "#10b981",
            color: isRunning ? "#ffffff" : "#042f2e",
          }}
        >
          {isRunning ? `■ STOP SYSTEM (${modeLabel})` : "▶ START SYSTEM"}
        </button>

        <button
          onClick={() => sendCmd("mode=coast")}
          style={{ padding: "7px 12px", borderRadius: 6, border: "1px solid #334155", background: "#1e293b", color: "#fde047", fontWeight: 700, fontSize: 12, cursor: "pointer" }}
        >
          COAST (35%)
        </button>
        <button
          onClick={() => sendCmd("mode=full")}
          style={{ padding: "7px 12px", borderRadius: 6, border: "1px solid #334155", background: "#1e293b", color: "#60a5fa", fontWeight: 700, fontSize: 12, cursor: "pointer" }}
        >
          FULL (100%)
        </button>
        <button
          onClick={() => sendCmd("reset=1")}
          style={{ padding: "7px 12px", borderRadius: 6, border: "1px solid #ef4444", background: "#1e293b", color: "#fca5a5", fontWeight: 700, fontSize: 12, cursor: "pointer" }}
        >
          RESET FAULT
        </button>

        <button
          onClick={toggleAutoMpc}
          style={{
            padding: "7px 12px",
            borderRadius: 6,
            border: `1px solid ${autoMpc ? "#34d399" : "#475569"}`,
            background: autoMpc ? "rgba(16, 185, 129, 0.2)" : "#1e293b",
            color: autoMpc ? "#34d399" : "#cbd5e1",
            fontWeight: 700,
            fontSize: 12,
            cursor: "pointer",
          }}
        >
          {autoMpc ? "AUTO-MPC: ON" : "AUTO-MPC: OFF"}
        </button>

        <button
          onClick={() => setDemoClock(15.5)}
          style={{
            padding: "7px 10px",
            borderRadius: 6,
            border: `1px solid ${demoHour === 15.5 ? "#38bdf8" : "#334155"}`,
            background: demoHour === 15.5 ? "rgba(56, 189, 248, 0.2)" : "#1e293b",
            color: "#38bdf8",
            fontWeight: 700,
            fontSize: 11,
            cursor: "pointer",
          }}
        >
          Demo 15:30 Solar
        </button>
        <button
          onClick={() => setDemoClock(19.5)}
          style={{
            padding: "7px 10px",
            borderRadius: 6,
            border: `1px solid ${demoHour === 19.5 ? "#f97316" : "#334155"}`,
            background: demoHour === 19.5 ? "rgba(249, 115, 22, 0.2)" : "#1e293b",
            color: "#fb923c",
            fontWeight: 700,
            fontSize: 11,
            cursor: "pointer",
          }}
        >
          Demo 19:30 Peak
        </button>
        {demoHour !== null && (
          <button
            onClick={() => setDemoClock(-1)}
            style={{ padding: "7px 9px", borderRadius: 6, border: "1px solid #475569", background: "#0f172a", color: "#94a3b8", fontSize: 11, cursor: "pointer" }}
          >
            Real Clock
          </button>
        )}

        <div style={{ display: "flex", borderRadius: 6, overflow: "hidden", border: "1px solid #334155" }}>
          <button
            onClick={() => toggleMpcEnv("indoor")}
            style={{
              padding: "7px 9px",
              border: 0,
              background: mpcEnv === "indoor" ? "#0284c7" : "#0f172a",
              color: mpcEnv === "indoor" ? "#fff" : "#94a3b8",
              fontWeight: 700,
              fontSize: 11,
              cursor: "pointer",
            }}
          >
            Indoor
          </button>
          <button
            onClick={() => toggleMpcEnv("outdoor")}
            style={{
              padding: "7px 9px",
              border: 0,
              background: mpcEnv === "outdoor" ? "#d97706" : "#0f172a",
              color: mpcEnv === "outdoor" ? "#fff" : "#94a3b8",
              fontWeight: 700,
              fontSize: 11,
              cursor: "pointer",
            }}
          >
            Outdoor
          </button>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8, marginLeft: "auto", background: "#0b1324", padding: "5px 10px", borderRadius: 8, border: "1px solid #1e293b" }}>
          <span className="mono" style={{ fontSize: 11, color: "#94a3b8" }}>Manual PWM:</span>
          <input
            type="range"
            min={0}
            max={100}
            step={5}
            value={sliderDuty}
            onChange={(e) => setSliderDuty(Number(e.target.value))}
            style={{ width: 120, cursor: "pointer" }}
          />
          <span className="mono" style={{ fontSize: 12, fontWeight: 700, color: "#38bdf8", minWidth: 34 }}>
            {sliderDuty}%
          </span>
          <button
            onClick={() => sendCmd(`duty=${sliderDuty}`)}
            style={{ padding: "5px 10px", borderRadius: 6, border: 0, background: "#0284c7", color: "#fff", fontWeight: 700, fontSize: 11, cursor: "pointer" }}
          >
            SET
          </button>
        </div>
      </div>
      {autoMpc && mpcReason && (
        <div className="mono" style={{ marginTop: 8, fontSize: 11, color: "#34d399" }}>
          MPC Decision: {mpcReason}
        </div>
      )}
    </div>
  );
};
