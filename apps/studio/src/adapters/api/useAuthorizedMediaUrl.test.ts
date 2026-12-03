import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { API_BASE } from '@/adapters/api/config';

const { resolveMock, revokeMock } = vi.hoisted(() => ({
  resolveMock: vi.fn(),
  revokeMock: vi.fn(),
}));
vi.mock('@/adapters/api/authMedia', () => ({
  resolveMediaUrl: resolveMock,
  revokeObjectUrl: revokeMock,
}));

import { needsAuthorizedFetch, useAuthorizedMediaUrl } from '@/adapters/api/useAuthorizedMediaUrl';
import { bumpMediaIdentityEpoch } from '@/adapters/api/mediaSession';

const A = `${API_BASE}/session/s1/audio/original`;
const B = `${API_BASE}/session/s1/audio/mastered`;

describe('useAuthorizedMediaUrl', () => {
  beforeEach(() => {
    resolveMock.mockReset();
    revokeMock.mockReset();
  });

  it('returns null src without fetching for a null url', () => {
    const { result } = renderHook(() => useAuthorizedMediaUrl(null));
    expect(result.current).toEqual({ src: null, loading: false, error: null });
    expect(resolveMock).not.toHaveBeenCalled();
  });

  it('exposes the resolved object URL, never the bare backend URL, when signed in', async () => {
    resolveMock.mockResolvedValue('blob:local/a');
    const { result } = renderHook(() => useAuthorizedMediaUrl(A));
    expect(result.current.loading).toBe(true);
    expect(result.current.src).toBeNull();
    await waitFor(() => expect(result.current.src).toBe('blob:local/a'));
    expect(result.current.loading).toBe(false);
    expect(resolveMock).toHaveBeenCalledWith(A, expect.objectContaining({ signal: expect.any(AbortSignal) }));
  });

  it('exposes the bare URL when the resolver keeps it (anonymous user)', async () => {
    resolveMock.mockResolvedValue(A);
    const { result, unmount } = renderHook(() => useAuthorizedMediaUrl(A));
    await waitFor(() => expect(result.current.src).toBe(A));
    unmount();
    // revokeObjectUrl ignores non-blob URLs; the hook may call it safely.
    revokeMock.mock.calls.forEach(([u]) => expect(u === A || u === null).toBe(true));
  });

  it('revokes the previous object URL on change and on unmount', async () => {
    resolveMock.mockImplementation(async (u: string) => (u === A ? 'blob:a' : 'blob:b'));
    const { result, rerender, unmount } = renderHook(({ u }) => useAuthorizedMediaUrl(u), {
      initialProps: { u: A },
    });
    await waitFor(() => expect(result.current.src).toBe('blob:a'));
    rerender({ u: B });
    expect(revokeMock).toHaveBeenCalledWith('blob:a');
    await waitFor(() => expect(result.current.src).toBe('blob:b'));
    unmount();
    expect(revokeMock).toHaveBeenCalledWith('blob:b');
  });

  it('never re-exposes a revoked object URL when switching back (A -> B -> A)', async () => {
    let calls = 0;
    resolveMock.mockImplementation((u: string) => {
      if (u === B) return new Promise<string>(() => {});
      calls += 1;
      return Promise.resolve(`blob:a${calls}`);
    });
    const { result, rerender } = renderHook(({ u }) => useAuthorizedMediaUrl(u), {
      initialProps: { u: A },
    });
    await waitFor(() => expect(result.current.src).toBe('blob:a1'));
    rerender({ u: B });
    expect(revokeMock).toHaveBeenCalledWith('blob:a1');
    rerender({ u: A });
    expect(result.current.src).not.toBe('blob:a1');
    await waitFor(() => expect(result.current.src).toBe('blob:a2'));
  });

  it('ignores and revokes a stale response', async () => {
    let resolveA: (v: string) => void = () => {};
    resolveMock.mockImplementation((u: string) =>
      u === A ? new Promise<string>((r) => { resolveA = r; }) : Promise.resolve('blob:b'),
    );
    const { result, rerender } = renderHook(({ u }) => useAuthorizedMediaUrl(u), {
      initialProps: { u: A },
    });
    rerender({ u: B });
    await waitFor(() => expect(result.current.src).toBe('blob:b'));
    resolveA('blob:stale');
    await waitFor(() => expect(revokeMock).toHaveBeenCalledWith('blob:stale'));
    expect(result.current.src).toBe('blob:b');
  });

  it('reports errors with null src', async () => {
    resolveMock.mockRejectedValue(new Error('Media fetch failed: 404'));
    const { result } = renderHook(() => useAuthorizedMediaUrl(A));
    await waitFor(() => expect(result.current.error?.message).toBe('Media fetch failed: 404'));
    expect(result.current.src).toBeNull();
    expect(result.current.loading).toBe(false);
  });

  it('never serves a published blob after an identity switch', async () => {
    resolveMock.mockResolvedValue('blob:previous-user');
    const { result } = renderHook(() => useAuthorizedMediaUrl(A));
    await waitFor(() => expect(result.current.src).toBe('blob:previous-user'));

    resolveMock.mockResolvedValue('blob:current-user');
    await act(async () => {
      bumpMediaIdentityEpoch();
    });

    // The previous identity's object URL must not survive the switch, not even
    // for the render between the epoch bump and the re-resolution.
    expect(result.current.src).not.toBe('blob:previous-user');
    await waitFor(() => expect(result.current.src).toBe('blob:current-user'));
    expect(revokeMock).toHaveBeenCalledWith('blob:previous-user');
  });

  it('passes non-backend urls through without resolving', () => {
    const { result } = renderHook(() => useAuthorizedMediaUrl('blob:already-local'));
    expect(result.current.src).toBe('blob:already-local');
    expect(resolveMock).not.toHaveBeenCalled();
  });
});

describe('needsAuthorizedFetch', () => {
  it('matches backend API URLs only', () => {
    expect(needsAuthorizedFetch(`${API_BASE}/session/s1/audio/original`)).toBe(true);
  });

  it('rejects a hostile host that merely starts with the API base string', () => {
    const api = new URL(API_BASE, 'http://localhost/');
    const hostile = `${api.protocol}//${api.host}.evil.example${api.pathname}/session/s1/audio/original`;
    expect(needsAuthorizedFetch(hostile)).toBe(false);
  });

  it('rejects presigned storage and blob URLs', () => {
    expect(needsAuthorizedFetch('https://bucket.r2.example/x.wav?sig=1')).toBe(false);
    expect(needsAuthorizedFetch('blob:already-local')).toBe(false);
  });
});
