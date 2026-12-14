/**
 * S8 (mobile shell): one install hook shared by the landing QR card and the
 * /instalar page. A page cannot install the app by itself; it can only keep
 * the browser's `beforeinstallprompt` event and open that prompt later.
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Hook = typeof import("./useInstallPrompt").useInstallPrompt;

const DESKTOP_CHROME =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";
const IPHONE_SAFARI =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1";
const IPAD_DESKTOP_MODE =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15";

function setDevice({
  userAgent = DESKTOP_CHROME,
  platform = "Win32",
  maxTouchPoints = 0,
  standalone = false,
}: {
  userAgent?: string;
  platform?: string;
  maxTouchPoints?: number;
  standalone?: boolean;
} = {}) {
  vi.spyOn(navigator, "userAgent", "get").mockReturnValue(userAgent);
  vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
  Object.defineProperty(navigator, "maxTouchPoints", { value: maxTouchPoints, configurable: true });
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: standalone && query === "(display-mode: standalone)",
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
}

/** A fake `beforeinstallprompt` event, as Chrome/Edge/Samsung fire it. */
function fireInstallPrompt(outcome: "accepted" | "dismissed" = "accepted") {
  const event = new Event("beforeinstallprompt", { cancelable: true }) as Event & {
    prompt: ReturnType<typeof vi.fn>;
    userChoice: Promise<{ outcome: string; platform: string }>;
  };
  event.prompt = vi.fn().mockResolvedValue(undefined);
  event.userChoice = Promise.resolve({ outcome, platform: "web" });
  act(() => {
    window.dispatchEvent(event);
  });
  return event;
}

async function loadHook(): Promise<Hook> {
  // Fresh module per test: the captured prompt lives in module scope.
  vi.resetModules();
  return (await import("./useInstallPrompt")).useInstallPrompt;
}

describe("useInstallPrompt", () => {
  beforeEach(() => setDevice());
  afterEach(() => vi.restoreAllMocks());

  it("is unsupported on a desktop browser that never offers the prompt", async () => {
    const useInstallPrompt = await loadHook();
    const { result } = renderHook(() => useInstallPrompt());
    expect(result.current.status).toBe("unsupported");
  });

  it("captures beforeinstallprompt and offers the install prompt", async () => {
    const useInstallPrompt = await loadHook();
    const { result } = renderHook(() => useInstallPrompt());
    const event = fireInstallPrompt();
    expect(event.defaultPrevented).toBe(true);
    expect(result.current.status).toBe("prompt");
  });

  it("keeps a prompt fired before any component mounted", async () => {
    const useInstallPrompt = await loadHook();
    fireInstallPrompt();
    const { result } = renderHook(() => useInstallPrompt());
    expect(result.current.status).toBe("prompt");
  });

  it("opens the browser prompt and reports installed when accepted", async () => {
    const useInstallPrompt = await loadHook();
    const { result } = renderHook(() => useInstallPrompt());
    const event = fireInstallPrompt("accepted");

    let outcome: string | undefined;
    await act(async () => {
      outcome = await result.current.promptInstall();
    });

    expect(event.prompt).toHaveBeenCalledTimes(1);
    expect(outcome).toBe("accepted");
    expect(result.current.status).toBe("installed");
  });

  it("drops the used prompt when the user dismisses it", async () => {
    const useInstallPrompt = await loadHook();
    const { result } = renderHook(() => useInstallPrompt());
    fireInstallPrompt("dismissed");

    let outcome: string | undefined;
    await act(async () => {
      outcome = await result.current.promptInstall();
    });

    expect(outcome).toBe("dismissed");
    // A prompt event can be used once; the browser fires a new one later.
    expect(result.current.status).toBe("unsupported");
  });

  it("reports unavailable when there is no prompt to open", async () => {
    const useInstallPrompt = await loadHook();
    const { result } = renderHook(() => useInstallPrompt());
    let outcome: string | undefined;
    await act(async () => {
      outcome = await result.current.promptInstall();
    });
    expect(outcome).toBe("unavailable");
  });

  it("is installed once appinstalled fires", async () => {
    const useInstallPrompt = await loadHook();
    const { result } = renderHook(() => useInstallPrompt());
    fireInstallPrompt();
    act(() => {
      window.dispatchEvent(new Event("appinstalled"));
    });
    expect(result.current.status).toBe("installed");
  });

  it("is installed when running as the standalone app", async () => {
    setDevice({ standalone: true });
    const useInstallPrompt = await loadHook();
    const { result } = renderHook(() => useInstallPrompt());
    expect(result.current.status).toBe("installed");
  });

  it("detects iPhone Safari, which has no prompt API", async () => {
    setDevice({ userAgent: IPHONE_SAFARI, platform: "iPhone", maxTouchPoints: 5 });
    const useInstallPrompt = await loadHook();
    const { result } = renderHook(() => useInstallPrompt());
    expect(result.current.status).toBe("ios");
  });

  it("detects an iPad that reports itself as a Mac", async () => {
    setDevice({ userAgent: IPAD_DESKTOP_MODE, platform: "MacIntel", maxTouchPoints: 5 });
    const useInstallPrompt = await loadHook();
    const { result } = renderHook(() => useInstallPrompt());
    expect(result.current.status).toBe("ios");
  });

  it("does not take a real Mac for an iPad", async () => {
    setDevice({ userAgent: IPAD_DESKTOP_MODE, platform: "MacIntel", maxTouchPoints: 0 });
    const useInstallPrompt = await loadHook();
    const { result } = renderHook(() => useInstallPrompt());
    expect(result.current.status).toBe("unsupported");
  });
});
