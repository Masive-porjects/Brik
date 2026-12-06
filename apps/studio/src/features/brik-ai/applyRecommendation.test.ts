import { describe, it, expect } from "vitest";
import { brikMasterParams, brikMixOptions } from "./applyRecommendation";
import { brikRecommendation, MIX_ROUTE } from "./testFixtures";

describe("brikMasterParams", () => {
  it("starts from the preset, keeps its target and applies the proposed delta", () => {
    const params = brikMasterParams(brikRecommendation());

    // Épico (cinematico): brightness 2.5 + 1.5, the rest untouched.
    expect(params.clarity_brightness_db).toBe(4);
    expect(params.compression_ratio).toBe(2.5);
    expect(params.transient_boost_db).toBe(2.5);
    expect(params.stereo_width).toBe(1.6);
    expect(params.target_lufs_db).toBe(-12);
  });

  it("clamps a delta to the knob range", () => {
    const rec = brikRecommendation();
    rec.master.adjustments = [
      { param: "clarity_brightness_db", delta: 9, explanation: "x" },
      { param: "compression_ratio", delta: -5, explanation: "x" },
    ];

    const params = brikMasterParams(rec);

    expect(params.clarity_brightness_db).toBe(6);
    expect(params.compression_ratio).toBe(1);
  });

  it("refuses an unknown preset instead of mastering with defaults", () => {
    const rec = brikRecommendation();
    rec.master.preset_id = "nope" as never;
    expect(() => brikMasterParams(rec)).toThrow(/Unknown preset/);
  });
});

describe("brikMixOptions", () => {
  it("is null when the proposal does not mix first", () => {
    expect(brikMixOptions(brikRecommendation())).toBeNull();
  });

  it("sends auto balance and only the non-zero trims, keyed like the faders", () => {
    expect(brikMixOptions(brikRecommendation(MIX_ROUTE))).toEqual({
      dimensionEnabled: false,
      autoBalance: true,
      stemTrims: { bass_db: 1.5 },
    });
  });
});
