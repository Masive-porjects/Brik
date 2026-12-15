import { describe, expect, it } from "vitest";

import { ApiError } from "@/adapters/api/client";
import { PreviewTimeoutError } from "./previewApi";
import { classifyPreviewError, nextWindowStart, previewErrorActions } from "./previewErrors";

describe("classifyPreviewError (S8)", () => {
  it("reads our own deadline and an aborted request as a timeout", () => {
    expect(classifyPreviewError(new PreviewTimeoutError())).toBe("timeout");
    expect(classifyPreviewError(new DOMException("aborted", "AbortError"))).toBe("timeout");
    expect(classifyPreviewError(new ApiError("gateway timeout", 504))).toBe("timeout");
  });

  it("reads an unreachable server as a network failure", () => {
    expect(classifyPreviewError(new TypeError("Failed to fetch"))).toBe("network");
    expect(classifyPreviewError(new ApiError("bad gateway", 502, false))).toBe("network");
    expect(classifyPreviewError(new ApiError("unavailable", 503, false))).toBe("network");
  });

  it("reads a 409 as a track still being analyzed", () => {
    expect(classifyPreviewError(new ApiError("The track is still being analyzed.", 409))).toBe("analyzing");
  });

  it("reads a 404 or a 410 as a lost session", () => {
    expect(classifyPreviewError(new ApiError("Session not found", 404))).toBe("sessionLost");
    expect(classifyPreviewError(new ApiError("Gone", 410))).toBe("sessionLost");
  });

  it("reads anything else as generic", () => {
    expect(classifyPreviewError(new ApiError("Unknown presets: x", 422))).toBe("generic");
    expect(classifyPreviewError(new Error("decode failed"))).toBe("generic");
    expect(classifyPreviewError("boom")).toBe("generic");
  });
});

describe("previewErrorActions (S8)", () => {
  it("offers a retry and another window when a slice failed", () => {
    for (const kind of ["timeout", "network", "generic"] as const) {
      expect(previewErrorActions(kind, "window", true)).toEqual(["retry", "anotherWindow"]);
    }
  });

  it("offers only a retry for the warm-up, or when the track has a single window", () => {
    expect(previewErrorActions("timeout", "warm", true)).toEqual(["retry"]);
    expect(previewErrorActions("analyzing", "warm", true)).toEqual(["retry"]);
    expect(previewErrorActions("network", "window", false)).toEqual(["retry"]);
  });

  it("offers nothing to retry once the session is gone", () => {
    expect(previewErrorActions("sessionLost", "warm", true)).toEqual([]);
    expect(previewErrorActions("sessionLost", "window", true)).toEqual([]);
  });
});

describe("nextWindowStart", () => {
  it("moves to the following window, then the last one, then back to the start", () => {
    expect(nextWindowStart(0, 170, 30)).toBe(30);
    expect(nextWindowStart(150, 170, 30)).toBe(170);
    expect(nextWindowStart(170, 170, 30)).toBe(0);
  });

  it("stays at 0 when the track has a single window", () => {
    expect(nextWindowStart(0, 0, 30)).toBe(0);
  });
});
