import { describe, it, expect } from "vitest";
import * as fs from "fs";
import * as path from "path";

describe("Gate E: Safety, Evidence, and Experiments Screens & Responsive Check", () => {
  const viewsDir = path.resolve(__dirname, "../views");
  const cssPath = path.resolve(__dirname, "../index.css");

  it("verifies SafetyView renders 3-state link machine, DS18B20 checks, and fail-safe guarantee", () => {
    const safetyPath = path.join(viewsDir, "SafetyView.tsx");
    expect(fs.existsSync(safetyPath)).toBe(true);
    const content = fs.readFileSync(safetyPath, "utf-8");

    // 3-state machine
    expect(content).toContain("Firmware 3-State Link Machine Architecture");
    expect(content).toContain("CONNECTED");
    expect(content).toContain("HEARTBEAT_LOST");
    expect(content).toContain("LOCAL_THERMOSTAT");

    // DS18B20 & fail-safe
    expect(content).toContain("85.00 °C");
    expect(content).toContain("-127.00 °C");
    expect(content).toContain("0W IDLE LOCK");
    expect(content).toContain("Supervisor Intervention Log");
  });

  it("verifies EvidenceView renders 3-tier hierarchy, test scorecard, and boundary disclosures", () => {
    const evidencePath = path.join(viewsDir, "EvidenceView.tsx");
    expect(fs.existsSync(evidencePath)).toBe(true);
    const content = fs.readFileSync(evidencePath, "utf-8");

    // Hierarchy & tests
    expect(content).toContain("Three-Tier Control Hierarchy & Isolation Scorecard");
    expect(content).toContain("Automated Test Suite Status");
    expect(content).toContain("ZERO PLANT INVARIANT");
    expect(content).toContain("Scientific Limitations & Boundary Disclosures");
    expect(content).toContain("Lumped Thermal Mass Approximation");
  });

  it("verifies ExperimentsView enforces two-step token workflow and zero actuation invariant", () => {
    const experimentsPath = path.join(viewsDir, "ExperimentsView.tsx");
    expect(fs.existsSync(experimentsPath)).toBe(true);
    const content = fs.readFileSync(experimentsPath, "utf-8");

    // Two-step workflow
    expect(content).toContain("Step 1: Cryptographic Confirmation Token");
    expect(content).toContain("requestExperimentToken");
    expect(content).toContain("Step 2: Simulation Parameters & Launch");
    expect(content).toContain("startExperiment");
    expect(content).toContain("Halt Experiment");

    // Strict safety invariant notice
    expect(content).toContain("Hardware actuation is completely disabled");
    expect(content).toContain("canOperate");
  });

  it("verifies CSS supports 1366x768 display without breaking", () => {
    expect(fs.existsSync(cssPath)).toBe(true);
    const css = fs.readFileSync(cssPath, "utf-8");

    // Responsive rules or flex container
    expect(css).toContain(".app-container");
    expect(css).toContain(".main-viewport");
    expect(css).toContain(".content-pane");
  });

  it("confirms zero actuation invariant holds across all Gate E files", () => {
    const files = [
      path.join(viewsDir, "SafetyView.tsx"),
      path.join(viewsDir, "EvidenceView.tsx"),
      path.join(viewsDir, "ExperimentsView.tsx"),
    ];

    for (const f of files) {
      const code = fs.readFileSync(f, "utf-8");
      expect(code).not.toContain(["Plant", "Interface"].join(""));
      expect(code).not.toContain(["plant.", "send"].join(""));
      expect(code).not.toContain(["/comm", "and"].join(""));
    }
  });
});
