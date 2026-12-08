/** Bloque 5C C3: the concrete changes, per track and on the master (dB, Hz). */
import { describe, expect, it } from "vitest";
import { buildChangeList } from "./changeList";
import { brikRecommendation, MIX_ROUTE } from "./testFixtures";

const RESULT = {
  preset_id: "cinematico" as const,
  source: "mix" as const,
  integrated_lufs: -12.1,
  true_peak_db: -1.2,
  completed_at: "2026-12-06T12:00:00Z",
};

const MIX = {
  balance_report: { gains: { vocals_db: 2.0, drums_db: 0, bass_db: -1.5 } },
  trim_report: { gains: { bass_db: 1.5 }, applied: true },
  eq_profiles_applied: {
    vocals: [
      { freq_hz: 3000, gain_db: 1.5, q: 1 },
      { freq_hz: 250, gain_db: 0, q: 1 },
    ],
    drums: [{ freq_hz: 60, gain_db: -2, q: 0.7 }],
  },
};

describe("buildChangeList", () => {
  it("lists each track's level and EQ moves with dB and Hz", () => {
    const items = buildChangeList(brikRecommendation(MIX_ROUTE), RESULT, MIX);
    const tracks = items.filter((i) => i.scope === "track");

    expect(tracks).toContainEqual({ scope: "track", stem: "vocals", key: "level", params: { db: 2 } });
    // Balance and trim cancel out on the bass: no net move, nothing listed.
    expect(tracks.some((t) => t.stem === "bass" && t.key === "level")).toBe(false);
    expect(tracks).toContainEqual({ scope: "track", stem: "vocals", key: "eq", params: { db: 1.5, hz: 3000 } });
    expect(tracks).toContainEqual({ scope: "track", stem: "drums", key: "eq", params: { db: -2, hz: 60 } });
    // A band that did not move is not a change.
    expect(tracks.some((t) => t.key === "eq" && t.params.hz === 250)).toBe(false);
    // Balance and trim add up per stem; a stem with nothing moved is left out.
    expect(tracks.some((t) => t.stem === "drums" && t.key === "level")).toBe(false);
  });

  it("lists the master's moves with their values", () => {
    const items = buildChangeList(brikRecommendation(), { ...RESULT, source: "original" }, null);
    const master = items.filter((i) => i.scope === "master");

    expect(master[0]).toEqual({
      scope: "master",
      key: "loudness",
      params: { target: -12, reached: -12.1, peak: -1.2 },
    });
    expect(master).toContainEqual({ scope: "master", key: "brightness", params: { db: expect.any(Number), hz: 8000 } });
    expect(master).toContainEqual({ scope: "master", key: "compression", params: { ratio: expect.any(Number) } });
    expect(master).toContainEqual({ scope: "master", key: "ceiling", params: { db: -1 } });
  });

  it("shows the ceiling the engine applied, not the proposed one", () => {
    const items = buildChangeList(brikRecommendation(), { ...RESULT, source: "original", limiter_ceiling_db: -1.6 }, null);

    expect(items).toContainEqual({ scope: "master", key: "ceiling", params: { db: -1.6 } });
  });

  it("a master from the original lists no track changes", () => {
    const items = buildChangeList(brikRecommendation(MIX_ROUTE), { ...RESULT, source: "original" }, MIX);

    expect(items.every((i) => i.scope === "master")).toBe(true);
  });

  it("lists the engineer's decisions (Bloque 6 Q2) with their reason, in order", () => {
    const mix = {
      engineer_decisions: [
        { stem: "vocals", action: "eq_cut", amount_db: -2.54, freq_hz: 310, reason: "Bajé 2,5 dB en 310 Hz: la voz tenía barro." },
        { stem: "mix", action: "parallel_blend", value: 0.35, reason: "La separación dejó sangrado en la batería." },
      ],
    };

    const tracks = buildChangeList(brikRecommendation(MIX_ROUTE), RESULT, mix).filter((i) => i.scope === "track");

    expect(tracks).toEqual([
      {
        scope: "track",
        stem: "vocals",
        key: "engineer",
        params: { action: "eq_cut", db: -2.5, reason: "Bajé 2,5 dB en 310 Hz: la voz tenía barro." },
      },
      {
        scope: "track",
        stem: "mix",
        key: "engineer",
        params: { action: "parallel_blend", db: null, reason: "La separación dejó sangrado en la batería." },
      },
    ]);
  });

  it("skips engineer decisions without a known stem or a reason", () => {
    const mix = {
      engineer_decisions: [
        { stem: "piano", action: "gain", amount_db: 1, reason: "x" },
        { stem: "bass", action: "gain", amount_db: 1 },
        { stem: "bass", action: "gain", amount_db: 1, reason: "" },
        "nope",
      ],
    };

    const items = buildChangeList(brikRecommendation(MIX_ROUTE), RESULT, mix);

    expect(items.filter((i) => i.scope === "track")).toEqual([]);
  });

  it("survives a mix report without the optional sections", () => {
    const items = buildChangeList(brikRecommendation(MIX_ROUTE), RESULT, {});

    expect(items.filter((i) => i.scope === "track")).toEqual([]);
  });
});
