import { describe, expect, it, vi } from "vitest";

vi.mock("@/components/DeliveryPanel", () => ({
  PLATFORM_DEFAULTS: { spotify: { lufs: -14, ceiling: -1 } },
}));

import { DEFAULT_PARAMS, type MasteringParameters } from "@/lib/api";
import { mergePresetParams } from "./mergePresetParams";

const preset: MasteringParameters = { ...DEFAULT_PARAMS, compression_ratio: 4, target_lufs_db: -9 };

describe("mergePresetParams", () => {
  it("keeps the preset sound and takes the delivery settings from the current params", () => {
    const current: MasteringParameters = {
      ...DEFAULT_PARAMS,
      processing_mode: "transparent",
      output_sr: "48000",
      strict_mode: true,
    };

    const merged = mergePresetParams(preset, current, false);

    expect(merged.compression_ratio).toBe(4);
    expect(merged.target_lufs_db).toBe(-9);
    expect(merged.processing_mode).toBe("transparent");
    expect(merged.output_sr).toBe("48000");
    expect(merged.strict_mode).toBe(true);
    expect(merged.reference_match_enabled).toBeUndefined();
  });

  it("applies the platform loudness and ceiling when a platform is chosen", () => {
    const current: MasteringParameters = { ...DEFAULT_PARAMS, platform_target: "spotify" };

    const merged = mergePresetParams(preset, current, false);

    expect(merged.platform_target).toBe("spotify");
    expect(merged.target_lufs_db).toBe(-14);
    expect(merged.limiter_ceiling_db).toBe(-1);
  });

  it("keeps the preset loudness for a custom platform", () => {
    const current: MasteringParameters = { ...DEFAULT_PARAMS, platform_target: "custom" };

    const merged = mergePresetParams(preset, current, false);

    expect(merged.platform_target).toBe("custom");
    expect(merged.target_lufs_db).toBe(-9);
  });

  it("turns the reference match on when it is active", () => {
    expect(mergePresetParams(preset, DEFAULT_PARAMS, true).reference_match_enabled).toBe(true);
  });
});
