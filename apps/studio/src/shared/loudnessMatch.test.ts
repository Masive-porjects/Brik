import { describe, it, expect } from "vitest";
import { matchedGains } from "./loudnessMatch";

describe("matchedGains (loudness-matched A/B)", () => {
  it("turns a louder master down by the LUFS gap and keeps the original at full volume", () => {
    const gains = matchedGains(-16, -10);
    expect(gains).not.toBeNull();
    expect(gains!.original).toBe(1);
    expect(gains!.offsetDb).toBe(6);
    // −6 dB ≈ half the amplitude.
    expect(gains!.mastered).toBeCloseTo(0.5012, 4);
  });

  it("turns a louder original down when the master is quieter", () => {
    const gains = matchedGains(-8, -14);
    expect(gains!.mastered).toBe(1);
    expect(gains!.original).toBeCloseTo(0.5012, 4);
    expect(gains!.offsetDb).toBe(-6);
  });

  it("plays both at full volume when they already match", () => {
    expect(matchedGains(-14, -14)).toEqual({ original: 1, mastered: 1, offsetDb: 0 });
  });

  it("never boosts either side", () => {
    for (const [a, b] of [[-30, -6], [-6, -30], [-14, -13.5]]) {
      const gains = matchedGains(a, b)!;
      expect(gains.original).toBeLessThanOrEqual(1);
      expect(gains.mastered).toBeLessThanOrEqual(1);
    }
  });

  it.each([
    [null, -12],
    [-14, undefined],
    [Number.NaN, -12],
    [-70, -10],
  ])("gives up on a missing or implausible measurement (%s, %s)", (a, b) => {
    expect(matchedGains(a as number | null, b as number | undefined)).toBeNull();
  });
});
