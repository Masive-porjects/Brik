import { describe, expect, it } from "vitest";

import type { SessionData } from "@/lib/api";
import { matchedPresetGains, orderByFavorites, presetPreviewStatus } from "./presetPreview";

type Masters = NonNullable<SessionData["preset_masters"]>;

const masters: Masters = {
  fuego: { preset_id: "fuego", status: "completed", progress: 1 },
  cinta: { preset_id: "cinta", status: "processing", progress: 0.4 },
  natural: { preset_id: "natural", status: "error", progress: 0 },
};

describe("presetPreviewStatus", () => {
  it("reads ready, processing and error from the session entries", () => {
    expect(presetPreviewStatus(masters, "fuego", new Set())).toBe("ready");
    expect(presetPreviewStatus(masters, "cinta", new Set(["cinta"]))).toBe("processing");
    expect(presetPreviewStatus(masters, "natural", new Set())).toBe("error");
  });

  it("calls a requested preset with no entry yet queued, and an unrequested one idle", () => {
    expect(presetPreviewStatus(masters, "empuje", new Set(["empuje"]))).toBe("queued");
    expect(presetPreviewStatus(masters, "empuje", new Set())).toBe("idle");
    expect(presetPreviewStatus(undefined, "empuje", new Set())).toBe("idle");
  });
});

describe("orderByFavorites", () => {
  it("puts favorites first and keeps the original order inside each group", () => {
    const ids = ["universal", "fuego", "claridad", "cinta"];

    expect(orderByFavorites(ids, ["cinta", "fuego"])).toEqual([
      "fuego",
      "cinta",
      "universal",
      "claridad",
    ]);
  });
});

describe("matchedPresetGains", () => {
  it("turns every preset down to the quietest one and never up", () => {
    const gains = matchedPresetGains({ fuego: -10, natural: -14, cinta: -12 });

    expect(gains.natural).toBe(1);
    expect(gains.fuego).toBeCloseTo(10 ** (-4 / 20), 6);
    expect(gains.cinta).toBeCloseTo(10 ** (-2 / 20), 6);
  });

  it("plays a preset without a usable measurement at full volume", () => {
    const gains = matchedPresetGains({ fuego: -10, natural: null, cinta: Number.NaN });

    expect(gains).toEqual({ fuego: 1, natural: 1, cinta: 1 });
  });
});
