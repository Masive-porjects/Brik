/**
 * Loudness-matched A/B in the player (Bloque 5, R3): a master that is louder
 * than the original must play turned down to the original's loudness from
 * the moment it is ready — not only after a manual A/B toggle.
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

type Handler = (...args: unknown[]) => void;
interface FakeWs {
  url: string;
  volume: number;
  handlers: Record<string, Handler[]>;
  fire: (event: string) => void;
}
const instances = vi.hoisted(() => [] as FakeWs[]);

vi.mock("wavesurfer.js", () => {
  const create = (opts: { container: unknown }) => {
    const ws = {
      url: "",
      volume: 1,
      handlers: {} as Record<string, Handler[]>,
      container: opts.container,
      on(event: string, cb: Handler) {
        (ws.handlers[event] ??= []).push(cb);
        return () => {};
      },
      un() {},
      fire(event: string) {
        for (const cb of ws.handlers[event] ?? []) cb();
      },
      load(url: string) {
        ws.url = url;
        return Promise.resolve();
      },
      setVolume(v: number) {
        ws.volume = v;
      },
      getVolume: () => ws.volume,
      getDuration: () => 30,
      getCurrentTime: () => 0,
      isPlaying: () => false,
      play: () => Promise.resolve(),
      pause() {},
      playPause() {},
      seekTo() {},
      setTime() {},
      setOptions() {},
      destroy() {},
      unAll() {},
      getMediaElement: () => null,
    };
    instances.push(ws as unknown as FakeWs);
    return ws;
  };
  return { default: { create } };
});
vi.mock("gsap", () => {
  const tween = { kill: () => {} };
  return { default: { to: () => tween, fromTo: () => tween, set: () => tween, killTweensOf: () => {} } };
});
// Like the real hook, a source resolves (blob or signed URL) after a while:
// the player is built only once it has.
vi.mock("@/adapters/api/useMediaSrc", async () => {
  const { useEffect, useState } = await import("react");
  return {
    useMediaSrc: (locator: string | null) => {
      const [src, setSrc] = useState<string | null>(null);
      useEffect(() => {
        const t = setTimeout(() => setSrc(locator), 5);
        return () => clearTimeout(t);
      }, [locator]);
      return { src: locator ? src : null, onError: () => {}, audioRef: () => {} };
    },
  };
});
vi.mock("@/presentation/components/AudioSpectrum", () => ({ default: () => null }));
vi.mock("@/features/audio/store/playbackSourceStore", () => ({ usePublishPlaybackSource: () => {} }));
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string) => key }),
}));

import Player from "./Player";

Object.defineProperty(window, "matchMedia", {
  configurable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
  }),
});

const byUrl = (url: string): FakeWs => {
  const ws = [...instances].reverse().find((i) => i.url === url);
  if (!ws) throw new Error(`no instance for ${url}`);
  return ws;
};

/** Let the 10 ms A/B crossfade finish. */
const settle = () => act(() => new Promise<void>((r) => setTimeout(r, 60)));

async function renderPlayer(extra: Record<string, unknown> = {}) {
  const props = {
    originalUrl: "orig.wav",
    masteredUrl: "mast.wav",
    originalLufs: -20,
    masteredLufs: -14,
    ...extra,
  };
  const view = render(<Player {...props} />);
  await settle();
  act(() => {
    byUrl("orig.wav").fire("ready");
    byUrl("mast.wav").fire("ready");
  });
  await settle();
  return { view, props };
}

describe("Player loudness-matched A/B", () => {
  afterEach(() => {
    cleanup();
    instances.length = 0;
  });

  it("plays a fresh master turned down to the original's loudness", async () => {
    await renderPlayer();

    // 6 dB louder master → about half the amplitude; the original is silent.
    expect(byUrl("mast.wav").volume).toBeCloseTo(0.501, 3);
    expect(byUrl("orig.wav").volume).toBe(0);
  });

  it("keeps the match after Comparar, and the toggle plays the real levels", async () => {
    const { view, props } = await renderPlayer();

    view.rerender(<Player {...props} compareSignal={1} />);
    expect(byUrl("mast.wav").volume).toBeCloseTo(0.501, 3);

    fireEvent.click(screen.getByTestId("player-match-loudness"));
    expect(byUrl("mast.wav").volume).toBe(1);
  });

  it("plays at full volume when a loudness is unknown", async () => {
    await renderPlayer({ masteredLufs: null });

    expect(byUrl("mast.wav").volume).toBe(1);
    expect(screen.queryByTestId("player-match-loudness")).toBeNull();
  });
});
