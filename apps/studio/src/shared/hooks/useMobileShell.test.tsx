import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { useMobileShell } from "./useMobileShell";

type ChangeListener = (event: MediaQueryListEvent) => void;

interface FakeDevice {
  width: number;
  coarsePointer: boolean;
}

/**
 * jsdom does not implement matchMedia. This fake evaluates the media features
 * the hook may ask about against a fake device, so the tests do not depend on
 * whether the hook uses one combined query or several.
 */
function installFakeDevice(initial: FakeDevice) {
  const device = { ...initial };
  const queries: Array<{ media: string; listeners: Set<ChangeListener> }> = [];

  const evaluate = (media: string) =>
    media.split(",").some((part) => {
      const feature = part.trim();
      const maxWidth = /^\(max-width:\s*(\d+)px\)$/.exec(feature);
      if (maxWidth) return device.width <= Number(maxWidth[1]);
      if (feature === "(pointer: coarse)") return device.coarsePointer;
      throw new Error(`Unexpected media feature: ${feature}`);
    });

  window.matchMedia = ((media: string) => {
    const listeners = new Set<ChangeListener>();
    queries.push({ media, listeners });
    return {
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
    };
  }) as unknown as typeof window.matchMedia;

  const change = (next: Partial<FakeDevice>) => {
    Object.assign(device, next);
    for (const { media, listeners } of queries) {
      for (const listener of listeners) {
        listener({ matches: evaluate(media), media } as MediaQueryListEvent);
      }
    }
  };

  return { change };
}

const DESKTOP: FakeDevice = { width: 1440, coarsePointer: false };
const NARROW: FakeDevice = { width: 390, coarsePointer: false };
const TOUCH_TABLET: FakeDevice = { width: 1024, coarsePointer: true };

beforeEach(() => {
  installFakeDevice(DESKTOP);
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("useMobileShell", () => {
  it("is false when the flag is unset, even on a phone", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "");
    installFakeDevice({ width: 390, coarsePointer: true });

    expect(renderHook(() => useMobileShell()).result.current).toBe(false);
  });

  it("is false when the flag has any value other than 1", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "true");
    installFakeDevice(NARROW);

    expect(renderHook(() => useMobileShell()).result.current).toBe(false);
  });

  it("is true with the flag on and a viewport of 767px or less", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "1");
    installFakeDevice({ width: 767, coarsePointer: false });

    expect(renderHook(() => useMobileShell()).result.current).toBe(true);
  });

  it("is true with the flag on and a coarse pointer on a wide screen", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "1");
    installFakeDevice(TOUCH_TABLET);

    expect(renderHook(() => useMobileShell()).result.current).toBe(true);
  });

  it("is false with the flag on at a desktop size with a fine pointer", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "1");
    installFakeDevice({ width: 768, coarsePointer: false });

    expect(renderHook(() => useMobileShell()).result.current).toBe(false);
  });

  it("follows media changes after mount", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "1");
    const device = installFakeDevice(DESKTOP);
    const { result } = renderHook(() => useMobileShell());
    expect(result.current).toBe(false);

    act(() => device.change({ width: 390 }));
    expect(result.current).toBe(true);

    act(() => device.change({ width: 1440 }));
    expect(result.current).toBe(false);
  });

  it("renders false on the server", () => {
    vi.stubEnv("NEXT_PUBLIC_MOBILE_SHELL", "1");
    installFakeDevice(NARROW);
    function Probe() {
      return <span>{String(useMobileShell())}</span>;
    }

    expect(renderToString(<Probe />)).toContain("false");
  });
});
