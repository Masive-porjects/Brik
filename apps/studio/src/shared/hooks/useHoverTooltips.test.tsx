/**
 * Mobile shell T4 (S5, gated by S1): hover tooltips only on devices that can
 * hover with a fine pointer. Without the flag, tooltips behave as before.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { useHoverTooltips } from "./useHoverTooltips";

type ChangeListener = (event: MediaQueryListEvent) => void;

interface FakeDevice {
  hover: boolean;
  finePointer: boolean;
}

/** jsdom has no matchMedia: evaluate the hover and pointer features against a fake device. */
function installFakeDevice(initial: FakeDevice) {
  const device = { ...initial };
  const listeners = new Set<ChangeListener>();

  const evaluate = (media: string) =>
    media.split(" and ").every((part) => {
      const feature = part.trim();
      if (feature === "(hover: hover)") return device.hover;
      if (feature === "(pointer: fine)") return device.finePointer;
      throw new Error(`Unexpected media feature: ${feature}`);
    });

  window.matchMedia = ((media: string) => ({
    get matches() {
      return evaluate(media);
    },
    media,
    onchange: null,
    addEventListener: (_type: string, listener: ChangeListener) => listeners.add(listener),
    removeEventListener: (_type: string, listener: ChangeListener) => listeners.delete(listener),
    addListener: (listener: ChangeListener) => listeners.add(listener),
    removeListener: (listener: ChangeListener) => listeners.delete(listener),
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;

  return {
    change(next: Partial<FakeDevice>) {
      Object.assign(device, next);
      for (const listener of listeners) listener({ matches: false, media: "" } as MediaQueryListEvent);
    },
  };
}

const MOUSE: FakeDevice = { hover: true, finePointer: true };
const TOUCH: FakeDevice = { hover: false, finePointer: false };

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("useHoverTooltips", () => {
  it("keeps tooltips with the flag off, without asking matchMedia", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "");
    window.matchMedia = (() => {
      throw new Error("matchMedia must not be called with the flag off");
    }) as unknown as typeof window.matchMedia;
    const { result } = renderHook(() => useHoverTooltips());
    expect(result.current).toBe(true);
  });

  it("keeps tooltips on a touch device when the flag is off", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "true");
    installFakeDevice(TOUCH);
    expect(renderHook(() => useHoverTooltips()).result.current).toBe(true);
  });

  it("shows tooltips with the flag on and a mouse", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "1");
    installFakeDevice(MOUSE);
    expect(renderHook(() => useHoverTooltips()).result.current).toBe(true);
  });

  it("hides tooltips with the flag on and a touch screen", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "1");
    installFakeDevice(TOUCH);
    expect(renderHook(() => useHoverTooltips()).result.current).toBe(false);
  });

  it("hides tooltips with hover but a coarse pointer", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "1");
    installFakeDevice({ hover: true, finePointer: false });
    expect(renderHook(() => useHoverTooltips()).result.current).toBe(false);
  });

  it("follows input changes", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "1");
    const device = installFakeDevice(MOUSE);
    const { result } = renderHook(() => useHoverTooltips());
    act(() => device.change(TOUCH));
    expect(result.current).toBe(false);
    act(() => device.change(MOUSE));
    expect(result.current).toBe(true);
  });

  it("renders tooltips on the server", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "1");
    function Probe() {
      return <span>{String(useHoverTooltips())}</span>;
    }
    expect(renderToString(<Probe />)).toContain("true");
  });
});
