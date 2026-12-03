/**
 * WaveSurfer cannot send the bearer header, so each side loads only the
 * source resolved by useAuthorizedMediaUrl. While a source resolves (null) no
 * instance may exist, and a URL change must tear the old one down first.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, cleanup } from "@testing-library/react";

const mocks = vi.hoisted(() => {
  const instances: Array<{ load: ReturnType<typeof vi.fn>; destroy: ReturnType<typeof vi.fn> }> = [];
  const create = vi.fn(() => {
    const ws = {
      load: vi.fn(() => Promise.resolve()),
      on: vi.fn(),
      unAll: vi.fn(),
      pause: vi.fn(),
      destroy: vi.fn(),
      getDuration: vi.fn(() => 0),
      playPause: vi.fn(),
      setTime: vi.fn(),
      setOptions: vi.fn(),
    };
    instances.push(ws);
    return ws;
  });
  return { create, instances, resolved: new Map<string, string>() };
});

vi.mock("wavesurfer.js", () => ({ default: { create: mocks.create } }));
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ t: (_k: string, fallback?: string) => fallback ?? _k }),
}));
vi.mock("@/adapters/api/useAuthorizedMediaUrl", () => ({
  useAuthorizedMediaUrl: (url: string | null) => ({
    src: url ? (mocks.resolved.get(url) ?? null) : null,
    loading: false,
    error: null,
  }),
}));

import MixWaveformAB from "./MixWaveformAB";

const ORIG = "http://localhost:8000/api/session/s1/audio/original";
const MIX = "http://localhost:8000/api/session/s1/audio/mix";
const MIX2 = "http://localhost:8000/api/session/s2/audio/mix";

const loadedUrls = () => mocks.instances.map((ws) => ws.load.mock.calls[0]?.[0]);

describe("MixWaveformAB authorized sources", () => {
  beforeEach(() => {
    mocks.create.mockClear();
    mocks.instances.length = 0;
    mocks.resolved.clear();
  });
  afterEach(cleanup);

  it("creates no WaveSurfer while the sources are resolving", () => {
    render(<MixWaveformAB originalUrl={ORIG} mixedUrl={MIX} />);
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it("loads the resolved object URLs, never the bare backend URLs", () => {
    const { rerender } = render(<MixWaveformAB originalUrl={ORIG} mixedUrl={MIX} />);
    mocks.resolved.set(ORIG, "blob:orig");
    mocks.resolved.set(MIX, "blob:mix");
    rerender(<MixWaveformAB originalUrl={ORIG} mixedUrl={MIX} />);
    expect(loadedUrls().sort()).toEqual(["blob:mix", "blob:orig"]);
  });

  it("destroys the old instance on a URL change and waits for the new source", () => {
    mocks.resolved.set(ORIG, "blob:orig");
    mocks.resolved.set(MIX, "blob:mix");
    const { rerender } = render(<MixWaveformAB originalUrl={ORIG} mixedUrl={MIX} />);
    const mixed = mocks.instances.find((ws) => ws.load.mock.calls[0][0] === "blob:mix");
    expect(mixed).toBeDefined();

    rerender(<MixWaveformAB originalUrl={ORIG} mixedUrl={MIX2} />);
    expect(mixed!.destroy).toHaveBeenCalled();
    expect(mocks.create).toHaveBeenCalledTimes(2);

    mocks.resolved.set(MIX2, "blob:mix2");
    rerender(<MixWaveformAB originalUrl={ORIG} mixedUrl={MIX2} />);
    expect(mocks.create).toHaveBeenCalledTimes(3);
    expect(loadedUrls()).toContain("blob:mix2");
  });
});
