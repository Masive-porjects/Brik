/**
 * Brik IA flags (Bloque 5 follow-up): a failed read is retried and never
 * hides Brik IA until a reload; after the retries it reports `failed` so the
 * studio can stay in manual mode with a notice, and keeps trying quietly.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, renderHook } from "@testing-library/react";

const api = vi.hoisted(() => ({ fetchBrikFeatures: vi.fn() }));
vi.mock("./api", () => api);

import { useBrikFeatures, resetBrikFeaturesCache, FEATURE_RETRY_MS, FEATURE_BACKGROUND_RETRY_MS } from "./useBrikFeatures";

const ON = { brik_ai_recommend: true, brik_ai_llm: false };

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe("useBrikFeatures", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    resetBrikFeaturesCache();
  });
  afterEach(() => vi.useRealTimers());

  it("reads the flags once and shares them", async () => {
    api.fetchBrikFeatures.mockResolvedValue(ON);
    const a = renderHook(() => useBrikFeatures());
    await advance(0);
    const b = renderHook(() => useBrikFeatures());
    await advance(0);

    expect(a.result.current).toMatchObject({ ...ON, loaded: true, failed: false });
    expect(b.result.current.brik_ai_recommend).toBe(true);
    expect(api.fetchBrikFeatures).toHaveBeenCalledTimes(1);
  });

  it("retries a failed read before giving up", async () => {
    api.fetchBrikFeatures.mockRejectedValueOnce(new Error("offline")).mockResolvedValue(ON);
    const { result } = renderHook(() => useBrikFeatures());
    await advance(0);
    expect(result.current.loaded).toBe(false);

    await advance(FEATURE_RETRY_MS[0]);

    expect(result.current).toMatchObject({ brik_ai_recommend: true, loaded: true, failed: false });
    expect(api.fetchBrikFeatures).toHaveBeenCalledTimes(2);
  });

  it("reports failed after the retries, then recovers without a reload", async () => {
    api.fetchBrikFeatures.mockRejectedValue(new Error("offline"));
    const { result } = renderHook(() => useBrikFeatures());
    await advance(0);
    for (const ms of FEATURE_RETRY_MS) await advance(ms);

    expect(result.current).toMatchObject({ brik_ai_recommend: false, loaded: true, failed: true });

    api.fetchBrikFeatures.mockResolvedValue(ON);
    await advance(FEATURE_BACKGROUND_RETRY_MS);

    expect(result.current).toMatchObject({ brik_ai_recommend: true, failed: false });
  });
});
