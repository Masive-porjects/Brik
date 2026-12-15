/**
 * The 30 s preset preview panel (preview-30s T3b): window selector (S1),
 * loudness-matched A/B (S3), preset grid with per-preset status (S5), the
 * "30 s trial" label (S6) and the active / previous trial (S7).
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/i18n", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, params?: Record<string, string | number> | string) =>
      params && typeof params === "object" ? `${key} ${Object.values(params).join(" ")}` : key,
  }),
}));

type PreviewState = Record<string, unknown>;
let preview: PreviewState;
vi.mock("./usePresetPreview", () => ({ usePresetPreview: () => preview }));

const playerCalls: Array<Record<string, unknown>> = [];
const player = { playing: false, loading: false, error: null, position: 0, toggle: vi.fn(), retry: vi.fn() };
vi.mock("./usePreviewPlayer", () => ({
  usePreviewPlayer: (options: Record<string, unknown>) => {
    playerCalls.push(options);
    return player;
  },
}));

import { DEFAULT_PARAMS, type SessionData } from "@/lib/api";
import PresetPreviewPanel from "./PresetPreviewPanel";
import { ORIGINAL_KEY } from "./previewGains";

function master(lufs: number, status = "completed", progress = 1) {
  return { preset_id: "x", status, progress, master_result: { integrated_lufs: lufs } };
}

function basePreview(): PreviewState {
  return {
    favorites: [],
    toggleFavorite: vi.fn(),
    statuses: {
      universal: "ready",
      fuego: "processing",
      claridad: "queued",
      cinta: "idle",
      natural: "error",
      espacial: "idle",
      cinematico: "idle",
      empuje: "ready",
    },
    presetMasters: {
      universal: master(-14),
      fuego: master(-9, "processing", 0.42),
      empuje: master(-9),
    },
    warm: vi.fn(),
    warming: false,
    error: null,
    windowStart: 40,
    setWindowStart: vi.fn(),
    activeId: null,
    previousId: null,
    select: vi.fn(),
    restorePrevious: vi.fn(),
  };
}

function renderPanel() {
  return render(
    <PresetPreviewPanel
      sessionId="sid"
      durationSeconds={200}
      originalLufs={-18}
      presetParamsFor={(params) => ({ ...DEFAULT_PARAMS, ...params })}
      studio={{ read: async () => ({}) as SessionData }}
    />,
  );
}

const card = (id: string) =>
  screen.getByRole("group", { name: `mastering.presets.${id}.name` });

beforeEach(() => {
  preview = basePreview();
  playerCalls.length = 0;
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("PresetPreviewPanel", () => {
  it("labels the 30 s window as mm:ss – mm:ss and moves it from the slider (S1)", () => {
    vi.useFakeTimers();
    renderPanel();
    const slider = screen.getByRole("slider", { name: "preview.windowLabel" });
    expect(slider).toHaveProperty("max", "170");
    expect(screen.getByText("preview.window 0:40 – 1:10")).toBeTruthy();

    fireEvent.change(slider, { target: { value: "95" } });
    expect(screen.getByText("preview.window 1:35 – 2:05")).toBeTruthy();
    act(() => vi.advanceTimersByTime(400));
    expect(preview.setWindowStart).toHaveBeenCalledWith(95);
  });

  it("shows each preset's status and lets ready presets play while others render (S5)", () => {
    renderPanel();
    expect(within(card("universal")).getByText("preview.status.ready")).toBeTruthy();
    expect(within(card("fuego")).getByText("preview.status.processing 42")).toBeTruthy();
    expect(within(card("claridad")).getByText("preview.status.queued")).toBeTruthy();
    expect(within(card("cinta")).getByText("preview.status.idle")).toBeTruthy();
    expect(within(card("natural")).getByText("preview.status.error")).toBeTruthy();

    const fuego = within(card("fuego")).getByRole("button", { name: /mastering.presets.fuego.name/ });
    expect(fuego).toHaveProperty("disabled", true);
    fireEvent.click(within(card("empuje")).getByRole("button", { name: /mastering.presets.empuje.name/ }));
    expect(preview.select).toHaveBeenCalledWith("empuje");
  });

  it("toggles a preset as favorite from its star (S5)", () => {
    preview.favorites = ["cinta"];
    renderPanel();
    const cintaStar = within(card("cinta")).getByRole("button", { name: "preview.favorite" });
    expect(cintaStar.getAttribute("aria-pressed")).toBe("true");
    const fuegoStar = within(card("fuego")).getByRole("button", { name: "preview.favorite" });
    expect(fuegoStar.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(fuegoStar);
    expect(preview.toggleFavorite).toHaveBeenCalledWith("fuego");
  });

  it("prepares the previews and offers a retry when the warm-up fails (S5)", () => {
    const first = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "preview.prepare" }));
    expect(preview.warm).toHaveBeenCalledTimes(1);
    first.unmount();

    preview = { ...basePreview(), error: "boom" };
    renderPanel();
    const alert = screen.getByRole("alert");
    expect(within(alert).getByText("preview.warmError boom")).toBeTruthy();
    fireEvent.click(within(alert).getByRole("button", { name: "preview.retry" }));
    expect(preview.warm).toHaveBeenCalledTimes(1);
  });

  it("always says the player is a 30 s trial, with the window times (S6)", () => {
    renderPanel();
    expect(screen.getByText("preview.badge 0:40 – 1:10")).toBeTruthy();
  });

  it("shows the active preset and enables 'back to previous' only when there is one (S7)", () => {
    const first = renderPanel();
    expect(screen.getByText("preview.noneActive")).toBeTruthy();
    expect(screen.getByRole("button", { name: "preview.restorePrevious" })).toHaveProperty("disabled", true);
    first.unmount();

    preview = { ...basePreview(), activeId: "empuje", previousId: "universal" };
    renderPanel();
    expect(screen.getByText("preview.active mastering.presets.empuje.name")).toBeTruthy();
    const restore = screen.getByRole("button", { name: "preview.restorePrevious" });
    expect(restore).toHaveProperty("disabled", false);
    fireEvent.click(restore);
    expect(preview.restorePrevious).toHaveBeenCalledTimes(1);
  });

  it("compares the original and the active preset loudness-matched by default, with a toggle (S3)", () => {
    preview = { ...basePreview(), activeId: "empuje", previousId: "universal" };
    renderPanel();
    let last = playerCalls[playerCalls.length - 1];
    expect(last.audible).toBe("empuje");
    expect(last.keys).toEqual([ORIGINAL_KEY, "empuje", "universal"]);
    const gains = last.gains as Record<string, number>;
    expect(20 * Math.log10(gains.empuje)).toBeCloseTo(-9, 6);
    expect(20 * Math.log10(gains.universal)).toBeCloseTo(-4, 6);

    fireEvent.click(screen.getByRole("button", { name: "preview.sourceOriginal" }));
    last = playerCalls[playerCalls.length - 1];
    expect(last.audible).toBe(ORIGINAL_KEY);

    const matching = screen.getByRole("switch", { name: "preview.loudnessMatch" });
    expect(matching.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(matching);
    last = playerCalls[playerCalls.length - 1];
    expect(Object.values(last.gains as Record<string, number>)).toEqual([1, 1, 1]);
  });
});
