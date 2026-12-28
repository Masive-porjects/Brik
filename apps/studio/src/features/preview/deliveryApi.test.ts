/**
 * Full-master delivery through a signed URL (preview-30s P2-U1, S8, S10).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/adapters/api/client", () => ({ apiRequest: (...a: unknown[]) => apiRequest(...a) }));
vi.mock("@/adapters/api/config", () => ({ API_BASE: "https://api.test/api" }));

import { DELIVERY_TIMEOUT_MS, fetchDownloadUrl, startBrowserDownload } from "./deliveryApi";
import { PreviewTimeoutError, type PreviewTarget } from "./previewApi";

const DEMO: PreviewTarget = { mode: "demo", sessionId: "sid" };

beforeEach(() => {
  apiRequest.mockReset();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/** An answer that never comes: rejects only when its signal aborts. */
function hangUntilAborted(_url: string, init: RequestInit): Promise<Response> {
  return new Promise((_resolve, reject) => {
    init.signal?.addEventListener("abort", () =>
      reject(new DOMException("The operation was aborted.", "AbortError")),
    );
  });
}

const SIGNED = {
  url: "https://r2.test/scope/masters/fuego_mastered.wav?sig=1",
  filename: "Mi_temaMasterizado.wav",
  expires_in: 900,
  size_bytes: 57_000_000,
};

describe("fetchDownloadUrl", () => {
  it("asks for the signed URL of the preset's full WAV master", async () => {
    apiRequest.mockResolvedValue(new Response(JSON.stringify(SIGNED)));

    const signed = await fetchDownloadUrl({ mode: "demo", sessionId: "s id" }, "fuego");

    expect(apiRequest).toHaveBeenCalledWith(
      "https://api.test/api/session/s%20id/download-url/wav?preset_id=fuego",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    expect(signed).toEqual(SIGNED);
  });

  it("asks a project's signed URL by project (S14)", async () => {
    apiRequest.mockResolvedValue(new Response(JSON.stringify(SIGNED)));

    await fetchDownloadUrl({ mode: "project", projectId: "p-1" }, "fuego");

    expect(apiRequest.mock.calls[0][0]).toBe(
      "https://api.test/api/projects/p-1/download-url/wav?preset_id=fuego",
    );
  });

  it("passes the API error through, so the caller can fall back (503)", async () => {
    const unavailable = Object.assign(new Error("unavailable"), { status: 503 });
    apiRequest.mockRejectedValue(unavailable);

    await expect(fetchDownloadUrl(DEMO, "fuego")).rejects.toBe(unavailable);
  });

  it("gives up after the delivery timeout with a timeout error (S8)", async () => {
    vi.useFakeTimers();
    apiRequest.mockImplementation(hangUntilAborted);

    const pending = fetchDownloadUrl(DEMO, "fuego");
    const outcome = expect(pending).rejects.toBeInstanceOf(PreviewTimeoutError);
    await vi.advanceTimersByTimeAsync(DELIVERY_TIMEOUT_MS);
    await outcome;
  });

  it("keeps the caller's own abort as an abort, not a timeout", async () => {
    apiRequest.mockImplementation(hangUntilAborted);
    const controller = new AbortController();

    const pending = fetchDownloadUrl(DEMO, "fuego", controller.signal);
    controller.abort();

    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  });
});

describe("startBrowserDownload", () => {
  it("clicks a link to the URL and removes it", () => {
    const clicked: Array<{ href: string; download: string; attached: boolean }> = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push({ href: this.href, download: this.download, attached: document.body.contains(this) });
    });

    startBrowserDownload(SIGNED.url, SIGNED.filename);

    expect(clicked).toEqual([{ href: SIGNED.url, download: SIGNED.filename, attached: true }]);
    expect(document.body.querySelector("a")).toBeNull();
  });
});
