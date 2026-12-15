/**
 * License helpers (S12): every read and activation is bounded by a timeout,
 * and only a 200 answer is a verdict. A non-OK status, a network failure or a
 * timeout rejects so the studio treats the license as unknown instead of
 * locking itself.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: { getSession: vi.fn(), signOut: vi.fn(), refreshSession: vi.fn() },
  }),
}));

import {
  ApiError,
  activateLicense,
  checkLicense,
  LICENSE_ACTIVATE_TIMEOUT_MS,
  LICENSE_CHECK_TIMEOUT_MS,
} from '@/adapters/api/client';

const API = 'http://localhost:8000/api';

function jsonResponse(status: number, body: unknown) {
  return { ok: status >= 200 && status < 300, status, json: async () => body };
}

/* A fetch that hangs until its signal aborts, like the browser's. */
function hangingFetch() {
  return vi.fn(
    (_input: unknown, init?: RequestInit) =>
      new Promise((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () =>
          reject(new DOMException('Aborted', 'AbortError')),
        );
      }),
  );
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('checkLicense', () => {
  it('returns the verdict of a 200 answer and sends a signal', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { licensed: false, message: 'x' }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(checkLicense()).resolves.toEqual({ licensed: false, message: 'x' });
    expect(String(fetchMock.mock.calls[0][0])).toBe(`${API}/license/status`);
    expect(fetchMock.mock.calls[0][1].signal).toBeInstanceOf(AbortSignal);
  });

  it('rejects a non-OK status instead of reporting licensed: false', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(502, {})));

    const result = checkLicense();

    await expect(result).rejects.toBeInstanceOf(ApiError);
    await expect(result).rejects.toMatchObject({ status: 502, hasDetail: false });
  });

  it('rejects a network failure as is', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));

    await expect(checkLicense()).rejects.toBeInstanceOf(TypeError);
  });

  describe('with fake timers', () => {
    beforeEach(() => vi.useFakeTimers());

    it('times out a slow read as ApiError status 0', async () => {
      vi.stubGlobal('fetch', hangingFetch());

      const assertion = expect(checkLicense()).rejects.toMatchObject({
        name: 'ApiError',
        status: 0,
        hasDetail: false,
      });
      await vi.advanceTimersByTimeAsync(LICENSE_CHECK_TIMEOUT_MS);
      await assertion;
    });

    it('settles in bounded time even if fetch ignores the signal', async () => {
      vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})));

      const assertion = expect(checkLicense({ timeoutMs: 500 })).rejects.toMatchObject({ status: 0 });
      await vi.advanceTimersByTimeAsync(500);
      await assertion;
    });

    it('does not time out before the deadline', async () => {
      vi.stubGlobal('fetch', hangingFetch());
      const settled = vi.fn();

      const result = checkLicense();
      result.then(settled, settled);
      await vi.advanceTimersByTimeAsync(LICENSE_CHECK_TIMEOUT_MS - 1);

      expect(settled).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1);
      await result.catch(() => {});
      expect(settled).toHaveBeenCalledTimes(1);
    });
  });

  it('an outer abort rejects as AbortError, not as a timeout', async () => {
    vi.stubGlobal('fetch', hangingFetch());
    const controller = new AbortController();

    const assertion = expect(checkLicense({ signal: controller.signal })).rejects.toMatchObject({
      name: 'AbortError',
    });
    controller.abort();
    await assertion;
  });
});

describe('activateLicense', () => {
  it('still throws the backend detail on a rejected key', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(403, { detail: 'Clave inválida' })));

    await expect(activateLicense('bad')).rejects.toThrow('Clave inválida');
  });

  it('posts the key with a signal', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { success: true, message: 'ok' }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(activateLicense('k-1')).resolves.toEqual({ success: true, message: 'ok' });
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toBe(`${API}/license/activate`);
    expect(init.method).toBe('POST');
    expect(init.body).toBe(JSON.stringify({ key: 'k-1' }));
    expect(init.signal).toBeInstanceOf(AbortSignal);
  });

  it('times out a stuck activation as ApiError status 0', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('fetch', hangingFetch());

    const assertion = expect(activateLicense('k-1')).rejects.toMatchObject({
      name: 'ApiError',
      status: 0,
    });
    await vi.advanceTimersByTimeAsync(LICENSE_ACTIVATE_TIMEOUT_MS);
    await assertion;
  });
});
