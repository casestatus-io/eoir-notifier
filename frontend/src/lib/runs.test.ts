import { describe, expect, it } from "vitest";
import { makeRun } from "../test/fixtures";
import { runBadge, sheetsSummary } from "./runs";

describe("runBadge", () => {
  it("shows none on a daily run", () => {
    expect(runBadge(makeRun())).toBeNull();
  });

  it("marks manual, dry and silent runs", () => {
    expect(runBadge(makeRun({ trigger: "manual" }))).toBe("Manual");
    expect(runBadge(makeRun({ mode: "dry_run" }))).toBe("Dry run");
    expect(runBadge(makeRun({ trigger: "manual", mode: "silent" }))).toBe("Silent");
  });
});

describe("sheetsSummary", () => {
  it("counts finished sheets of a running run", () => {
    expect(sheetsSummary(makeRun({ status: "running", n_sheets: 6, n_done: 4 }))).toEqual({
      text: "4 of 6",
      failed: false,
    });
  });

  it("flags failures", () => {
    expect(sheetsSummary(makeRun({ status: "failed", n_sheets: 6, n_done: 4, n_failed: 2 }))).toEqual({
      text: "2 of 6 failed",
      failed: true,
    });
  });

  it("shows the total when every sheet is done", () => {
    expect(sheetsSummary(makeRun({ n_sheets: 6, n_done: 6 })).text).toBe("6");
  });
});
