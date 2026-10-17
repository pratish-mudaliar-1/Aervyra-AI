import React, { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { api } from "../api/client";
import {
  RunRecord,
  SpatialConfig,
  SpatialSensorStatus,
  SpatialSnapshot,
  SpatialValidationReport,
} from "../api/types";
import { SourceBadge } from "../components/SourceBadge";
import { useRun } from "../context/RunContext";
import { formatIST } from "../utils/format";

export const SpatialView: React.FC = () => {
  const { runId, setRunId, source } = useRun();
  const mountRef = useRef<HTMLDivElement>(null);

  const [spatialSource, setSpatialSource] = useState<"simulator" | "hardware">(
    source === "HARDWARE" ? "hardware" : "simulator"
  );
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string>(runId || "sim_nominal_comfort_regulation");
  const [zSlice, setZSlice] = useState<number>(0.10);
  const [scaleMode, setScaleMode] = useState<"dynamic" | "fixed">("dynamic");
  const [fixedMin, setFixedMin] = useState<number>(18.0);
  const [fixedMax, setFixedMax] = useState<number>(32.0);

  const [config, setConfig] = useState<SpatialConfig | null>(null);
  const [snapshot, setSnapshot] = useState<SpatialSnapshot | null>(null);
  const [validation, setValidation] = useState<SpatialValidationReport | null>(null);
  const [hoveredSensor, setHoveredSensor] = useState<SpatialSensorStatus | null>(null);

  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Load runs list on mount
  useEffect(() => {
    api.getRuns().then((list) => {
      setRuns(list);
      if (!runId && list.length > 0) {
        setSelectedRunId(list[0].run_id);
      }
    }).catch(() => null);
  }, []);

  // Load config & initial snapshot
  useEffect(() => {
    async function initSpatial() {
      setIsLoading(true);
      setError(null);
      try {
        const queryParams = spatialSource === "hardware"
          ? { source: "hardware" as const, batch_id: "batch-hw-enclosure-01" }
          : { source: "simulator" as const, run_id: selectedRunId || runId || undefined };

        const [cfg, rep] = await Promise.all([
          api.getSpatialConfig().catch(() => null),
          api.getSpatialValidation(queryParams).catch(() => null),
        ]);
        setConfig(cfg);
        setValidation(rep);

        const snap = await api.getSpatialSnapshot({
          ...queryParams,
          z_slice: zSlice,
        }).catch(() => null);
        setSnapshot(snap);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load spatial field telemetry.");
      } finally {
        setIsLoading(false);
      }
    }
    initSpatial();
  }, [spatialSource, selectedRunId, runId]);

  // Update snapshot when zSlice changes
  useEffect(() => {
    if (!config) return;
    const queryParams = spatialSource === "hardware"
      ? { source: "hardware" as const, batch_id: "batch-hw-enclosure-01" }
      : { source: "simulator" as const, run_id: selectedRunId || runId || undefined };
    api.getSpatialSnapshot({
      ...queryParams,
      z_slice: zSlice,
    })
      .then(setSnapshot)
      .catch(() => null);
  }, [zSlice]);

  // High-Contrast Scientific Thermal Colormap (Indigo -> Cyan -> Emerald Green -> Solar Yellow -> Hot Crimson)
  function getColorForTemp(temp: number | null, minT: number, maxT: number): THREE.Color {
    if (temp === null || isNaN(temp)) return new THREE.Color(0x9E9E9E);
    const span = Math.max(0.6, maxT - minT);
    const norm = Math.max(0, Math.min(1, (temp - minT) / span));

    let r = 0, g = 0, b = 0;
    if (norm < 0.25) {
      // 0.00 to 0.25: Indigo (#1A237E) to Cyan (#00E5FF)
      const t = norm / 0.25;
      r = 0.10 * (1 - t) + 0.00 * t;
      g = 0.14 * (1 - t) + 0.90 * t;
      b = 0.50 * (1 - t) + 1.00 * t;
    } else if (norm < 0.50) {
      // 0.25 to 0.50: Cyan (#00E5FF) to Emerald Green (#00E676)
      const t = (norm - 0.25) / 0.25;
      r = 0.00 * (1 - t) + 0.00 * t;
      g = 0.90 * (1 - t) + 0.90 * t;
      b = 1.00 * (1 - t) + 0.46 * t;
    } else if (norm < 0.75) {
      // 0.50 to 0.75: Emerald Green (#00E676) to Vivid Amber/Yellow (#FFD600)
      const t = (norm - 0.50) / 0.25;
      r = 0.00 * (1 - t) + 1.00 * t;
      g = 0.90 * (1 - t) + 0.84 * t;
      b = 0.46 * (1 - t) + 0.00 * t;
    } else {
      // 0.75 to 1.00: Vivid Amber (#FFD600) to Burning Hot Crimson (#D50000)
      const t = (norm - 0.75) / 0.25;
      r = 1.00 * (1 - t) + 0.84 * t;
      g = 0.84 * (1 - t) + 0.00 * t;
      b = 0.00;
    }
    return new THREE.Color(r, g, b);
  }

  // Three.js Scene Setup & Interactive Orbit Controller
  useEffect(() => {
    if (!mountRef.current || !snapshot || !config) return;

    const width = mountRef.current.clientWidth || 700;
    const height = 440;

    // 1. Scene, Camera, Renderer
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xF7F6F2); // Matches engineering off-white

    const camera = new THREE.PerspectiveCamera(45, width / height, 0.1, 100);
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setSize(width, height);
    renderer.setPixelRatio(window.devicePixelRatio || 1);

    mountRef.current.innerHTML = "";
    mountRef.current.appendChild(renderer.domElement);

    // 2. Lighting
    const ambientLight = new THREE.AmbientLight(0xffffff, 0.85);
    scene.add(ambientLight);
    const dirLight = new THREE.DirectionalLight(0xffffff, 0.4);
    dirLight.position.set(5, 10, 7);
    scene.add(dirLight);

    // 3. Enclosure Dimensions
    const encL = config.enclosure.length_m || 0.30;
    const encW = config.enclosure.width_m || 0.30;
    const encH = config.enclosure.height_m || 0.20;

    // Enclosure Wireframe
    const boxGeo = new THREE.BoxGeometry(encL, encH, encW);
    const edges = new THREE.EdgesGeometry(boxGeo);
    const lineMat = new THREE.LineBasicMaterial({ color: 0x444444, linewidth: 1.5 });
    const wireframe = new THREE.LineSegments(edges, lineMat);
    wireframe.position.set(0, encH / 2, 0);
    scene.add(wireframe);

    // Floor Grid
    const gridHelper = new THREE.GridHelper(Math.max(encL, encW) * 1.5, 10, 0xCCCCCC, 0xE0E0DC);
    gridHelper.position.set(0, 0, 0);
    scene.add(gridHelper);

    // Dynamic temperature domain with minimum 0.8°C spread for vivid contrast
    let minT = scaleMode === "fixed" ? fixedMin : (snapshot.field.scale.min_c ?? 20.0);
    let maxT = scaleMode === "fixed" ? fixedMax : (snapshot.field.scale.max_c ?? 30.0);
    if (scaleMode === "dynamic" && maxT - minT < 0.8) {
      const mid = (maxT + minT) / 2;
      minT = mid - 0.75;
      maxT = mid + 0.75;
    }

    // 4. Sliced Temperature Field Plane (Canvas Texture)
    if (snapshot.field.estimates && snapshot.field.estimates.length > 0) {
      const estimates = snapshot.field.estimates;
      const ny = estimates.length;
      const nx = estimates[0]?.length || 1;

      const canvas = document.createElement("canvas");
      canvas.width = nx;
      canvas.height = ny;
      const ctx = canvas.getContext("2d");

      if (ctx) {
        const imgData = ctx.createImageData(nx, ny);
        for (let j = 0; j < ny; j++) {
          for (let i = 0; i < nx; i++) {
            const val = estimates[j][i];
            const pIdx = (j * nx + i) * 4;
            if (val !== null && !isNaN(val)) {
              const c = getColorForTemp(val, minT, maxT);
              imgData.data[pIdx] = Math.round(c.r * 255);
              imgData.data[pIdx + 1] = Math.round(c.g * 255);
              imgData.data[pIdx + 2] = Math.round(c.b * 255);
              imgData.data[pIdx + 3] = 230; // High vivid opacity
            } else {
              // Masked outside convex hull
              imgData.data[pIdx] = 240;
              imgData.data[pIdx + 1] = 240;
              imgData.data[pIdx + 2] = 236;
              imgData.data[pIdx + 3] = 0; // Transparent outside
            }
          }
        }
        ctx.putImageData(imgData, 0, 0);

        const texture = new THREE.CanvasTexture(canvas);
        texture.magFilter = THREE.LinearFilter;
        texture.minFilter = THREE.LinearFilter;

        const planeGeo = new THREE.PlaneGeometry(encL, encW);
        const planeMat = new THREE.MeshBasicMaterial({
          map: texture,
          transparent: true,
          side: THREE.DoubleSide,
        });
        const slicePlane = new THREE.Mesh(planeGeo, planeMat);
        slicePlane.rotation.x = Math.PI / 2;
        slicePlane.position.set(0, zSlice, 0);
        scene.add(slicePlane);
      }
    }

    // 5. Sensor Spheres
    const sensorMeshes: THREE.Mesh[] = [];
    const sphereGeo = new THREE.SphereGeometry(0.012, 16, 16);

    snapshot.sensors.forEach((s) => {
      const col = getColorForTemp(s.latest_value, minT, maxT);
      const sphereMat = new THREE.MeshStandardMaterial({
        color: col,
        emissive: col,
        emissiveIntensity: 0.4,
        roughness: 0.2,
        metalness: 0.1,
      });
      const mesh = new THREE.Mesh(sphereGeo, sphereMat);

      // Coordinate mapping: Chamber center is (0, 0, 0)
      const x = s.position.x - encL / 2;
      const y = s.position.z; // vertical
      const z = s.position.y - encW / 2;

      mesh.position.set(x, y, z);
      (mesh as unknown as { userData: { sensor: SpatialSensorStatus } }).userData = { sensor: s };
      scene.add(mesh);
      sensorMeshes.push(mesh);
    });

    // 6. Camera Position & Orbit Rotation Controls
    let radius = Math.max(encL, encW, encH) * 2.4;
    let theta = Math.PI / 4;
    let phi = Math.PI / 3;

    function updateCamera() {
      camera.position.x = radius * Math.sin(phi) * Math.sin(theta);
      camera.position.y = radius * Math.cos(phi) + encH / 2;
      camera.position.z = radius * Math.sin(phi) * Math.cos(theta);
      camera.lookAt(0, encH / 2, 0);
    }
    updateCamera();

    // Mouse Interaction
    let isDragging = false;
    let prevMouseX = 0;
    let prevMouseY = 0;

    const onMouseDown = (e: MouseEvent) => {
      isDragging = true;
      prevMouseX = e.clientX;
      prevMouseY = e.clientY;
    };

    const onMouseMove = (e: MouseEvent) => {
      // Raycasting for sensor hover
      const rect = renderer.domElement.getBoundingClientRect();
      const mouse = new THREE.Vector2(
        ((e.clientX - rect.left) / rect.width) * 2 - 1,
        -((e.clientY - rect.top) / rect.height) * 2 + 1
      );
      const raycaster = new THREE.Raycaster();
      raycaster.setFromCamera(mouse, camera);
      const intersects = raycaster.intersectObjects(sensorMeshes);

      if (intersects.length > 0) {
        const targetSensor = (intersects[0].object as unknown as { userData: { sensor: SpatialSensorStatus } }).userData.sensor;
        setHoveredSensor(targetSensor);
        renderer.domElement.style.cursor = "pointer";
      } else {
        setHoveredSensor(null);
        renderer.domElement.style.cursor = isDragging ? "grabbing" : "default";
      }

      if (!isDragging) return;

      const deltaX = e.clientX - prevMouseX;
      const deltaY = e.clientY - prevMouseY;
      prevMouseX = e.clientX;
      prevMouseY = e.clientY;

      theta -= deltaX * 0.008;
      phi = Math.max(0.1, Math.min(Math.PI / 2 - 0.05, phi - deltaY * 0.008));
      updateCamera();
    };

    const onMouseUp = () => {
      isDragging = false;
    };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      radius = Math.max(0.8, Math.min(6.0, radius + e.deltaY * 0.002));
      updateCamera();
    };

    const dom = renderer.domElement;
    dom.addEventListener("mousedown", onMouseDown);
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
    dom.addEventListener("wheel", onWheel, { passive: false });

    // Animation loop
    let animId: number;
    const animate = () => {
      animId = requestAnimationFrame(animate);
      renderer.render(scene, camera);
    };
    animate();

    return () => {
      cancelAnimationFrame(animId);
      dom.removeEventListener("mousedown", onMouseDown);
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
      dom.removeEventListener("wheel", onWheel);
      renderer.dispose();
    };
  }, [snapshot, config, zSlice, scaleMode, fixedMin, fixedMax]);

  let effectiveMinT = scaleMode === "fixed" ? fixedMin : (snapshot?.field.scale.min_c ?? 20.0);
  let effectiveMaxT = scaleMode === "fixed" ? fixedMax : (snapshot?.field.scale.max_c ?? 30.0);
  if (scaleMode === "dynamic" && effectiveMaxT - effectiveMinT < 0.8) {
    const mid = (effectiveMaxT + effectiveMinT) / 2;
    effectiveMinT = mid - 0.75;
    effectiveMaxT = mid + 0.75;
  }

  return (
    <div>
      {/* View Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 4px 0", fontSize: 18 }}>Spatial 3D Temperature Field</h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Three.js interactive chamber view, 3D IDW thermal field slice, and Leave-One-Out Cross-Validation (LOOCV)
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          {spatialSource === "simulator" ? (
            <select
              className="select-field"
              value={selectedRunId}
              onChange={(e) => {
                setSelectedRunId(e.target.value);
                setRunId(e.target.value);
              }}
              style={{ minWidth: 260 }}
            >
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.run_id} ({r.step_count} steps)
                </option>
              ))}
            </select>
          ) : (
            <span className="mono" style={{ fontSize: 11, padding: "4px 8px", background: "var(--bg-hardware)", color: "var(--color-hardware)", borderRadius: 3 }}>
              Batch: batch-hw-enclosure-01 (4 Sensors)
            </span>
          )}

          <select
            className="select-field"
            value={spatialSource}
            onChange={(e) => setSpatialSource(e.target.value as "simulator" | "hardware")}
          >
            <option value="simulator">SIMULATOR</option>
            <option value="hardware">HARDWARE</option>
          </select>
          <SourceBadge source={spatialSource === "hardware" ? "HARDWARE" : "SIMULATOR"} />
        </div>
      </div>

      {/* Loading and Error states */}
      {isLoading && !snapshot && (
        <div className="mono" style={{ padding: 24, color: "var(--text-muted)" }}>
          LOADING 3D SPATIAL TELEMETRY...
        </div>
      )}

      {error && !snapshot && (
        <div className="error-panel" style={{ marginBottom: 16 }}>
          {error}
        </div>
      )}

      {/* Reduced Confidence Banner if applicable */}
      {snapshot && snapshot.reduced_confidence && (
        <div
          className="notice-panel"
          style={{
            borderLeft: "4px solid var(--color-warning)",
            marginBottom: 16,
            fontSize: 12,
          }}
        >
          <strong>Low Spatial Confidence Warning:</strong> Fewer than 3 valid indoor sensors are reporting data (
          {snapshot.valid_sensor_count} active). The spatial interpolation field is operating in degraded mode.
        </div>
      )}

      {/* 3D Viewport & Control Layout */}
      <div style={{ display: "grid", gridTemplateColumns: "1fr 320px", gap: 16, marginBottom: 16 }}>
        {/* Three.js Canvas Panel */}
        <div className="instrument-section" style={{ position: "relative", minHeight: 450 }}>
          <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
            <span>3D Thermal Field Slice (Z = {zSlice.toFixed(2)} m) {snapshot?.timestamp ? `— Snapshot: ${formatIST(snapshot.timestamp)}` : ""}</span>
            {snapshot && snapshot.field.scale.min_c !== null && snapshot.field.scale.max_c !== null && (
              <span className="mono" style={{ fontSize: 11 }}>
                Span: {snapshot.field.scale.min_c.toFixed(1)}°C to {snapshot.field.scale.max_c.toFixed(1)}°C
              </span>
            )}
          </div>

          <div ref={mountRef} style={{ width: "100%", height: 380, outline: "none" }} />

          {/* Thermal Colorbar Heatmap Legend */}
          <div style={{ padding: "8px 12px", borderTop: "1px solid var(--border-hairline)", background: "var(--bg-main)" }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, marginBottom: 4 }}>
              <span className="mono" style={{ color: "#1A237E", fontWeight: 600 }}>
                {effectiveMinT.toFixed(1)} °C (Coolest Zone)
              </span>
              <span className="mono" style={{ color: "#00E676", fontWeight: 600 }}>
                {((effectiveMinT + effectiveMaxT) / 2).toFixed(1)} °C (Nominal)
              </span>
              <span className="mono" style={{ color: "#D50000", fontWeight: 600 }}>
                {effectiveMaxT.toFixed(1)} °C (Plenum Peak)
              </span>
            </div>
            <div
              style={{
                height: 12,
                borderRadius: 2,
                background: "linear-gradient(to right, #1A237E 0%, #00E5FF 25%, #00E676 50%, #FFD600 75%, #D50000 100%)",
                boxShadow: "inset 0 1px 2px rgba(0,0,0,0.1)",
              }}
            />
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10, color: "var(--text-muted)", marginTop: 2 }}>
              <span>Boundary Heat Sinks</span>
              <span>Continuous 3D IDW Field</span>
              <span>Thermal Buoyancy Hotspot</span>
            </div>
          </div>

          {/* Hover Tooltip Overlay */}
          {hoveredSensor && (
            <div
              className="mono"
              style={{
                position: "absolute",
                bottom: 12,
                left: 12,
                backgroundColor: "rgba(255, 255, 255, 0.95)",
                border: "1px solid var(--border-hairline)",
                padding: "8px 12px",
                fontSize: 11,
                boxShadow: "0 2px 4px rgba(0,0,0,0.05)",
                lineHeight: 1.5,
              }}
            >
              <div><strong>{hoveredSensor.label}</strong> ({hoveredSensor.id})</div>
              <div>Position: ({hoveredSensor.position.x.toFixed(2)}, {hoveredSensor.position.y.toFixed(2)}, {hoveredSensor.position.z.toFixed(2)}) m</div>
              <div>
                Reading: <strong>{hoveredSensor.latest_value !== null ? `${hoveredSensor.latest_value.toFixed(2)} °C` : "NULL"}</strong>
              </div>
              <div style={{ color: hoveredSensor.is_valid ? "var(--color-ok)" : "var(--color-fault)" }}>
                Status: {hoveredSensor.is_valid ? "VALID" : `FAULT (${hoveredSensor.fault_reason})`}
              </div>
            </div>
          )}
        </div>

        {/* Spatial Slicing & Colormap Controls */}
        <div className="instrument-section">
          <div className="section-header">Field Slicing & Thermal Domain</div>
          <div className="section-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            {/* Z-Slice Height Slider */}
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
                <label>Vertical Slice Height (Z):</label>
                <span className="mono"><strong>{zSlice.toFixed(2)} m</strong> / {config?.enclosure.height_m.toFixed(2)} m</span>
              </div>
              <input
                type="range"
                min={0.0}
                max={config?.enclosure.height_m || 0.6}
                step={0.02}
                value={zSlice}
                onChange={(e) => setZSlice(Number(e.target.value))}
                style={{ width: "100%" }}
              />
            </div>

            {/* Scale Mode Selector */}
            <div>
              <label style={{ display: "block", fontSize: 12, marginBottom: 6 }}>Colormap Scale Mode:</label>
              <div style={{ display: "flex", gap: 10 }}>
                <button
                  onClick={() => setScaleMode("dynamic")}
                  className={scaleMode === "dynamic" ? "btn-primary" : "btn-secondary"}
                  style={{ flex: 1, fontSize: 11 }}
                >
                  Dynamic Field Bounds
                </button>
                <button
                  onClick={() => setScaleMode("fixed")}
                  className={scaleMode === "fixed" ? "btn-primary" : "btn-secondary"}
                  style={{ flex: 1, fontSize: 11 }}
                >
                  Fixed Bounds
                </button>
              </div>
            </div>

            {scaleMode === "fixed" && (
              <div style={{ display: "flex", gap: 10 }}>
                <div>
                  <label style={{ fontSize: 11 }}>Min Temp (°C):</label>
                  <input
                    type="number"
                    className="input-field"
                    value={fixedMin}
                    onChange={(e) => setFixedMin(Number(e.target.value))}
                    style={{ width: "100%", fontSize: 11 }}
                  />
                </div>
                <div>
                  <label style={{ fontSize: 11 }}>Max Temp (°C):</label>
                  <input
                    type="number"
                    className="input-field"
                    value={fixedMax}
                    onChange={(e) => setFixedMax(Number(e.target.value))}
                    style={{ width: "100%", fontSize: 11 }}
                  />
                </div>
              </div>
            )}

            {/* Sensor Status Summary */}
            <div>
              <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>Sensor Network Health:</div>
              <div style={{ fontSize: 12 }}>
                Active Indoor Sensors: <strong>{snapshot?.valid_sensor_count ?? 0}</strong> / {config?.sensors.length ?? 0}
              </div>
              <div style={{ fontSize: 12, marginTop: 4 }}>
                Interpolation Algorithm: <strong>3D IDW (p=2.0)</strong>
              </div>
              <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                Convex-hull margin clamped to 0.15m
              </div>
            </div>

            <div
              style={{
                fontSize: 11,
                color: "var(--text-muted)",
                lineHeight: 1.5,
                background: "var(--bg-main)",
                padding: "8px 10px",
                border: "1px solid var(--border-hairline)",
              }}
            >
              <strong>3D Navigation:</strong> Click and drag with mouse to orbit chamber view. Scroll mouse wheel to zoom in / out. Hover over spheres to inspect sensor telemetry.
            </div>
          </div>
        </div>
      </div>

      {/* Leave-One-Out Cross-Validation (LOOCV) Panel */}
      <div className="instrument-section" style={{ marginBottom: 16 }}>
        <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
          <span>Leave-One-Out Cross-Validation (LOOCV) Accuracy Report</span>
          {validation && (
            <span className="mono" style={{ fontSize: 11 }}>
              Overall RMSE: <strong>{validation.overall_rmse_c.toFixed(3)} °C</strong> | Bias: <strong>{validation.overall_bias_c.toFixed(3)} °C</strong>
            </span>
          )}
        </div>
        <div className="section-body">
          {!validation || validation.sensor_errors.length === 0 ? (
            <div style={{ textAlign: "center", padding: "16px 0", color: "var(--text-muted)", fontSize: 12 }}>
              No LOOCV accuracy data available. Run validation across logged series to populate sensor residuals.
            </div>
          ) : (
            <table className="ruled-table">
              <thead>
                <tr>
                  <th>Sensor ID</th>
                  <th>Evaluated Samples</th>
                  <th>Mean Measured</th>
                  <th>Mean Estimated</th>
                  <th>LOOCV RMSE (°C)</th>
                  <th>LOOCV Bias (°C)</th>
                </tr>
              </thead>
              <tbody>
                {validation.sensor_errors.map((s) => (
                  <tr key={s.sensor_id}>
                    <td className="mono" style={{ fontWeight: 600 }}>{s.sensor_id}</td>
                    <td className="mono">{s.samples}</td>
                    <td className="mono">{s.mean_measured_c.toFixed(2)} °C</td>
                    <td className="mono">{s.mean_estimated_c.toFixed(2)} °C</td>
                    <td className="mono" style={{ color: s.rmse_c > 1.0 ? "var(--color-warning)" : "var(--color-ok)" }}>
                      {s.rmse_c.toFixed(3)} °C
                    </td>
                    <td className="mono">{s.bias_c.toFixed(3)} °C</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
};
