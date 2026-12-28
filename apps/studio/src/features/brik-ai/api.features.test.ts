import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/adapters/api/client", () => ({ apiRequest: (...a: unknown[]) => apiRequest(...a) }));
vi.mock("@/adapters/api/config", () => ({ API_BASE: "https://api.test/api" }));

import { fetchBrikFeatures } from "./api";
import { gateBrikFeatures } from "./gateBrikFeatures";

beforeEach(() => {
  apiRequest.mockReset();
});

describe("fetchBrikFeatures: preview_30s", () => {
  it("reports the 30 s preview flag the backend sends", async () => {
    apiRequest.mockResolvedValue(
      new Response(JSON.stringify({ brik_ai_recommend: false, brik_ai_llm: false, preview_30s: true })),
    );

    expect((await fetchBrikFeatures()).preview_30s).toBe(true);
  });

  it("treats a backend without the flag as off", async () => {
    apiRequest.mockResolvedValue(
      new Response(JSON.stringify({ brik_ai_recommend: true, brik_ai_llm: true })),
    );

    expect((await fetchBrikFeatures()).preview_30s).toBe(false);
  });

  it("is not an AI flag: a common user keeps it", () => {
    const gated = gateBrikFeatures(
      { brik_ai_recommend: true, brik_ai_llm: true, preview_30s: true, loaded: true, failed: false },
      false,
      false,
    );

    expect(gated.preview_30s).toBe(true);
    expect(gated.brik_ai_llm).toBe(false);
  });
});
