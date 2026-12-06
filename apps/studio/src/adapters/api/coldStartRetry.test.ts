/**
 * Cold-start retry (Bloque 4A backlog P1): right after the DSP container
 * starts, one request can fail with 500 "Container suddenly disconnected,
 * try again" (or 503 while it provisions). A GET is retried ONCE after ~1 s;
 * anything else (POST, PUT, ...) is never retried automatically.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { COLD_START_RETRY_DELAY_MS, fetchWithColdStartRetry } from "./coldStartRetry";

const URL_ = "https://api.test/api/projects";

function res(status: number): Response {
  return new Response(status === 204 ? null : "{}", { status });
}

describe("fetchWithColdStartRetry", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it.each([500, 503])("retries a GET once after ~1 s when it fails with %i", async (status) => {
    const fetchMock = vi.fn().mockResolvedValueOnce(res(status)).mockResolvedValueOnce(res(200));
    vi.stubGlobal("fetch", fetchMock);

    const pending = fetchWithColdStartRetry(URL_, { headers: { Authorization: "Bearer t" } });
    await vi.advanceTimersByTimeAsync(COLD_START_RETRY_DELAY_MS - 1);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);

    const response = await pending;
    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1]).toEqual(fetchMock.mock.calls[0]);
  });

  it("retries only once: a second failure is returned as is", async () => {
    const fetchMock = vi.fn().mockResolvedValue(res(500));
    vi.stubGlobal("fetch", fetchMock);

    const pending = fetchWithColdStartRetry(URL_);
    await vi.advanceTimersByTimeAsync(COLD_START_RETRY_DELAY_MS);

    expect((await pending).status).toBe(500);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it.each(["POST", "PUT", "PATCH", "DELETE"])("never retries a %s", async (method) => {
    const fetchMock = vi.fn().mockResolvedValue(res(500));
    vi.stubGlobal("fetch", fetchMock);

    const response = await fetchWithColdStartRetry(URL_, { method });

    expect(response.status).toBe(500);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it.each([200, 400, 404, 409, 502])("does not retry a GET answered %i", async (status) => {
    const fetchMock = vi.fn().mockResolvedValue(res(status));
    vi.stubGlobal("fetch", fetchMock);

    const response = await fetchWithColdStartRetry(URL_);

    expect(response.status).toBe(status);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
