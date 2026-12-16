import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/adapters/api/client", () => ({ apiRequest: (...a: unknown[]) => apiRequest(...a) }));
vi.mock("@/adapters/api/config", () => ({ API_BASE: "https://api.test/api" }));

import { DEFAULT_PARAMS } from "@/lib/api";
import {
  fetchPreview,
  previewBase,
  previewTargetKey,
  PREVIEW_TIMEOUT_MS,
  PreviewTimeoutError,
  renderPreview,
  warmPreviews,
  type PreviewTarget,
} from "./previewApi";

const DEMO: PreviewTarget = { mode: "demo", sessionId: "sid" };
const PROJECT: PreviewTarget = { mode: "project", projectId: "p 1" };

beforeEach(() => {
  apiRequest.mockReset();
});
afterEach(() => vi.useRealTimers());

/** An answer that never comes: rejects only when its signal aborts. */
function hangUntilAborted(_url: string, init: RequestInit): Promise<Response> {
  return new Promise((_resolve, reject) => {
    init.signal?.addEventListener("abort", () =>
      reject(new DOMException("The operation was aborted.", "AbortError")),
    );
  });
}

describe("preview targets (S14)", () => {
  it("builds the session base for a demo and the project base for a project", () => {
    expect(previewBase(DEMO)).toBe("https://api.test/api/session/sid");
    expect(previewBase(PROJECT)).toBe("https://api.test/api/projects/p%201");
  });

  it("keys each target apart, and none as empty", () => {
    expect(previewTargetKey(DEMO)).toBe("session:sid");
    expect(previewTargetKey(PROJECT)).toBe("project:p 1");
    expect(previewTargetKey({ mode: "project", projectId: "sid" })).not.toBe(previewTargetKey(DEMO));
    expect(previewTargetKey(null)).toBe("");
  });

  it("asks a project's slice and warm-up by project, never by session", async () => {
    apiRequest.mockResolvedValueOnce(new Response(new ArrayBuffer(0)));
    apiRequest.mockResolvedValueOnce(
      new Response(JSON.stringify({ queued: ["fuego"], ready: [] }), { status: 202 }),
    );

    await fetchPreview(PROJECT, "mastered", "fuego", 0);
    await warmPreviews(PROJECT, [{ preset_id: "fuego", params: DEFAULT_PARAMS }]);

    expect(apiRequest.mock.calls[0][0]).toBe(
      "https://api.test/api/projects/p%201/preview/mastered?start=0&duration=30&preset_id=fuego",
    );
    expect(apiRequest.mock.calls[1][0]).toBe("https://api.test/api/projects/p%201/preview/warm");
  });
});

describe("fetchPreview", () => {
  it("asks for the window of a preset master and reports the window served", async () => {
    const bytes = new Uint8Array([1, 2, 3]).buffer;
    apiRequest.mockResolvedValue(
      new Response(bytes, {
        headers: { "X-Preview-Start": "30.000", "X-Preview-Duration": "30.000" },
      }),
    );

    const preview = await fetchPreview(DEMO, "mastered", "fuego", 42.5);

    expect(apiRequest).toHaveBeenCalledWith(
      "https://api.test/api/session/sid/preview/mastered?start=42.5&duration=30&preset_id=fuego",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    expect(preview.start).toBe(30);
    expect(preview.duration).toBe(30);
    expect(new Uint8Array(preview.audio)).toEqual(new Uint8Array([1, 2, 3]));
  });

  it("asks for the original without a preset", async () => {
    apiRequest.mockResolvedValue(new Response(new ArrayBuffer(0)));

    const preview = await fetchPreview(DEMO, "original", null, 0);

    expect(apiRequest.mock.calls[0][0]).toBe(
      "https://api.test/api/session/sid/preview/original?start=0&duration=30",
    );
    expect(preview.start).toBe(0);
  });

  it("aborts a slice that takes too long and reports a timeout (S8)", async () => {
    vi.useFakeTimers();
    apiRequest.mockImplementation(hangUntilAborted);

    const pending = fetchPreview(DEMO, "original", null, 0);
    const outcome = expect(pending).rejects.toBeInstanceOf(PreviewTimeoutError);
    await vi.advanceTimersByTimeAsync(PREVIEW_TIMEOUT_MS);
    await outcome;

    const signal = (apiRequest.mock.calls[0][1] as RequestInit).signal as AbortSignal;
    expect(signal.aborted).toBe(true);
  });

  it("keeps the caller's own abort as an abort, not a timeout", async () => {
    apiRequest.mockImplementation(hangUntilAborted);
    const controller = new AbortController();

    const pending = fetchPreview(DEMO, "original", null, 0, controller.signal);
    controller.abort();

    await expect(pending).rejects.toHaveProperty("name", "AbortError");
  });
});

describe("warmPreviews", () => {
  it("posts the presets in order with their params and returns the backend answer", async () => {
    apiRequest.mockResolvedValue(
      new Response(JSON.stringify({ queued: ["cinta"], ready: ["fuego"] }), { status: 202 }),
    );
    const items = [
      { preset_id: "fuego", params: DEFAULT_PARAMS },
      { preset_id: "cinta", params: DEFAULT_PARAMS },
    ];

    const answer = await warmPreviews(DEMO, items);

    expect(apiRequest).toHaveBeenCalledWith("https://api.test/api/session/sid/preview/warm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
      signal: expect.any(AbortSignal),
    });
    expect(answer).toEqual({ queued: ["cinta"], ready: ["fuego"] });
  });

  it("gives up a warm-up request that takes too long (S8)", async () => {
    vi.useFakeTimers();
    apiRequest.mockImplementation(hangUntilAborted);

    const pending = warmPreviews(DEMO, [{ preset_id: "fuego", params: DEFAULT_PARAMS }]);
    const outcome = expect(pending).rejects.toBeInstanceOf(PreviewTimeoutError);
    await vi.advanceTimersByTimeAsync(PREVIEW_TIMEOUT_MS);
    await outcome;
  });
});

describe("renderPreview (one preset on the 30 s window)", () => {
  it("posts the preset, its parameters and the window, and reads the loudness headers", async () => {
    apiRequest.mockResolvedValueOnce(
      new Response(new ArrayBuffer(4), {
        headers: {
          "X-Preview-Start": "12.000",
          "X-Preview-Duration": "30.000",
          "X-Preview-Lufs": "-9.40",
          "X-Preview-Original-Lufs": "-17.10",
        },
      }),
    );

    const rendered = await renderPreview(PROJECT, "fuego", DEFAULT_PARAMS, 12);

    const [url, init] = apiRequest.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("https://api.test/api/projects/p%201/preview/render");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      preset_id: "fuego",
      params: DEFAULT_PARAMS,
      start: 12,
      duration: 30,
    });
    expect(rendered).toMatchObject({ start: 12, duration: 30, lufs: -9.4, originalLufs: -17.1 });
  });

  it("reports no loudness when the headers are missing", async () => {
    apiRequest.mockResolvedValueOnce(new Response(new ArrayBuffer(4)));

    const rendered = await renderPreview(DEMO, "fuego", DEFAULT_PARAMS, 0);

    expect(apiRequest.mock.calls[0][0]).toBe("https://api.test/api/session/sid/preview/render");
    expect(rendered.lufs).toBeNull();
    expect(rendered.originalLufs).toBeNull();
  });
});
