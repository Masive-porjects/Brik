import { describe, it, expect, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import { useCrossfade } from "./useCrossfade";

function fakeWs(volume = 1) {
  let v = volume;
  return {
    isPlaying: () => false,
    getCurrentTime: () => 3,
    setTime: vi.fn(),
    play: vi.fn(),
    getVolume: () => v,
    setVolume: vi.fn((next: number) => {
      v = next;
    }),
  };
}

describe("useCrossfade", () => {
  it("lands the new source on the loudness-matched volume", () => {
    vi.useFakeTimers();
    const { result } = renderHook(() => useCrossfade());
    const from = fakeWs();
    const to = fakeWs();

    result.current.crossfade(from as never, to as never, 0.5);
    vi.runAllTimers();

    expect(from.getVolume()).toBe(0);
    expect(to.getVolume()).toBe(0.5);
    expect(Math.max(...to.setVolume.mock.calls.map((c) => c[0]))).toBeLessThanOrEqual(0.5);
    expect(to.setTime).toHaveBeenCalledWith(3);
    vi.useRealTimers();
  });

  it("keeps full volume by default", () => {
    vi.useFakeTimers();
    const { result } = renderHook(() => useCrossfade());
    const to = fakeWs();

    result.current.crossfade(fakeWs() as never, to as never);
    vi.runAllTimers();

    expect(to.getVolume()).toBe(1);
    vi.useRealTimers();
  });
});
