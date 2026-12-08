import { describe, expect, it } from "vitest";
import { makeRun } from "../test/fixtures";
import { activeSeconds, runBadge, sheetsSummary } from "./runs";

describe("activeSeconds", () => {
  it("leaves out the wait for a retry", () => {
    const run = makeRun({ started_at: "2026-12-05T10:00:00Z", idle_seconds: 5 * 3600 });
    expect(activeSeconds(run, Date.parse("2026-12-05T15:12:00Z"))).toBe(12 * 60);
  });
});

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
