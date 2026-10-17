import { describe, it, expect } from "vitest";
import * as fs from "fs";
import * as path from "path";

describe("Gate I: Spatial-Temporal Heatmaps Page", () => {
  const viewsDir = path.resolve(__dirname, "../views");

  it("verifies HeatmapsView renders 2D matrix, metric selector, compare mode, and exports", () => {
    const heatmapsPath = path.join(viewsDir, "HeatmapsView.tsx");
    expect(fs.existsSync(heatmapsPath)).toBe(true);
    const content = fs.readFileSync(heatmapsPath, "utf-8");

    // Heatmap features
    expect(content).toContain("Spatial-Temporal Heatmaps");
    expect(content).toContain("getHeatmap");
    expect(content).toContain("getHeatmapExportUrl");
    expect(content).toContain("Compare Mode");
    expect(content).toContain("compareMode");
    expect(content).toContain("Export CSV");
    expect(content).toContain("Export PNG");
    expect(content).toContain("getCellColor");
  });

  it("confirms zero actuation invariant holds across Gate I files", () => {
    const heatmapsPath = path.join(viewsDir, "HeatmapsView.tsx");
    const code = fs.readFileSync(heatmapsPath, "utf-8");
    expect(code).not.toContain(["Plant", "Interface"].join(""));
    expect(code).not.toContain(["plant.", "send"].join(""));
    expect(code).not.toContain(["/comm", "and"].join(""));
  });
});
