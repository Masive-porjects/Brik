import { describe, expect, it } from "vitest";

import { gateBrikFeatures } from "./gateBrikFeatures";
import type { BrikFeatureState } from "./useBrikFeatures";

const on: BrikFeatureState = {
  brik_ai_recommend: true,
  brik_ai_llm: true,
  master_genre_targets: true,
  loaded: true,
  failed: false,
};

describe("gateBrikFeatures (role gating S2)", () => {
  it("an admin gets the backend flags unchanged", () => {
    expect(gateBrikFeatures(on, true, false)).toBe(on);
  });

  it("a common user keeps the recommendation; the LLM chat and target options stay off", () => {
    expect(gateBrikFeatures(on, false, false)).toEqual({
      brik_ai_recommend: true,
      brik_ai_llm: false,
      master_genre_targets: false,
      loaded: true,
      failed: false,
    });
  });

  it("a common user follows the backend recommendation flag", () => {
    expect(gateBrikFeatures({ ...on, brik_ai_recommend: false }, false, false).brik_ai_recommend).toBe(false);
  });

  it("while the role loads nothing is offered and nothing is settled", () => {
    const gated = gateBrikFeatures(on, false, true);
    expect(gated.brik_ai_recommend).toBe(false);
    expect(gated.brik_ai_llm).toBe(false);
    expect(gated.loaded).toBe(false);
  });
});
