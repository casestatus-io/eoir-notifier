import { describe, expect, it } from "vitest";
import {
  formatCount,
  formatDuration,
  formatDurationPrecise,
  formatLeft,
  formatPercent,
  formatUpcoming,
  usageTone,
} from "./format";

describe("formatDuration", () => {
  it.each([
    [45, "45s"],
    [2460, "41m"],
    [8460, "2h 21m"],
    [7500, "2h 05m"],
  ])("formats %d seconds as %s", (seconds, expected) => {
    expect(formatDuration(seconds)).toBe(expected);
  });

  it("shows a dash for an unknown duration", () => {
    expect(formatDuration(null)).toBe("—");
  });
});

describe("formatDurationPrecise", () => {
  it.each([
    [3, "3s"],
    [426, "7m 06s"],
    [3720, "1h 02m"],
  ])("formats %d seconds as %s", (seconds, expected) => {
    expect(formatDurationPrecise(seconds)).toBe(expected);
  });
});

describe("formatLeft", () => {
  it.each([
    [7200, "~2h left"],
    [5400, "~1h 30m left"],
    [7260, "~2h left"],
    [240, "~4m left"],
    [20, "<1m left"],
  ])("formats %d seconds as %s", (seconds, expected) => {
    expect(formatLeft(seconds)).toBe(expected);
  });

  it("shows nothing without an estimate", () => {
    expect(formatLeft(null)).toBeNull();
  });
});

describe("usageTone", () => {
  it.each([
    [79, 100, "normal"],
    [80, 100, "warn"],
    [100, 100, "over"],
  ] as const)("%d of %d is %s", (used, limit, tone) => {
    expect(usageTone(used, limit)).toBe(tone);
  });

  it("is normal without a limit", () => {
    expect(usageTone(5000, null)).toBe("normal");
  });
});

it("rounds a percent down", () => {
  expect(formatPercent(5.9)).toBe("5%");
  expect(formatPercent(99.9)).toBe("99%");
  expect(formatPercent(100)).toBe("100%");
});

it("formats counts with separators and a dash for unknown", () => {
  expect(formatCount(2807)).toBe("2,807");
  expect(formatCount(undefined)).toBe("—");
});

it("says today for a time later today", () => {
  const now = new Date(2026, 11, 5, 9, 0);
  expect(formatUpcoming(new Date(2026, 11, 5, 15, 0), now)).toBe("today, 3:00 PM");
  expect(formatUpcoming(new Date(2026, 11, 6, 5, 8), now)).toBe("Sun Dec 6, 5:08 AM");
});
