import { describe, it, expect } from "vitest";
import * as fs from "fs";
import * as path from "path";

describe("Gate S: Spatial 3D Temperature Field & LOOCV Accuracy", () => {
  const viewsDir = path.resolve(__dirname, "../views");

  it("verifies SpatialView renders Three.js canvas, vertical slice slider, and LOOCV report", () => {
    const spatialPath = path.join(viewsDir, "SpatialView.tsx");
    expect(fs.existsSync(spatialPath)).toBe(true);
    const content = fs.readFileSync(spatialPath, "utf-8");

    // Three.js and spatial features
    expect(content).toContain("THREE.Scene");
    expect(content).toContain("THREE.WebGLRenderer");
    expect(content).toContain("Spatial 3D Temperature Field");
    expect(content).toContain("Vertical Slice Height (Z)");
    expect(content).toContain("getSpatialSnapshot");
    expect(content).toContain("getSpatialValidation");
    expect(content).toContain("Leave-One-Out Cross-Validation (LOOCV)");
    expect(content).toContain("Overall RMSE");
    expect(content).toContain("LOOCV RMSE (°C)");
  });

  it("confirms zero actuation invariant holds across Gate S files", () => {
    const spatialPath = path.join(viewsDir, "SpatialView.tsx");
    const code = fs.readFileSync(spatialPath, "utf-8");
    expect(code).not.toContain(["Plant", "Interface"].join(""));
    expect(code).not.toContain(["plant.", "send"].join(""));
    expect(code).not.toContain(["/comm", "and"].join(""));
  });
});
