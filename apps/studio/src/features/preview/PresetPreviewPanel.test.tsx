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
const previewCalls: Array<Record<string, unknown>> = [];
vi.mock("./usePresetPreview", () => ({
  usePresetPreview: (options: Record<string, unknown>) => {
    previewCalls.push(options);
    return preview;
  },
}));

const playerCalls: Array<Record<string, unknown>> = [];
const idlePlayer = () => ({
  playing: false,
  loading: false,
  error: null as string | null,
  errorKind: null as string | null,
  position: 0,
  toggle: vi.fn(),
  retry: vi.fn(),
});
let player = idlePlayer();
vi.mock("./usePreviewPlayer", () => ({
  usePreviewPlayer: (options: Record<string, unknown>) => {
    playerCalls.push(options);
    return player;
  },
}));

const fetchDownloadUrl = vi.fn();
vi.mock("./deliveryApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./deliveryApi")>()),
  fetchDownloadUrl: (...a: unknown[]) => fetchDownloadUrl(...a),
}));

import type { ComponentProps } from "react";
import { ApiError } from "@/adapters/api/client";
import en from "@/i18n/locales/en.json";
import es from "@/i18n/locales/es.json";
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
    errorKind: null,
    windowStart: 40,
    setWindowStart: vi.fn(),
    activeId: null,
    previousId: null,
    select: vi.fn(),
    restorePrevious: vi.fn(),
  };
}

const DEMO = { mode: "demo", sessionId: "sid" } as const;
const PROJECT = { mode: "project", projectId: "proj-1" } as const;

const studioDownload = vi.fn<(format: "wav" | "mp3", presetId?: string) => Promise<Blob>>();

function renderPanel(fullTrack: Partial<ComponentProps<typeof PresetPreviewPanel>> = {}) {
  return render(
    <PresetPreviewPanel
      target={DEMO}
      durationSeconds={200}
      originalLufs={-18}
      presetParamsFor={(params) => ({ ...DEFAULT_PARAMS, ...params })}
      studio={{ read: async () => ({}) as SessionData, download: studioDownload }}
      {...fullTrack}
    />,
  );
}

const card = (id: string) =>
  screen.getByRole("group", { name: `mastering.presets.${id}.name` });

beforeEach(() => {
  preview = basePreview();
  player = idlePlayer();
  playerCalls.length = 0;
  previewCalls.length = 0;
  studioDownload.mockReset();
  fetchDownloadUrl.mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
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
    expect(within(alert).getByText("preview.errors.warmTitle")).toBeTruthy();
    expect(within(alert).getByText("preview.errors.generic")).toBeTruthy();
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

describe("PresetPreviewPanel staged progress and errors (S8)", () => {
  it("shows the stage being waited on, with the render percent and an approximate wait", () => {
    renderPanel();
    const status = screen.getByRole("status");
    expect(within(status).getByText("preview.stage.rendering mastering.presets.fuego.name 42")).toBeTruthy();
    expect(within(status).getByText("preview.stage.count 2 5")).toBeTruthy();
    expect(within(status).getByText("preview.stage.estimate")).toBeTruthy();
  });

  it("says the request is on its way, then the trial is loading, then it is ready", () => {
    preview = { ...basePreview(), warming: true };
    const first = renderPanel();
    expect(within(screen.getByRole("status")).getByText("preview.stage.requesting")).toBeTruthy();
    first.unmount();

    const settled = { universal: "ready", fuego: "ready", claridad: "idle", cinta: "idle", natural: "idle", espacial: "idle", cinematico: "idle", empuje: "idle" };
    preview = { ...basePreview(), statuses: settled };
    player.loading = true;
    const second = renderPanel();
    expect(within(screen.getByRole("status")).getByText("preview.stage.trial")).toBeTruthy();
    expect(screen.queryByText("preview.stage.estimate")).toBeNull();
    second.unmount();

    player.loading = false;
    renderPanel();
    expect(within(screen.getByRole("status")).getByText("preview.stage.ready")).toBeTruthy();
  });

  it("offers a retry and another 30 s window when the slice failed, and keeps play enabled", () => {
    player.error = "slow";
    player.errorKind = "timeout";
    renderPanel();
    const alert = screen.getByRole("alert");
    expect(within(alert).getByText("preview.errors.windowTitle")).toBeTruthy();
    expect(within(alert).getByText("preview.errors.timeout")).toBeTruthy();

    fireEvent.click(within(alert).getByRole("button", { name: "preview.retry" }));
    expect(player.retry).toHaveBeenCalledTimes(1);

    fireEvent.click(within(alert).getByRole("button", { name: "preview.anotherWindow" }));
    expect(preview.setWindowStart).toHaveBeenCalledWith(70);

    const play = screen.getByRole("button", { name: "preview.play" });
    expect(play).toHaveProperty("disabled", false);
    fireEvent.click(play);
    expect(player.retry).toHaveBeenCalledTimes(2);
  });

  it("explains a lost session plainly and suggests uploading again, with nothing to retry", () => {
    preview = { ...basePreview(), error: "Session not found", errorKind: "sessionLost" };
    renderPanel();
    const alert = screen.getByRole("alert");
    expect(within(alert).getByText("preview.errors.sessionLost")).toBeTruthy();
    expect(within(alert).queryByRole("button")).toBeNull();
    expect(screen.getByRole("button", { name: "preview.prepare" })).toHaveProperty("disabled", false);
  });

  it("retries the warm-up on its own while the track is still analyzed", () => {
    vi.useFakeTimers();
    preview = { ...basePreview(), error: "still analyzing", errorKind: "analyzing" };
    renderPanel();
    expect(within(screen.getByRole("alert")).getByText("preview.errors.analyzing")).toBeTruthy();
    expect(preview.warm).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(5_000));
    expect(preview.warm).toHaveBeenCalledTimes(1);
    expect(preview.warm).toHaveBeenCalledWith();
  });

  it("retries a failed preset on its own from its card", () => {
    renderPanel();
    fireEvent.click(within(card("natural")).getByRole("button", { name: "preview.retryPreset" }));
    expect(preview.warm).toHaveBeenCalledWith(["natural"]);
    expect(within(card("fuego")).queryByRole("button", { name: "preview.retryPreset" })).toBeNull();
  });
});

describe("PresetPreviewPanel full track and delivery (S6, S8, S10)", () => {
  const SIGNED = {
    url: "https://r2.test/scope/masters/empuje_mastered.wav?sig=1",
    filename: "Mi_temaMasterizado.wav",
    expires_in: 900,
    size_bytes: 57_000_000,
  };
  const region = () => screen.getByRole("region", { name: "preview.full.title" });

  /** Records the href of every link the panel clicks to start a download. */
  function captureLinkClicks(): string[] {
    const hrefs: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      hrefs.push(this.href);
    });
    return hrefs;
  }

  function stubObjectUrls() {
    // jsdom has no object URLs: define them on the static `URL` for this test.
    const create = vi.fn(() => "blob:http://localhost/full-master");
    const revoke = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { value: create, configurable: true, writable: true });
    Object.defineProperty(URL, "revokeObjectURL", { value: revoke, configurable: true, writable: true });
    return { create, revoke };
  }

  it("is hidden when the page does not offer the full track", () => {
    renderPanel();
    expect(screen.queryByRole("region", { name: "preview.full.title" })).toBeNull();
  });

  it("applies the active ready preset as the full master from 'Generate full track'", () => {
    const onUseForFullTrack = vi.fn();
    const first = renderPanel({ onUseForFullTrack });
    expect(
      within(region()).getByRole("button", { name: "preview.full.generate" }),
    ).toHaveProperty("disabled", true);
    expect(within(region()).getByText("preview.full.pickPreset")).toBeTruthy();
    first.unmount();

    preview = { ...basePreview(), activeId: "empuje" };
    renderPanel({ onUseForFullTrack });
    expect(within(region()).getByText("preview.full.hint mastering.presets.empuje.name")).toBeTruthy();
    fireEvent.click(within(region()).getByRole("button", { name: "preview.full.generate" }));
    expect(onUseForFullTrack).toHaveBeenCalledWith("empuje");
  });

  it("says the full track is rendering and keeps the action disabled meanwhile", () => {
    preview = { ...basePreview(), activeId: "empuje" };
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", fullTrackBusy: true });
    expect(within(region()).getByText("preview.full.rendering")).toBeTruthy();
    expect(
      within(region()).getByRole("button", { name: "preview.full.generate" }),
    ).toHaveProperty("disabled", true);
    expect(within(region()).queryByRole("button", { name: "preview.full.download" })).toBeNull();
  });

  it("labels the full master apart from the 30 s trial (S6)", () => {
    preview = { ...basePreview(), activeId: "empuje" };
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", canDownload: true });
    expect(within(region()).getByText("preview.full.badge")).toBeTruthy();
    expect(within(region()).getByRole("button", { name: "preview.full.download" })).toBeTruthy();
    expect(within(region()).queryByText(/^preview\.badge/)).toBeNull();
    expect(screen.getByText("preview.badge 0:40 – 1:10")).toBeTruthy();

    for (const locale of [es, en]) {
      const { badge, full } = locale.preview;
      expect(full.badge).not.toBe(badge);
      expect(full.badge).not.toMatch(/30 s/);
      expect(full.download).not.toMatch(/30 s/);
      expect(badge).toMatch(/30 s/);
    }
    expect(es.preview.full.badge).toMatch(/Máster completo/);
    expect(es.preview.full.download).toMatch(/máster completo/);
  });

  it("downloads through the signed URL with a link click, in stages (S8, S10)", async () => {
    const hrefs = captureLinkClicks();
    let answer!: (value: typeof SIGNED) => void;
    fetchDownloadUrl.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    preview = { ...basePreview(), activeId: "empuje" };
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", canDownload: true });

    fireEvent.click(within(region()).getByRole("button", { name: "preview.full.download" }));
    expect(within(region()).getByText("preview.full.stage.preparing")).toBeTruthy();
    expect(fetchDownloadUrl).toHaveBeenCalledWith(DEMO, "empuje", expect.any(AbortSignal));

    await act(async () => answer(SIGNED));
    expect(await within(region()).findByText("preview.full.stage.started")).toBeTruthy();
    expect(hrefs).toEqual([SIGNED.url]);
    expect(studioDownload).not.toHaveBeenCalled();
  });

  it("falls back to the streamed download when the signed URL is unavailable (503)", async () => {
    const hrefs = captureLinkClicks();
    const urls = stubObjectUrls();
    fetchDownloadUrl.mockRejectedValue(new ApiError("unavailable", 503));
    studioDownload.mockResolvedValue(new Blob(["RIFF"], { type: "audio/wav" }));
    preview = { ...basePreview(), activeId: "empuje" };
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", canDownload: true });

    fireEvent.click(within(region()).getByRole("button", { name: "preview.full.download" }));

    expect(await within(region()).findByText("preview.full.stage.started")).toBeTruthy();
    expect(studioDownload).toHaveBeenCalledWith("wav", "empuje");
    expect(hrefs).toEqual(["blob:http://localhost/full-master"]);
    expect(urls.revoke).toHaveBeenCalledWith("blob:http://localhost/full-master");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("explains a failed download plainly and retries it", async () => {
    captureLinkClicks();
    fetchDownloadUrl.mockRejectedValue(new ApiError("unavailable", 503));
    studioDownload.mockRejectedValue(new TypeError("Failed to fetch"));
    preview = { ...basePreview(), activeId: "empuje" };
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", canDownload: true });

    fireEvent.click(within(region()).getByRole("button", { name: "preview.full.download" }));

    const alert = await within(region()).findByRole("alert");
    expect(within(alert).getByText("preview.full.errorTitle")).toBeTruthy();
    expect(within(alert).getByText("preview.errors.network")).toBeTruthy();
    expect(
      within(region()).getByRole("button", { name: "preview.full.download" }),
    ).toHaveProperty("disabled", false);

    fetchDownloadUrl.mockResolvedValue(SIGNED);
    fireEvent.click(within(alert).getByRole("button", { name: "preview.retry" }));
    expect(await within(region()).findByText("preview.full.stage.started")).toBeTruthy();
    expect(fetchDownloadUrl).toHaveBeenCalledTimes(2);
  });

  it("offers no download to a user who may not download (role gating S3)", () => {
    preview = { ...basePreview(), activeId: "empuje" };
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", canDownload: false });
    expect(within(region()).queryByRole("button", { name: "preview.full.download" })).toBeNull();
    expect(within(region()).getByText("preview.full.downloadAdminOnly")).toBeTruthy();
  });
});

describe("PresetPreviewPanel for a signed-in user's project (S14)", () => {
  it("renders the grid and asks every preview and the signed URL by project", async () => {
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    fetchDownloadUrl.mockResolvedValue({
      url: "https://r2.test/masters/empuje.wav?sig=1",
      filename: "Mi_temaMasterizado.wav",
      expires_in: 900,
      size_bytes: 1,
    });
    preview = { ...basePreview(), activeId: "empuje" };

    renderPanel({
      target: PROJECT,
      onUseForFullTrack: vi.fn(),
      fullTrackPresetId: "empuje",
      canDownload: true,
    });

    expect(card("universal")).toBeTruthy();
    expect(previewCalls.at(-1)?.target).toEqual(PROJECT);
    expect(playerCalls.at(-1)?.target).toEqual(PROJECT);
    const region = screen.getByRole("region", { name: "preview.full.title" });
    fireEvent.click(within(region).getByRole("button", { name: "preview.full.download" }));
    expect(fetchDownloadUrl).toHaveBeenCalledWith(PROJECT, "empuje", expect.any(AbortSignal));
    expect(await within(region).findByText("preview.full.stage.started")).toBeTruthy();
  });

  it("keeps one target object across renders, so its slices are not refetched", () => {
    const first = renderPanel({ target: { mode: "project", projectId: "proj-1" } });
    first.rerender(
      <PresetPreviewPanel
        target={{ mode: "project", projectId: "proj-1" }}
        durationSeconds={200}
        originalLufs={-18}
        presetParamsFor={(params) => ({ ...DEFAULT_PARAMS, ...params })}
        studio={{ read: async () => ({}) as SessionData, download: studioDownload }}
      />,
    );

    const targets = new Set(playerCalls.map((options) => options.target));
    expect(targets.size).toBe(1);
  });
});
