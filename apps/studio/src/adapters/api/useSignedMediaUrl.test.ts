/**
 * useSignedMediaUrl — players read a project's media from a short-lived signed
 * URL (Bloque 3B S2) and sign it again by themselves: before it expires, and
 * when the element fails (an expired URL answers 403), keeping the position.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';

const { getMediaUrlMock } = vi.hoisted(() => ({ getMediaUrlMock: vi.fn() }));
vi.mock('@/adapters/api/projects', () => ({ getMediaUrl: getMediaUrlMock }));

import { RESIGN_BACKOFF_MS, useSignedMediaUrl } from '@/adapters/api/useSignedMediaUrl';

const REQ = { projectId: 'p-1', kind: 'master' as const, presetId: 'fuego' };

function signedAs(...urls: string[]) {
  for (const url of urls) getMediaUrlMock.mockResolvedValueOnce({ url, expires_in: 900 });
}

function fakeAudio(currentTime: number, paused: boolean) {
  const el = document.createElement('audio');
  Object.defineProperty(el, 'currentTime', { value: currentTime, writable: true });
  Object.defineProperty(el, 'paused', { value: paused, writable: true });
  el.play = vi.fn(async () => undefined);
  return el;
}

describe('useSignedMediaUrl', () => {
  beforeEach(() => {
    getMediaUrlMock.mockReset();
  });
  afterEach(() => vi.useRealTimers());

  it('is idle without a request', () => {
    const { result } = renderHook(() => useSignedMediaUrl(null));
    expect(result.current.src).toBeNull();
    expect(result.current.loading).toBe(false);
    expect(getMediaUrlMock).not.toHaveBeenCalled();
  });

  it('signs the media of the project and hands the URL as is', async () => {
    signedAs('https://r2/a?sig=1');
    const { result } = renderHook(() => useSignedMediaUrl(REQ));
    await waitFor(() => expect(result.current.src).toBe('https://r2/a?sig=1'));
    expect(getMediaUrlMock).toHaveBeenCalledWith('p-1', {
      kind: 'master',
      presetId: 'fuego',
      source: undefined,
      assetId: undefined,
    });
  });

  it('signs again when the element fails and restores where it was playing', async () => {
    signedAs('https://r2/a?sig=1', 'https://r2/a?sig=2');
    const { result } = renderHook(() => useSignedMediaUrl(REQ));
    await waitFor(() => expect(result.current.src).toBe('https://r2/a?sig=1'));
    const audio = fakeAudio(42, false);
    act(() => result.current.audioRef(audio));

    act(() => result.current.onError());

    await waitFor(() => expect(result.current.src).toBe('https://r2/a?sig=2'));
    audio.currentTime = 0; // the element reloads from the new URL
    audio.dispatchEvent(new Event('loadedmetadata'));
    expect(audio.currentTime).toBe(42);
    expect(audio.play).toHaveBeenCalled();
  });

  it('gives up after two failed re-signs in a row', async () => {
    signedAs('https://r2/a?sig=1', 'https://r2/a?sig=2', 'https://r2/a?sig=3');
    const { result } = renderHook(() => useSignedMediaUrl(REQ));
    await waitFor(() => expect(result.current.src).toBe('https://r2/a?sig=1'));

    act(() => result.current.onError());
    await waitFor(() => expect(result.current.src).toBe('https://r2/a?sig=2'));
    act(() => result.current.onError());
    await waitFor(() => expect(result.current.src).toBe('https://r2/a?sig=3'));
    act(() => result.current.onError());

    await waitFor(() => expect(result.current.error).not.toBeNull());
    expect(result.current.src).toBeNull();
    expect(getMediaUrlMock).toHaveBeenCalledTimes(3);
  });

  it('signs again a minute before the URL expires', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    signedAs('https://r2/a?sig=1', 'https://r2/a?sig=2');
    const { result } = renderHook(() => useSignedMediaUrl(REQ));
    await waitFor(() => expect(result.current.src).toBe('https://r2/a?sig=1'));

    await act(async () => {
      vi.advanceTimersByTime(839_000);
    });
    expect(getMediaUrlMock).toHaveBeenCalledTimes(1);
    await act(async () => {
      vi.advanceTimersByTime(2_000);
    });

    await waitFor(() => expect(result.current.src).toBe('https://r2/a?sig=2'));
  });

  it.each([404, 409])(
    'treats a %i as final: one request, and element errors never re-sign it',
    async (status) => {
      getMediaUrlMock.mockRejectedValue(Object.assign(new Error('no media yet'), { status }));
      const { result } = renderHook(() =>
        useSignedMediaUrl({ projectId: 'p-1', kind: 'stem', stem: 'vocals' }),
      );
      await waitFor(() => expect(result.current.error).not.toBeNull());

      act(() => result.current.onError());
      act(() => result.current.onError());
      await new Promise((resolve) => setTimeout(resolve, RESIGN_BACKOFF_MS + 50));

      expect(getMediaUrlMock).toHaveBeenCalledTimes(1);
      expect(result.current.src).toBeNull();
    },
  );

  it('stops for good when a re-sign answers 409', async () => {
    signedAs('https://r2/a?sig=1');
    getMediaUrlMock.mockRejectedValue(Object.assign(new Error('gone'), { status: 409 }));
    const { result } = renderHook(() => useSignedMediaUrl(REQ));
    await waitFor(() => expect(result.current.src).toBe('https://r2/a?sig=1'));

    act(() => result.current.onError());
    await waitFor(() => expect(result.current.error).not.toBeNull());
    act(() => result.current.onError());
    await new Promise((resolve) => setTimeout(resolve, RESIGN_BACKOFF_MS + 50));

    expect(getMediaUrlMock).toHaveBeenCalledTimes(2);
  });

  it('waits before signing again after an element error', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: false });
    signedAs('https://r2/a?sig=1', 'https://r2/a?sig=2');
    const { result } = renderHook(() => useSignedMediaUrl(REQ));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(result.current.src).toBe('https://r2/a?sig=1');

    act(() => result.current.onError());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RESIGN_BACKOFF_MS - 1);
    });
    expect(getMediaUrlMock).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(getMediaUrlMock).toHaveBeenCalledTimes(2);
  });

  it('reports a failed signature as an error', async () => {
    getMediaUrlMock.mockRejectedValueOnce(Object.assign(new Error('nope'), { status: 404 }));
    const { result } = renderHook(() => useSignedMediaUrl(REQ));
    await waitFor(() => expect(result.current.error?.message).toBe('nope'));
    expect(result.current.src).toBeNull();
  });
});
