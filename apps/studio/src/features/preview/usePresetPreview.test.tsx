import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const warmPreviews = vi.fn();
vi.mock("./previewApi", () => ({ warmPreviews: (...a: unknown[]) => warmPreviews(...a) }));

import { DEFAULT_PARAMS, type SessionData } from "@/lib/api";
import { FAVORITES_KEY, usePresetPreview } from "./usePresetPreview";

const IDS = ["universal", "fuego", "cinta"];

function session(masters: SessionData["preset_masters"]): SessionData {
  return { session_id: "sid", preset_masters: masters } as SessionData;
}

function setup(readSession: () => Promise<SessionData>, enabled = true) {
  const buildParams = vi.fn((id: string) => ({ ...DEFAULT_PARAMS, compression_ratio: id.length }));
  const hook = renderHook(() =>
    usePresetPreview({
      sessionId: "sid",
      enabled,
      presetIds: IDS,
      buildParams,
      readSession,
      pollMs: 1000,
    }),
  );
  return { ...hook, buildParams };
}

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  warmPreviews.mockReset();
});

afterEach(() => vi.useRealTimers());

describe("usePresetPreview", () => {
  it("warms favorites first, each with the params /process would get", async () => {
    localStorage.setItem(FAVORITES_KEY, JSON.stringify(["cinta"]));
    warmPreviews.mockResolvedValue({ queued: ["cinta", "universal", "fuego"], ready: [] });
    const { result } = setup(async () => session({}));

    await act(() => result.current.warm());

    const [sid, items] = warmPreviews.mock.calls[0];
    expect(sid).toBe("sid");
    expect(items.map((i: { preset_id: string }) => i.preset_id)).toEqual([
      "cinta",
      "universal",
      "fuego",
    ]);
    expect(items[0].params.compression_ratio).toBe("cinta".length);
    expect(result.current.statuses).toEqual({
      universal: "queued",
      fuego: "queued",
      cinta: "queued",
    });
  });

  it("follows the renders and stops polling once nothing is pending", async () => {
    warmPreviews.mockResolvedValue({ queued: ["fuego"], ready: [] });
    const readSession = vi
      .fn()
      .mockResolvedValueOnce(session({ fuego: { preset_id: "fuego", status: "processing", progress: 0.5 } }))
      .mockResolvedValue(session({ fuego: { preset_id: "fuego", status: "completed", progress: 1 } }));
    const { result } = setup(readSession);

    await act(() => result.current.warm());
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(result.current.statuses.fuego).toBe("processing");
    expect(result.current.presetMasters.fuego?.progress).toBe(0.5);

    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(result.current.statuses.fuego).toBe("ready");

    const calls = readSession.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(readSession.mock.calls.length).toBe(calls);
  });

  it("keeps favorites between visits", () => {
    const first = setup(async () => session({}));
    act(() => first.result.current.toggleFavorite("fuego"));
    expect(first.result.current.favorites).toEqual(["fuego"]);
    first.unmount();

    const second = setup(async () => session({}));
    expect(second.result.current.favorites).toEqual(["fuego"]);
    act(() => second.result.current.toggleFavorite("fuego"));
    expect(second.result.current.favorites).toEqual([]);
  });

  it("goes back to the previous trial in one step", () => {
    const { result } = setup(async () => session({}));

    act(() => result.current.select("fuego"));
    act(() => result.current.select("cinta"));
    expect(result.current.activeId).toBe("cinta");
    expect(result.current.previousId).toBe("fuego");

    act(() => result.current.restorePrevious());
    expect(result.current.activeId).toBe("fuego");
    expect(result.current.previousId).toBe("cinta");
  });

  it("keeps the window inside the track", () => {
    const { result } = setup(async () => session({}));

    act(() => result.current.setWindowStart(-5));
    expect(result.current.windowStart).toBe(0);
    act(() => result.current.setWindowStart(12.34));
    expect(result.current.windowStart).toBe(12.34);
  });

  it("does nothing while disabled", async () => {
    const { result } = setup(async () => session({}), false);

    await act(() => result.current.warm());

    expect(warmPreviews).not.toHaveBeenCalled();
  });

  it("reports a refused warm-up and lets the user retry", async () => {
    warmPreviews.mockRejectedValueOnce(new Error("The track is still being analyzed."));
    const { result } = setup(async () => session({}));

    await act(() => result.current.warm());
    expect(result.current.error).toBe("The track is still being analyzed.");
    expect(result.current.statuses.fuego).toBe("idle");

    warmPreviews.mockResolvedValueOnce({ queued: ["fuego"], ready: [] });
    await act(() => result.current.warm());
    expect(result.current.error).toBeNull();
  });
});
