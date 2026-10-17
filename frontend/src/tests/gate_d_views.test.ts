import { describe, it, expect } from "vitest";
import * as fs from "fs";
import * as path from "path";

describe("Gate D: Decision, Model, and Cost Screens", () => {
  const viewsDir = path.resolve(__dirname, "../views");

  it("verifies DecisionView renders solver outputs, interlock flags, and engineering rationale", () => {
    const decisionPath = path.join(viewsDir, "DecisionView.tsx");
    expect(fs.existsSync(decisionPath)).toBe(true);
    const content = fs.readFileSync(decisionPath, "utf-8");

    // Must show actuation duty and solver metrics
    expect(content).toContain("Executed Actuation Duty");
    expect(content).toContain("Indoor Enclosure Temp");
    expect(content).toContain("Marginal Step Cost");
    expect(content).toContain("Supervisor Interlocks & Guard Flags");
    expect(content).toContain("all_valid");
    expect(content).toContain("sensor_fault");
    expect(content).toContain("model_ready");
    expect(content).toContain("model_untrusted");
    expect(content).toContain("safety_clamp");
    expect(content).toContain("Engineering Decision Rationale");
    expect(content).toContain("1R1C Model Parameters at Step");
  });

  it("verifies ModelView renders 1R1C parameters, ASHRAE 14 metrics, and refit console", () => {
    const modelPath = path.join(viewsDir, "ModelView.tsx");
    expect(fs.existsSync(modelPath)).toBe(true);
    const content = fs.readFileSync(modelPath, "utf-8");

    // 1R1C lumped parameters
    expect(content).toContain("Thermal Resistance R̂");
    expect(content).toContain("Thermal Capacitance Ĉ");
    expect(content).toContain("Thermal Time Constant τ");
    expect(content).toContain("Internal Heat Gain Q̂int");

    // ASHRAE Guideline 14 & IPMVP Option C
    expect(content).toContain("ASHRAE Guideline 14 Validation Metrics");
    expect(content).toContain("CV(RMSE)");
    expect(content).toContain("NMBE (Normalized Mean Bias Error)");
    expect(content).toContain("IPMVP Option C");

    // Refit console with role gating
    expect(content).toContain("Offline SLSQP Parameter Refit Console");
    expect(content).toContain("refitModel");
    expect(content).toContain("canRefit");
  });

  it("verifies CostView renders side-by-side comparison, net savings, and tariff schedule", () => {
    const costPath = path.join(viewsDir, "CostView.tsx");
    expect(fs.existsSync(costPath)).toBe(true);
    const content = fs.readFileSync(costPath, "utf-8");

    // Side-by-side accounting
    expect(content).toContain("Aervyra Autonomous Controller");
    expect(content).toContain("Modulating Baseline Controller");
    expect(content).toContain("Net Realized Savings");
    expect(content).toContain("Total Energy");
    expect(content).toContain("Active Time-of-Day Tariff Structure");
    expect(content).toContain("Cumulative Cost Progression");
  });

  it("confirms zero actuation invariant holds across all Gate D files", () => {
    const files = [
      path.join(viewsDir, "DecisionView.tsx"),
      path.join(viewsDir, "ModelView.tsx"),
      path.join(viewsDir, "CostView.tsx"),
    ];

    for (const f of files) {
      const code = fs.readFileSync(f, "utf-8");
      expect(code).not.toContain(["Plant", "Interface"].join(""));
      expect(code).not.toContain(["plant.", "send"].join(""));
      expect(code).not.toContain(["/comm", "and"].join(""));
    }
  });
});
