import React, { useState } from "react";
import { formatIST } from "../utils/format";

export interface DataPoint {
  ts: string;
  value: number | null;
  label?: string;
  isRejected?: boolean;
  isClamped?: boolean;
}

export interface TariffBand {
  startTs: string;
  endTs: string;
  rate: number;
  name: string;
  color: string;
}

interface MetricChartProps {
  title: string;
  points: DataPoint[];
  forecastPoints?: DataPoint[];
  unit: string;
  comfortBand?: { low: number; high: number };
  tariffBands?: TariffBand[];
  height?: number;
  strokeColor?: string;
}

export const MetricChart: React.FC<MetricChartProps> = ({
  title,
  points,
  forecastPoints = [],
  unit,
  comfortBand,
  tariffBands = [],
  height = 200,
  strokeColor = "#111111",
}) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  if (!points || points.length === 0) {
    return (
      <div className="instrument-section">
        <div className="section-header">{title}</div>
        <div className="section-body" style={{ textAlign: "center", color: "var(--text-muted)", padding: 40 }}>
          No data yet
        </div>
      </div>
    );
  }

  // Calculate domain
  const validValues = [
    ...points.map((p) => p.value).filter((v): v is number => v !== null && !isNaN(v)),
    ...forecastPoints.map((p) => p.value).filter((v): v is number => v !== null && !isNaN(v)),
  ];

  if (comfortBand) {
    validValues.push(comfortBand.low, comfortBand.high);
  }

  let minVal = validValues.length > 0 ? Math.min(...validValues) : 0;
  let maxVal = validValues.length > 0 ? Math.max(...validValues) : 100;
  if (minVal === maxVal) {
    minVal -= 1;
    maxVal += 1;
  }
  const valRange = maxVal - minVal;

  const padLeft = 55;
  const padRight = 20;
  const padTop = 20;
  const padBottom = 25;
  const chartWidth = 700; // viewBox width
  const plotWidth = chartWidth - padLeft - padRight;
  const plotHeight = height - padTop - padBottom;

  const totalPoints = points.length + forecastPoints.length;

  function getX(index: number): number {
    return padLeft + (index / Math.max(1, totalPoints - 1)) * plotWidth;
  }

  function getY(val: number): number {
    const norm = (val - minVal) / (valRange || 1);
    return padTop + plotHeight * (1 - norm);
  }

  // Build path for historical points
  let pathD = "";
  points.forEach((p, i) => {
    if (p.value !== null) {
      const x = getX(i);
      const y = getY(p.value);
      pathD += pathD === "" ? `M ${x.toFixed(1)} ${y.toFixed(1)}` : ` L ${x.toFixed(1)} ${y.toFixed(1)}`;
    }
  });

  // Build forecast dashed path
  let forecastD = "";
  if (forecastPoints.length > 0 && points.length > 0) {
    const lastHist = points[points.length - 1];
    if (lastHist.value !== null) {
      forecastD = `M ${getX(points.length - 1).toFixed(1)} ${getY(lastHist.value).toFixed(1)}`;
      forecastPoints.forEach((p, idx) => {
        if (p.value !== null) {
          const x = getX(points.length + idx);
          const y = getY(p.value);
          forecastD += ` L ${x.toFixed(1)} ${y.toFixed(1)}`;
        }
      });
    }
  }

  // Grid tick marks
  const numTicks = 4;
  const ticks = Array.from({ length: numTicks + 1 }, (_, i) => minVal + (valRange / numTicks) * i);

  const hoverPoint = hoverIdx !== null && hoverIdx < points.length ? points[hoverIdx] : null;

  return (
    <div className="instrument-section" style={{ marginBottom: 16 }}>
      <div className="section-header" style={{ display: "flex", justifyContent: "space-between" }}>
        <span>{title}</span>
        {hoverPoint && (
          <span className="mono" style={{ fontSize: 12, fontWeight: 500 }}>
            {formatIST(hoverPoint.ts, { timeOnly: true })}:{" "}
            <strong>
              {hoverPoint.value !== null ? hoverPoint.value.toFixed(2) : "null"} {unit}
            </strong>
            {hoverPoint.isRejected && <span style={{ color: "var(--color-fault)", marginLeft: 6 }}>[REJECTED]</span>}
            {hoverPoint.isClamped && <span style={{ color: "var(--color-warning)", marginLeft: 6 }}>[CLAMPED]</span>}
          </span>
        )}
      </div>

      <div style={{ padding: "8px 14px", overflowX: "auto" }}>
        <svg
          viewBox={`0 0 ${chartWidth} ${height}`}
          style={{ width: "100%", height: "auto", display: "block" }}
          onMouseLeave={() => setHoverIdx(null)}
        >
          {/* Tariff Bands Background */}
          {tariffBands && tariffBands.length > 0 && points.length > 0 && (
            <g className="tariff-bands" opacity={0.15}>
              {tariffBands.map((tb, idx) => (
                <rect
                  key={idx}
                  x={padLeft + (idx / tariffBands.length) * plotWidth}
                  y={padTop}
                  width={plotWidth / tariffBands.length}
                  height={plotHeight}
                  fill={tb.color || "#FFB300"}
                />
              ))}
            </g>
          )}

          {/* Comfort Band Shading */}
          {comfortBand && (
            <rect
              x={padLeft}
              y={getY(comfortBand.high)}
              width={plotWidth}
              height={Math.max(0, getY(comfortBand.low) - getY(comfortBand.high))}
              fill="#E8F5E9"
              opacity={0.6}
            />
          )}

          {/* Grid lines & Y-axis labels */}
          {ticks.map((t, idx) => {
            const y = getY(t);
            return (
              <g key={idx}>
                <line
                  x1={padLeft}
                  y1={y}
                  x2={chartWidth - padRight}
                  y2={y}
                  stroke="#E0E0DC"
                  strokeWidth={1}
                  strokeDasharray="2,2"
                />
                <text
                  x={padLeft - 6}
                  y={y + 3}
                  textAnchor="end"
                  fontSize={10}
                  fill="var(--text-muted)"
                  className="mono"
                >
                  {t.toFixed(1)}
                </text>
              </g>
            );
          })}

          {/* Actual series path */}
          {pathD && <path d={pathD} fill="none" stroke={strokeColor} strokeWidth={1.5} />}

          {/* Forecast trajectory (dashed forward projection) */}
          {forecastD && (
            <path
              d={forecastD}
              fill="none"
              stroke="#555555"
              strokeWidth={1.5}
              strokeDasharray="4,3"
            />
          )}

          {/* Markers for rejected and clamped points */}
          {points.map((p, i) => {
            if (p.isRejected) {
              const x = getX(i);
              const y = p.value !== null ? getY(p.value) : getY(minVal);
              return (
                <g key={`rej-${i}`}>
                  <circle cx={x} cy={y} r={4} fill="var(--color-fault)" />
                  <line x1={x - 3} y1={y - 3} x2={x + 3} y2={y + 3} stroke="#FFFFFF" strokeWidth={1.5} />
                  <line x1={x + 3} y1={y - 3} x2={x - 3} y2={y + 3} stroke="#FFFFFF" strokeWidth={1.5} />
                </g>
              );
            }
            if (p.isClamped && p.value !== null) {
              const x = getX(i);
              const y = getY(p.value);
              return <rect key={`clp-${i}`} x={x - 3} y={y - 3} width={6} height={6} fill="var(--color-warning)" />;
            }
            return null;
          })}

          {/* Transparent interactive hover columns */}
          {points.map((_, i) => {
            const colWidth = plotWidth / points.length;
            const x = getX(i) - colWidth / 2;
            return (
              <rect
                key={`hover-${i}`}
                x={x}
                y={padTop}
                width={colWidth}
                height={plotHeight}
                fill="transparent"
                onMouseEnter={() => setHoverIdx(i)}
                style={{ cursor: "crosshair" }}
              />
            );
          })}

          {/* Hover indicator crosshair */}
          {hoverIdx !== null && hoverIdx < points.length && (
            <line
              x1={getX(hoverIdx)}
              y1={padTop}
              x2={getX(hoverIdx)}
              y2={height - padBottom}
              stroke="var(--text-muted)"
              strokeWidth={1}
              strokeDasharray="2,2"
            />
          )}
        </svg>
      </div>
    </div>
  );
};
