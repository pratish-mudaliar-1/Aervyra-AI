import { describe, it, expect } from "vitest";
import { NAV_ROUTES } from "../components/LeftRail";
import { Role } from "../api/types";
import * as fs from "fs";
import * as path from "path";

const ROLE_RANK: Record<Role, number> = {
  viewer: 1,
  operator: 2,
  engineer: 3,
  admin: 4,
};

function hasRole(userRole: Role, minRole: Role): boolean {
  return ROLE_RANK[userRole] >= ROLE_RANK[minRole];
}

describe("Gate C1: Role Matrix & Navigation Hierarchy", () => {
  it("verifies viewer role access matches PERMISSIONS.md", () => {
    const viewerAllowed = NAV_ROUTES.filter((r) => hasRole("viewer", r.minRole)).map((r) => r.id);
    expect(viewerAllowed).toContain("overview");
    expect(viewerAllowed).toContain("live");
    expect(viewerAllowed).toContain("decision");
    expect(viewerAllowed).toContain("model");
    expect(viewerAllowed).toContain("cost");
    expect(viewerAllowed).toContain("safety");
    expect(viewerAllowed).toContain("evidence");
    expect(viewerAllowed).toContain("replay");
    expect(viewerAllowed).toContain("heatmaps");
    // spatial disabled in hardware adaptation per D-R1-05
    expect(viewerAllowed).not.toContain("spatial");

    // Viewer MUST NOT access higher tiers
    expect(viewerAllowed).not.toContain("experiments");
    expect(viewerAllowed).not.toContain("import");
    expect(viewerAllowed).not.toContain("users");
    expect(viewerAllowed).not.toContain("audit");
  });

  it("verifies operator role inherits viewer and gains experiments", () => {
    const operatorAllowed = NAV_ROUTES.filter((r) => hasRole("operator", r.minRole)).map((r) => r.id);
    expect(operatorAllowed).toContain("overview");
    expect(operatorAllowed).toContain("experiments");
    expect(operatorAllowed).not.toContain("import");
    expect(operatorAllowed).not.toContain("users");
    expect(operatorAllowed).not.toContain("audit");
  });

  it("verifies engineer role inherits operator and gains data import", () => {
    const engineerAllowed = NAV_ROUTES.filter((r) => hasRole("engineer", r.minRole)).map((r) => r.id);
    expect(engineerAllowed).toContain("experiments");
    expect(engineerAllowed).toContain("import");
    expect(engineerAllowed).not.toContain("users");
    expect(engineerAllowed).not.toContain("audit");
  });

  it("verifies admin role has full access to all 14 screens", () => {
    const adminAllowed = NAV_ROUTES.filter((r) => hasRole("admin", r.minRole)).map((r) => r.id);
    expect(adminAllowed.length).toBe(NAV_ROUTES.length);
    expect(adminAllowed).toContain("users");
    expect(adminAllowed).toContain("audit");
  });
});

describe("Gate C1: Zero Actuation Hard Invariant", () => {
  it("scans all frontend source files asserting no hardware command or PlantInterface reference", () => {
    const srcDir = path.resolve(__dirname, "..");
    function getFiles(dir: string): string[] {
      const subdirs = fs.readdirSync(dir);
      const files: string[] = [];
      for (const sub of subdirs) {
        const res = path.resolve(dir, sub);
        if (fs.statSync(res).isDirectory()) {
          files.push(...getFiles(res));
        } else if (res.endsWith(".ts") || res.endsWith(".tsx")) {
          files.push(res);
        }
      }
      return files;
    }

    const allSrcFiles = getFiles(srcDir);
    expect(allSrcFiles.length).toBeGreaterThan(5);

    for (const file of allSrcFiles) {
      if (file.includes(".test.")) continue;
      const content = fs.readFileSync(file, "utf-8");
      expect(content).not.toContain(["Plant", "Interface"].join(""));
      expect(content).not.toContain(["plant.", "send"].join(""));
      expect(content).not.toContain(["/comm", "and"].join(""));
    }
  });
});
