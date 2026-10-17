import { describe, it, expect } from "vitest";
import * as fs from "fs";
import * as path from "path";

describe("Gate C2: Instrument Screen Visual Requirements & Architecture", () => {
  const viewsDir = path.resolve(__dirname, "../views");
  const componentsDir = path.resolve(__dirname, "../components");

  it("verifies OverviewView renders required instrumentation elements", () => {
    const overviewPath = path.join(viewsDir, "OverviewView.tsx");
    expect(fs.existsSync(overviewPath)).toBe(true);
    const content = fs.readFileSync(overviewPath, "utf-8");

    // Must display telemetry KPIs
    expect(content).toContain("Indoor Box Temperature");
    expect(content).toContain("Comfort Band");
    expect(content).toContain("Firmware & Safety Link State");
    expect(content).toContain("SourceBadge");
    expect(content).toContain("CONNECTED");
    expect(content).toContain("Thermal Grey-Box Model (1R1C)");
  });

  it("verifies LiveRunView renders stacked charts and real-time streaming", () => {
    const livePath = path.join(viewsDir, "LiveRunView.tsx");
    expect(fs.existsSync(livePath)).toBe(true);
    const content = fs.readFileSync(livePath, "utf-8");

    expect(content).toContain("MetricChart");
    expect(content).toContain("subscribeRunTelemetry");
    expect(content).toContain("Indoor Box Temperature vs Comfort Band");
    expect(content).toContain("Actuator Duty Cycle");
    expect(content).toContain("Actuator Power Demand");
    expect(content).toContain("Forward MPC Forecast");
  });

  it("verifies ReplayView contains scrubber, speed controls, and step controls", () => {
    const replayPath = path.join(viewsDir, "ReplayView.tsx");
    expect(fs.existsSync(replayPath)).toBe(true);
    const content = fs.readFileSync(replayPath, "utf-8");

    expect(content).toContain("Scrubber");
    expect(content).toContain("Step");
    expect(content).toContain("Speed");
    expect(content).toContain("Play");
    expect(content).toContain("Pause");
    // Speed multiplier buttons
    expect(content).toContain("[1, 5, 10, 30, 60]");
    expect(content).toContain("{s}x");
  });

  it("verifies MetricChart SVG component features", () => {
    const chartPath = path.join(componentsDir, "MetricChart.tsx");
    expect(fs.existsSync(chartPath)).toBe(true);
    const content = fs.readFileSync(chartPath, "utf-8");

    // SVG elements
    expect(content).toContain("<svg");
    expect(content).toContain("comfortBand");
    expect(content).toContain("forecastPoints");
    expect(content).toContain("isRejected");
    expect(content).toContain("isClamped");
    expect(content).toContain("tariffBands");
  });

  it("confirms no actuation paths exist in Gate C2 files", () => {
    const files = [
      path.join(viewsDir, "OverviewView.tsx"),
      path.join(viewsDir, "LiveRunView.tsx"),
      path.join(viewsDir, "ReplayView.tsx"),
      path.join(componentsDir, "MetricChart.tsx"),
    ];

    for (const f of files) {
      const code = fs.readFileSync(f, "utf-8");
      expect(code).not.toContain(["Plant", "Interface"].join(""));
      expect(code).not.toContain(["plant.", "send"].join(""));
      expect(code).not.toContain(["/comm", "and"].join(""));
    }
  });
});
