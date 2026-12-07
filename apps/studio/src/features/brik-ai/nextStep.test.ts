/** Bloque 5C C4: when the plan finished, ONE suggested next step, then stop. */
import { describe, expect, it } from "vitest";
import { nextStep } from "./nextStep";
import { brikRecommendation, MIX_ROUTE } from "./testFixtures";

const result = (over: Partial<{ source: "original" | "mix"; integrated_lufs: number | null }> = {}) => ({
  preset_id: "cinematico" as const,
  source: "original" as const,
  integrated_lufs: -12.1,
  true_peak_db: -1.1,
  completed_at: "2026-12-06T12:00:00Z",
  ...over,
});

describe("nextStep", () => {
  it("after Masterizar igual, it suggests trying the plan with the mix", () => {
    expect(nextStep(brikRecommendation(MIX_ROUTE), result({ source: "original" }))).toEqual({ key: "mixFirst" });
  });

  it("when the master landed well under its target, it suggests comparing before deciding", () => {
    expect(nextStep(brikRecommendation(), result({ integrated_lufs: -14.6 }))).toEqual({
      key: "compare",
      params: { gap: 2.6 },
    });
  });

  it("otherwise, it suggests downloading the master", () => {
    expect(nextStep(brikRecommendation(), result())).toEqual({ key: "download" });
    expect(nextStep(brikRecommendation(MIX_ROUTE), result({ source: "mix" }))).toEqual({ key: "download" });
  });

  it("an unmeasured master still gets one suggestion", () => {
    expect(nextStep(brikRecommendation(), result({ integrated_lufs: null }))).toEqual({ key: "download" });
  });
});
