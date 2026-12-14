/**
 * Mobile shell S4 ("reproductor plegable"): on phones the A/B player folds into
 * a ~64px strip with play/pause, the Original/Master toggle and the time. The
 * strip drives the very same WaveSurfer instances (no second audio path) and
 * the folded state lasts for the browser session. Shell off: unchanged.
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";

type Handler = (...args: unknown[]) => void;
interface FakeWs {
  url: string;
  handlers: Record<string, Handler[]>;
  playPause: ReturnType<typeof vi.fn>;
  fire: (event: string, ...args: unknown[]) => void;
}
const instances = vi.hoisted(() => [] as FakeWs[]);
const shell = vi.hoisted(() => ({ on: false }));

vi.mock("wavesurfer.js", () => {
  const create = () => {
    const ws = {
      url: "",
      handlers: {} as Record<string, Handler[]>,
      on(event: string, cb: Handler) {
        (ws.handlers[event] ??= []).push(cb);
        return () => {};
      },
      fire(event: string, ...args: unknown[]) {
        for (const cb of ws.handlers[event] ?? []) cb(...args);
      },
      load(url: string) {
        ws.url = url;
        return Promise.resolve();
      },
      setVolume() {},
      getVolume: () => 1,
      getCurrentTime: () => 0,
      isPlaying: () => false,
      getDuration: () => 90,
      play: () => Promise.resolve(),
      pause() {},
      playPause: vi.fn(),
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
vi.mock("@/adapters/api/useMediaSrc", () => ({
  useMediaSrc: (locator: string | null) => ({ src: locator, onError: () => {}, audioRef: () => {} }),
}));
vi.mock("@/presentation/components/AudioSpectrum", () => ({ default: () => null }));
vi.mock("@/features/audio/store/playbackSourceStore", () => ({ usePublishPlaybackSource: () => {} }));
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string) => key }),
}));
vi.mock("@/shared/hooks/useMobileShell", () => ({ useMobileShell: () => shell.on }));

import Player from "./Player";

Object.defineProperty(window, "matchMedia", {
  configurable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }),
});

const byUrl = (url: string): FakeWs => {
  const ws = [...instances].reverse().find((i) => i.url === url);
  if (!ws) throw new Error(`no instance for ${url}`);
  return ws;
};

async function renderPlayer() {
  const view = render(<Player originalUrl="orig.wav" masteredUrl="mast.wav" />);
  await act(() => new Promise<void>((r) => setTimeout(r, 20)));
  act(() => {
    byUrl("orig.wav").fire("ready");
    byUrl("mast.wav").fire("ready");
  });
  return view;
}

const strip = () => screen.getByTestId("player-strip");

afterEach(() => {
  cleanup();
  instances.length = 0;
  shell.on = false;
  window.sessionStorage.clear();
});

describe("Player with the mobile shell off", () => {
  it("renders the full player with no fold control", async () => {
    await renderPlayer();

    expect(screen.queryByTestId("player-collapse")).toBeNull();
    expect(screen.queryByTestId("player-strip")).toBeNull();
    expect(screen.getByRole("button", { name: "player.restart" })).toBeTruthy();
    // The desktop minimize button keeps its label.
    expect(screen.getByRole("button", { name: "player.collapse" })).toBeTruthy();
  });
});

describe("Player with the mobile shell on", () => {
  it("folds into a strip with play/pause, the A/B toggle and the time", async () => {
    shell.on = true;
    await renderPlayer();
    const created = instances.length;

    fireEvent.click(screen.getByTestId("player-collapse"));

    const s = strip();
    expect(screen.queryByRole("button", { name: "player.restart" })).toBeNull();
    expect(within(s).getByRole("button", { name: "player.play" })).toBeTruthy();
    expect(within(s).getByRole("button", { name: "player.original" })).toBeTruthy();
    expect(within(s).getByRole("button", { name: "player.master" })).toBeTruthy();
    expect(within(s).getByText("0:00")).toBeTruthy();
    // The waveforms stay mounted: folding never rebuilds the audio.
    expect(instances.length).toBe(created);
    // Every strip control is a 44px touch target.
    for (const button of within(s).getAllByRole("button")) {
      expect(button.className).toMatch(/\bmin-h-11\b/);
    }
  });

  it("drives the same player state and instances", async () => {
    shell.on = true;
    await renderPlayer();
    fireEvent.click(screen.getByTestId("player-collapse"));
    const s = strip();

    // A fresh master is the active source: play/pause goes to its instance.
    expect(within(s).getByRole("button", { name: "player.master" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(within(s).getByRole("button", { name: "player.play" }));
    expect(byUrl("mast.wav").playPause).toHaveBeenCalledTimes(1);

    act(() => {
      byUrl("mast.wav").fire("play");
      byUrl("mast.wav").fire("timeupdate", 72);
    });
    expect(within(s).getByText("1:12")).toBeTruthy();
    expect(within(s).getByRole("button", { name: "player.pause" })).toBeTruthy();

    fireEvent.click(within(s).getByRole("button", { name: "player.original" }));
    expect(within(s).getByRole("button", { name: "player.original" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(within(s).getByRole("button", { name: "player.pause" }));
    expect(byUrl("orig.wav").playPause).toHaveBeenCalledTimes(1);
  });

  it("keeps the folded state for the session and expands back to the full player", async () => {
    shell.on = true;
    const first = await renderPlayer();
    fireEvent.click(screen.getByTestId("player-collapse"));
    expect(window.sessionStorage.getItem("brik.player.collapsed")).toBe("1");
    first.unmount();

    await renderPlayer();
    expect(strip()).toBeTruthy();

    fireEvent.click(within(strip()).getByTestId("player-expand"));
    expect(screen.queryByTestId("player-strip")).toBeNull();
    expect(screen.getByRole("button", { name: "player.restart" })).toBeTruthy();
    expect(window.sessionStorage.getItem("brik.player.collapsed")).toBe("0");
  });
});
