/**
 * The 30 s trial panel, one preset at a time (owner decision 2026-12-16):
 * window selector (S1), a list of presets where only the chosen one is
 * rendered on the window, loudness-matched A/B (S3), the "30 s trial" label
 * (S6), the active / previous trial (S7), errors (S8) and the full track (S10).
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

type PlayerOptions = Record<string, unknown> & {
  keys: string[];
  windowStart: number;
  audible: string | null;
  gains: Record<string, number>;
  fetchPresetWindow: (id: string, start: number, signal: AbortSignal) => Promise<unknown>;
};
const playerCalls: PlayerOptions[] = [];
const idlePlayer = () => ({
  playing: false,
  loading: false,
  loadedKeys: ["original"] as string[],
  error: null as string | null,
  errorKind: null as string | null,
  position: 0,
  duration: 30,
  servedStart: null as number | null,
  toggle: vi.fn(),
  retry: vi.fn(),
});
let player = idlePlayer();
vi.mock("./usePreviewPlayer", () => ({
  usePreviewPlayer: (options: PlayerOptions) => {
    playerCalls.push(options);
    return player;
  },
}));

const renderPreview = vi.fn();
vi.mock("./previewApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./previewApi")>()),
  renderPreview: (...a: unknown[]) => renderPreview(...a),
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
import { PRESETS } from "@/presentation/components/ModulePanel";
import PresetPreviewPanel from "./PresetPreviewPanel";
import { ORIGINAL_KEY } from "./previewGains";

const DEMO = { mode: "demo", sessionId: "sid" } as const;
const PROJECT = { mode: "project", projectId: "proj-1" } as const;

const studioDownload = vi.fn<(format: "wav" | "mp3", presetId?: string) => Promise<Blob>>();

function renderPanel(fullTrack: Partial<ComponentProps<typeof PresetPreviewPanel>> = {}) {
  return render(
    <PresetPreviewPanel
      target={DEMO}
      durationSeconds={200}
      originalLufs={-18}
      presetParamsFor={(params) => ({ ...DEFAULT_PARAMS, ...params, target_lufs_db: -11 })}
      studio={{ read: async () => ({}) as SessionData, download: studioDownload }}
      {...fullTrack}
    />,
  );
}

const lastPlayer = () => playerCalls[playerCalls.length - 1];
const picker = () => screen.getByRole("combobox", { name: "preview.pickLabel" });

/** Picks a preset from the list (the window is not rendered yet). */
function pick(id: string) {
  fireEvent.change(picker(), { target: { value: id } });
}

/** Picks a preset and lets its window render and load, as the player would. */
async function pickReady(id: string, lufs = -9, originalLufs = -18) {
  pick(id);
  renderPreview.mockResolvedValueOnce({
    audio: new ArrayBuffer(8),
    start: lastPlayer().windowStart,
    duration: 30,
    lufs,
    originalLufs,
  });
  player = { ...player, loadedKeys: [ORIGINAL_KEY, id] };
  await act(async () => {
    await lastPlayer().fetchPresetWindow(id, lastPlayer().windowStart, new AbortController().signal);
  });
}

beforeEach(() => {
  player = idlePlayer();
  playerCalls.length = 0;
  renderPreview.mockReset();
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
    expect(screen.getByText("preview.window 0:00 – 0:30")).toBeTruthy();

    fireEvent.change(slider, { target: { value: "95" } });
    expect(screen.getByText("preview.window 1:35 – 2:05")).toBeTruthy();
    act(() => {
      vi.advanceTimersByTime(400);
    });
    expect(lastPlayer().windowStart).toBe(95);
  });

  it("lists the 8 presets to pick one at a time, with no grid and nothing rendered yet", () => {
    renderPanel();

    const options = within(picker()).getAllByRole("option");
    expect(options.map((o) => (o as HTMLOptionElement).value)).toEqual(["", ...PRESETS.map((p) => p.id)]);
    expect(screen.queryByRole("list", { name: "preview.grid" })).toBeNull();
    expect(screen.queryByRole("button", { name: "preview.prepare" })).toBeNull();
    expect(lastPlayer().keys).toEqual([ORIGINAL_KEY]);
    expect(renderPreview).not.toHaveBeenCalled();
  });

  it("renders only the chosen preset on the window, with the parameters /process would get", async () => {
    renderPanel();
    pick("empuje");

    expect(lastPlayer().keys).toEqual([ORIGINAL_KEY, "empuje"]);
    renderPreview.mockResolvedValueOnce({ audio: new ArrayBuffer(8), start: 0, duration: 30, lufs: -9, originalLufs: -18 });
    await act(async () => {
      await lastPlayer().fetchPresetWindow("empuje", 0, new AbortController().signal);
    });

    const empuje = PRESETS.find((p) => p.id === "empuje")!;
    expect(renderPreview).toHaveBeenCalledWith(
      DEMO,
      "empuje",
      { ...DEFAULT_PARAMS, ...empuje.params, target_lufs_db: -11 },
      0,
      expect.any(AbortSignal),
    );
  });

  it("says the 30 s window is being mastered, then that it is ready", async () => {
    renderPanel();
    player = { ...player, loading: true };
    pick("fuego");
    expect(screen.getByRole("status").textContent).toContain("preview.stage.window mastering.presets.fuego.name");

    player = { ...player, loading: false };
    await pickReady("fuego");
    expect(screen.getByRole("status").textContent).toContain("preview.stage.ready");
  });

  it("always says the player is a 30 s trial, with the window times (S6)", () => {
    renderPanel();
    expect(screen.getByText("preview.badge 0:00 – 0:30")).toBeTruthy();
  });

  it("compares the original and the active preset loudness-matched on the window, with a toggle (S3)", async () => {
    renderPanel();
    await pickReady("empuje", -9, -18);

    expect(lastPlayer().audible).toBe("empuje");
    const matched = lastPlayer().gains;
    expect(matched[ORIGINAL_KEY] < 1 || matched.empuje < 1).toBe(true);

    fireEvent.click(screen.getByRole("switch", { name: "preview.loudnessMatch" }));
    expect(lastPlayer().gains).toEqual({ [ORIGINAL_KEY]: 1, empuje: 1 });

    fireEvent.click(screen.getByRole("button", { name: "preview.sourceOriginal" }));
    expect(lastPlayer().audible).toBe(ORIGINAL_KEY);
  });

  it("plays the original until the chosen preset's window has rendered", () => {
    renderPanel();
    pick("empuje");
    expect(lastPlayer().audible).toBe(ORIGINAL_KEY);
    expect(screen.getByRole("button", { name: "preview.sourcePreset mastering.presets.empuje.name" })).toHaveProperty("disabled", true);
  });

  it("shows the active preset and goes back to the previous one (S7)", async () => {
    renderPanel();
    expect(screen.getByText("preview.noneActive")).toBeTruthy();
    expect(screen.getByRole("button", { name: "preview.restorePrevious" })).toHaveProperty("disabled", true);

    pick("universal");
    pick("cinta");
    expect(await screen.findByText("preview.active mastering.presets.cinta.name")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "preview.restorePrevious" }));
    expect(await screen.findByText("preview.active mastering.presets.universal.name")).toBeTruthy();
    expect((picker() as HTMLSelectElement).value).toBe("universal");
  });

  it("offers a retry and another 30 s window when the window failed", () => {
    vi.useFakeTimers();
    player = { ...idlePlayer(), error: "boom", errorKind: "timeout" };
    renderPanel();

    const alert = screen.getByRole("alert");
    expect(within(alert).getByText("preview.errors.windowTitle")).toBeTruthy();
    expect(within(alert).getByText("preview.errors.timeout")).toBeTruthy();
    fireEvent.click(within(alert).getByRole("button", { name: "preview.retry" }));
    expect(player.retry).toHaveBeenCalled();

    fireEvent.click(within(alert).getByRole("button", { name: "preview.anotherWindow" }));
    act(() => {
      vi.advanceTimersByTime(10);
    });
    expect(lastPlayer().windowStart).toBe(30);
  });

  it("retries the window on its own while the track is still analyzed", () => {
    vi.useFakeTimers();
    player = { ...idlePlayer(), error: "busy", errorKind: "analyzing" };
    renderPanel();

    act(() => {
      vi.advanceTimersByTime(5_100);
    });
    expect(player.retry).toHaveBeenCalledTimes(1);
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

  it("applies the active ready preset as the full master from 'Generate full track'", async () => {
    const onUseForFullTrack = vi.fn();
    const first = renderPanel({ onUseForFullTrack });
    expect(
      within(region()).getByRole("button", { name: "preview.full.generate" }),
    ).toHaveProperty("disabled", true);
    expect(within(region()).getByText("preview.full.pickPreset")).toBeTruthy();
    first.unmount();

    renderPanel({ onUseForFullTrack });
    await pickReady("empuje");
    expect(await within(region()).findByText("preview.full.hint mastering.presets.empuje.name")).toBeTruthy();
    fireEvent.click(within(region()).getByRole("button", { name: "preview.full.generate" }));
    expect(onUseForFullTrack).toHaveBeenCalledWith("empuje");
  });

  it("says the full track is rendering and keeps the action disabled meanwhile", async () => {
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", fullTrackBusy: true });
    await pickReady("empuje");
    expect(within(region()).getByText("preview.full.rendering")).toBeTruthy();
    expect(
      within(region()).getByRole("button", { name: "preview.full.generate" }),
    ).toHaveProperty("disabled", true);
    expect(within(region()).queryByRole("button", { name: "preview.full.download" })).toBeNull();
  });

  it("labels the full master apart from the 30 s trial (S6)", async () => {
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", canDownload: true });
    await pickReady("empuje");
    expect(within(region()).getByText("preview.full.badge")).toBeTruthy();
    expect(within(region()).getByRole("button", { name: "preview.full.download" })).toBeTruthy();
    expect(within(region()).queryByText(/^preview\.badge/)).toBeNull();
    expect(screen.getByText("preview.badge 0:00 – 0:30")).toBeTruthy();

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
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", canDownload: true });
    await pickReady("empuje");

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
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", canDownload: true });
    await pickReady("empuje");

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
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", canDownload: true });
    await pickReady("empuje");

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

  it("offers no download to a user who may not download (role gating S3)", async () => {
    renderPanel({ onUseForFullTrack: vi.fn(), fullTrackPresetId: "empuje", canDownload: false });
    await pickReady("empuje");
    expect(within(region()).queryByRole("button", { name: "preview.full.download" })).toBeNull();
    expect(within(region()).getByText("preview.full.downloadAdminOnly")).toBeTruthy();
  });
});

describe("PresetPreviewPanel for a signed-in user's project (S14)", () => {
  it("renders the windows and asks the signed URL by project", async () => {
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    fetchDownloadUrl.mockResolvedValue({
      url: "https://r2.test/masters/empuje.wav?sig=1",
      filename: "Mi_temaMasterizado.wav",
      expires_in: 900,
      size_bytes: 1,
    });
    renderPanel({
      target: PROJECT,
      onUseForFullTrack: vi.fn(),
      fullTrackPresetId: "empuje",
      canDownload: true,
    });
    await pickReady("empuje");

    expect(renderPreview).toHaveBeenCalledWith(PROJECT, "empuje", expect.any(Object), 0, expect.any(AbortSignal));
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
