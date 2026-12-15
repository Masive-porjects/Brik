import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/adapters/api/client", () => ({ apiRequest: (...a: unknown[]) => apiRequest(...a) }));
vi.mock("@/adapters/api/config", () => ({ API_BASE: "https://api.test/api" }));

import { DEFAULT_PARAMS } from "@/lib/api";
import { fetchPreview, warmPreviews } from "./previewApi";

beforeEach(() => apiRequest.mockReset());

describe("fetchPreview", () => {
  it("asks for the window of a preset master and reports the window served", async () => {
    const bytes = new Uint8Array([1, 2, 3]).buffer;
    apiRequest.mockResolvedValue(
      new Response(bytes, {
        headers: { "X-Preview-Start": "30.000", "X-Preview-Duration": "30.000" },
      }),
    );

    const preview = await fetchPreview("sid", "mastered", "fuego", 42.5);

    expect(apiRequest).toHaveBeenCalledWith(
      "https://api.test/api/session/sid/preview/mastered?start=42.5&duration=30&preset_id=fuego",
      expect.objectContaining({ signal: undefined }),
    );
    expect(preview.start).toBe(30);
    expect(preview.duration).toBe(30);
    expect(new Uint8Array(preview.audio)).toEqual(new Uint8Array([1, 2, 3]));
  });

  it("asks for the original without a preset", async () => {
    apiRequest.mockResolvedValue(new Response(new ArrayBuffer(0)));

    const preview = await fetchPreview("sid", "original", null, 0);

    expect(apiRequest.mock.calls[0][0]).toBe(
      "https://api.test/api/session/sid/preview/original?start=0&duration=30",
    );
    expect(preview.start).toBe(0);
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

    const answer = await warmPreviews("sid", items);

    expect(apiRequest).toHaveBeenCalledWith("https://api.test/api/session/sid/preview/warm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
    });
    expect(answer).toEqual({ queued: ["cinta"], ready: ["fuego"] });
  });
});
