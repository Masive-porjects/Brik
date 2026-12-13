/**
 * The peak a user reads is the real true peak (`true_peak_dbtp`: oversampled,
 * every channel). `true_peak_db` is the sample peak of the mono sum and reads
 * lower; it stays only as the fallback for analyses stored before the field.
 */
import { describe, expect, it } from "vitest";
import { shownTruePeak } from "./client";

describe("shownTruePeak", () => {
  it("prefers the real true peak", () => {
    expect(shownTruePeak({ true_peak_db: -3, true_peak_dbtp: 0.2 })).toBe(0.2);
  });

  it("falls back to the stored peak for older analyses", () => {
    expect(shownTruePeak({ true_peak_db: -3 })).toBe(-3);
    expect(shownTruePeak({ true_peak_db: -3, true_peak_dbtp: null })).toBe(-3);
  });

  it("has nothing to show without an analysis", () => {
    expect(shownTruePeak(null)).toBeUndefined();
    expect(shownTruePeak(undefined)).toBeUndefined();
  });
});
