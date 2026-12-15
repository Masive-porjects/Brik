/**
 * useLicenseStatus (S12): the license read never blocks the studio. A slow
 * read only holds the "checking" screen for the grace window, a failed read
 * becomes `unavailable` and is retried with backoff, and only a 200 answer
 * with `licensed: false` locks.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";

const api = vi.hoisted(() => ({ checkLicense: vi.fn() }));
vi.mock("@/lib/api", () => api);

import {
  LICENSE_GRACE_MS,
  LICENSE_RETRY_BACKOFF_MS,
  licenseRetryDelay,
  useLicenseStatus,
} from "./useLicenseStatus";

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

const offline = () => Promise.reject(new TypeError("Failed to fetch"));

describe("licenseRetryDelay", () => {
  it("backs off and then repeats the last delay", () => {
    expect(licenseRetryDelay(1)).toBe(LICENSE_RETRY_BACKOFF_MS[0]);
    expect(licenseRetryDelay(2)).toBe(LICENSE_RETRY_BACKOFF_MS[1]);
    expect(licenseRetryDelay(LICENSE_RETRY_BACKOFF_MS.length)).toBe(
      LICENSE_RETRY_BACKOFF_MS[LICENSE_RETRY_BACKOFF_MS.length - 1],
    );
    expect(licenseRetryDelay(99)).toBe(LICENSE_RETRY_BACKOFF_MS[LICENSE_RETRY_BACKOFF_MS.length - 1]);
    for (let i = 1; i < LICENSE_RETRY_BACKOFF_MS.length; i++) {
      expect(LICENSE_RETRY_BACKOFF_MS[i]).toBeGreaterThan(LICENSE_RETRY_BACKOFF_MS[i - 1]);
    }
  });
});

describe("useLicenseStatus", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.resetAllMocks();
  });
  afterEach(() => vi.useRealTimers());

  it("a slow read stays checking, and the grace window expires", async () => {
    api.checkLicense.mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => useLicenseStatus());

    expect(result.current).toMatchObject({ status: "checking", graceExpired: false });
    await advance(LICENSE_GRACE_MS);

    expect(result.current).toMatchObject({ status: "checking", graceExpired: true });
    expect(api.checkLicense.mock.calls[0][0].signal).toBeInstanceOf(AbortSignal);
  });

  it("reports the verdicts of the backend", async () => {
    api.checkLicense.mockResolvedValueOnce({ licensed: true, message: "" });
    const licensed = renderHook(() => useLicenseStatus());
    await advance(0);
    expect(licensed.result.current.status).toBe("licensed");

    api.checkLicense.mockResolvedValueOnce({ licensed: false, message: "" });
    const locked = renderHook(() => useLicenseStatus());
    await advance(0);
    expect(locked.result.current.status).toBe("unlicensed");
  });

  it("a failed read is unavailable, not unlicensed", async () => {
    api.checkLicense.mockImplementation(offline);
    const { result } = renderHook(() => useLicenseStatus());
    await advance(0);

    expect(result.current.status).toBe("unavailable");
  });

  it("retries in the background with backoff until an answer arrives", async () => {
    api.checkLicense.mockImplementation(offline);
    const { result } = renderHook(() => useLicenseStatus());
    await advance(0);
    expect(api.checkLicense).toHaveBeenCalledTimes(1);

    await advance(LICENSE_RETRY_BACKOFF_MS[0] - 1);
    expect(api.checkLicense).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(api.checkLicense).toHaveBeenCalledTimes(2);

    // The second delay is longer than the first.
    await advance(LICENSE_RETRY_BACKOFF_MS[1] - 1);
    expect(api.checkLicense).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(api.checkLicense).toHaveBeenCalledTimes(3);
    expect(result.current.status).toBe("unavailable");

    // A late confirmed verdict still applies and stops the retries.
    api.checkLicense.mockResolvedValue({ licensed: false, message: "" });
    await advance(LICENSE_RETRY_BACKOFF_MS[2]);
    expect(result.current.status).toBe("unlicensed");
    await advance(LICENSE_RETRY_BACKOFF_MS[LICENSE_RETRY_BACKOFF_MS.length - 1] * 2);
    expect(api.checkLicense).toHaveBeenCalledTimes(4);
  });

  it("retry checks again now and restarts the backoff", async () => {
    api.checkLicense.mockImplementation(offline);
    const { result } = renderHook(() => useLicenseStatus());
    await advance(0);
    await advance(LICENSE_RETRY_BACKOFF_MS[0]);
    expect(api.checkLicense).toHaveBeenCalledTimes(2);

    act(() => result.current.retry());
    expect(result.current).toMatchObject({ status: "checking", graceExpired: true });
    expect(api.checkLicense).toHaveBeenCalledTimes(3);
    await advance(0);
    expect(result.current.status).toBe("unavailable");

    // Backoff restarted: the next retry comes after the first delay again.
    await advance(LICENSE_RETRY_BACKOFF_MS[0]);
    expect(api.checkLicense).toHaveBeenCalledTimes(4);
  });

  it("markLicensed unlocks and ignores a late answer", async () => {
    let answer: (value: { licensed: boolean; message: string }) => void = () => {};
    api.checkLicense.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    const { result } = renderHook(() => useLicenseStatus());

    act(() => result.current.markLicensed());
    expect(result.current.status).toBe("licensed");
    expect(api.checkLicense.mock.calls[0][0].signal.aborted).toBe(true);

    answer({ licensed: false, message: "" });
    await advance(0);
    expect(result.current.status).toBe("licensed");
  });

  it("stops checking when unmounted", async () => {
    api.checkLicense.mockImplementation(offline);
    const { unmount } = renderHook(() => useLicenseStatus());
    await advance(0);
    unmount();

    await advance(LICENSE_RETRY_BACKOFF_MS[LICENSE_RETRY_BACKOFF_MS.length - 1] * 3);
    expect(api.checkLicense).toHaveBeenCalledTimes(1);
  });
});
