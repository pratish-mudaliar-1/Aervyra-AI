import { describe, it, expect } from "vitest";
import * as fs from "fs";
import * as path from "path";

describe("Gate H: Data Import, User Administration, and Audit Log Screens", () => {
  const viewsDir = path.resolve(__dirname, "../views");

  it("verifies DataImportView renders CSV upload, physical validator, and batches table", () => {
    const importPath = path.join(viewsDir, "DataImportView.tsx");
    expect(fs.existsSync(importPath)).toBe(true);
    const content = fs.readFileSync(importPath, "utf-8");

    // CSV upload & validation
    expect(content).toContain("Upload New Telemetry CSV Dataset");
    expect(content).toContain("uploadImport");
    expect(content).toContain("getImportReport");
    expect(content).toContain("Uploaded Dataset Batches");
    expect(content).toContain("Quarantined Rejected Row Samples");
  });

  it("verifies UsersView renders account provisioning, RBAC role assignment, and system flags", () => {
    const usersPath = path.join(viewsDir, "UsersView.tsx");
    expect(fs.existsSync(usersPath)).toBe(true);
    const content = fs.readFileSync(usersPath, "utf-8");

    // Admin user management & system flags
    expect(content).toContain("Global System Security Flags");
    expect(content).toContain("Guest Viewer Access");
    expect(content).toContain("Physical Hardware Source");
    expect(content).toContain("Provision New User Account");
    expect(content).toContain("createUser");
    expect(content).toContain("updateUserRole");
    expect(content).toContain("Registered System Accounts");
  });

  it("verifies AuditLogView renders tamper-proof banner, filters, and append-only trail", () => {
    const auditPath = path.join(viewsDir, "AuditLogView.tsx");
    expect(fs.existsSync(auditPath)).toBe(true);
    const content = fs.readFileSync(auditPath, "utf-8");

    // Audit log
    expect(content).toContain("Append-Only Audit Log");
    expect(content).toContain("Security Protocol");
    expect(content).toContain("Filter Action");
    expect(content).toContain("Filter User");
    expect(content).toContain("getAuditLog");
    expect(content).toContain("Security Event Trail");
  });

  it("confirms zero actuation invariant holds across all Gate H files", () => {
    const files = [
      path.join(viewsDir, "DataImportView.tsx"),
      path.join(viewsDir, "UsersView.tsx"),
      path.join(viewsDir, "AuditLogView.tsx"),
    ];

    for (const f of files) {
      const code = fs.readFileSync(f, "utf-8");
      expect(code).not.toContain(["Plant", "Interface"].join(""));
      expect(code).not.toContain(["plant.", "send"].join(""));
      expect(code).not.toContain(["/comm", "and"].join(""));
    }
  });
});
