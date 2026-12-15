import { describe, expect, it } from "vitest";

import { ORIGINAL_KEY, previewGains } from "./previewGains";

const db = (gain: number) => 20 * Math.log10(gain);

describe("previewGains (S3 loudness-matched A/B)", () => {
  it("plays every source at the quietest one when matching is on", () => {
    const gains = previewGains({
      matching: true,
      keys: [ORIGINAL_KEY, "fuego", "natural"],
      originalLufs: -18,
      presetLufs: { fuego: -9, natural: -14 },
    });
    // Preset vs preset: the louder preset is turned down to the quieter one.
    expect(db(gains.fuego) - db(gains.natural)).toBeCloseTo(-5, 6);
    // Original vs preset: the quietest preset meets the original's loudness.
    expect(db(gains.natural)).toBeCloseTo(-4, 6);
    expect(gains[ORIGINAL_KEY]).toBe(1);
  });

  it("turns the original down when it is louder than every preset", () => {
    const gains = previewGains({
      matching: true,
      keys: [ORIGINAL_KEY, "natural"],
      originalLufs: -10,
      presetLufs: { natural: -13 },
    });
    expect(db(gains[ORIGINAL_KEY])).toBeCloseTo(-3, 6);
    expect(gains.natural).toBe(1);
  });

  it("plays every source at full volume when matching is off", () => {
    const gains = previewGains({
      matching: false,
      keys: [ORIGINAL_KEY, "fuego"],
      originalLufs: -18,
      presetLufs: { fuego: -9 },
    });
    expect(gains).toEqual({ [ORIGINAL_KEY]: 1, fuego: 1 });
  });
});
