/**
 * Mobile shell S4 ("reproductor plegable") for the mix A/B: on phones both
 * sides fold into one strip, each keeping its own play/pause and time (the
 * two sides are independent players). Folding keeps the WaveSurfer instances
 * and the state lasts for the session. Shell off: unchanged.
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
      getDuration: () => 60,
      pause() {},
      playPause: vi.fn(),
      setTime() {},
      destroy() {},
      unAll() {},
    };
    instances.push(ws as unknown as FakeWs);
    return ws;
  };
  return { default: { create } };
});
// Like the real hook, onError is a stable function.
vi.mock("@/adapters/api/useMediaSrc", () => {
  const noop = () => {};
  return { useMediaSrc: (locator: string | null) => ({ src: locator, onError: noop }) };
});
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/shared/hooks/useMobileShell", () => ({ useMobileShell: () => shell.on }));

import MixWaveformAB from "./MixWaveformAB";

const byUrl = (url: string): FakeWs => {
  const ws = instances.find((i) => i.url === url);
  if (!ws) throw new Error(`no instance for ${url}`);
  return ws;
};

function renderAB() {
  const view = render(<MixWaveformAB originalUrl="orig.wav" mixedUrl="mix.wav" />);
  act(() => {
    byUrl("orig.wav").fire("ready");
    byUrl("mix.wav").fire("ready");
  });
  return view;
}

const strip = () => screen.getByTestId("mixab-strip");

afterEach(() => {
  cleanup();
  instances.length = 0;
  shell.on = false;
  window.sessionStorage.clear();
});

describe("MixWaveformAB with the mobile shell off", () => {
  it("renders both full sides with no fold control", () => {
    renderAB();

    expect(screen.queryByTestId("mixab-collapse")).toBeNull();
    expect(screen.queryByTestId("mixab-strip")).toBeNull();
    expect(screen.getAllByRole("button", { name: "Volver al inicio" })).toHaveLength(2);
  });
});

describe("MixWaveformAB with the mobile shell on", () => {
  it("folds both sides into one strip wired to their own players", () => {
    shell.on = true;
    renderAB();
    const created = instances.length;

    fireEvent.click(screen.getByTestId("mixab-collapse"));

    const s = strip();
    expect(screen.queryByRole("button", { name: "Volver al inicio" })).toBeNull();
    expect(within(s).getByText("mezcla.originalSideLabel")).toBeTruthy();
    expect(within(s).getByText("mezcla.mixedSideLabel")).toBeTruthy();
    expect(instances.length).toBe(created);

    const [playOriginal, playMixed] = within(s).getAllByRole("button", { name: "player.play" });
    fireEvent.click(playOriginal);
    expect(byUrl("orig.wav").playPause).toHaveBeenCalledTimes(1);
    fireEvent.click(playMixed);
    expect(byUrl("mix.wav").playPause).toHaveBeenCalledTimes(1);

    act(() => byUrl("mix.wav").fire("timeupdate", 75));
    expect(within(s).getByText("1:15")).toBeTruthy();
    expect(within(s).getByText("0:00")).toBeTruthy();

    for (const button of within(s).getAllByRole("button")) {
      expect(button.className).toMatch(/\bmin-h-11\b/);
    }
  });

  it("keeps the folded state for the session and expands back", () => {
    shell.on = true;
    const first = renderAB();
    fireEvent.click(screen.getByTestId("mixab-collapse"));
    expect(window.sessionStorage.getItem("brik.mixAB.collapsed")).toBe("1");
    first.unmount();

    renderAB();
    fireEvent.click(within(strip()).getByTestId("mixab-expand"));

    expect(screen.queryByTestId("mixab-strip")).toBeNull();
    expect(screen.getAllByRole("button", { name: "Volver al inicio" })).toHaveLength(2);
    expect(window.sessionStorage.getItem("brik.mixAB.collapsed")).toBe("0");
  });
});
