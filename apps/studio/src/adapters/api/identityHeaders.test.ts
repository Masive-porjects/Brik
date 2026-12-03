/**
 * Routes that need an identity (SongStarter) must never fall back to an
 * anonymous request because reading the session failed. A failed
 * `getSession()` is "identity unknown", not "signed out": the call is refused
 * with a visible 401 instead of creating an anonymous demo session. A session
 * that is verifiably absent still goes out anonymously.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const { mockGetSession } = vi.hoisted(() => ({ mockGetSession: vi.fn() }));
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: { getSession: mockGetSession, refreshSession: vi.fn(), signOut: vi.fn() },
  }),
}));

import { ApiError, createSession, listBeats } from '@/adapters/api/client';

const created = () => ({ ok: true, status: 200, json: async () => ({ session_id: 's1' }) });

describe('identity-required calls never degrade to anonymous', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockGetSession.mockReset();
    fetchMock = vi.fn().mockResolvedValue(created());
    vi.stubGlobal('fetch', fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('createSession refuses with a 401 when getSession throws', async () => {
    mockGetSession.mockRejectedValue(new Error('storage unavailable'));

    const call = createSession();

    await expect(call).rejects.toBeInstanceOf(ApiError);
    await expect(call).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('createSession refuses with a 401 when getSession reports an error', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: null },
      error: { name: 'AuthSessionMissingError', message: 'refresh failed' },
    });

    await expect(createSession()).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('createSession sends the bearer when signed in', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-a' } },
      error: null,
    });

    await expect(createSession()).resolves.toEqual({ session_id: 's1' });
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe('Bearer tok-a');
  });

  it('createSession stays anonymous only when no session verifiably exists', async () => {
    mockGetSession.mockResolvedValue({ data: { session: null }, error: null });

    await expect(createSession()).resolves.toEqual({ session_id: 's1' });
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBeUndefined();
  });

  it('other SongStarter calls refuse the same way', async () => {
    mockGetSession.mockRejectedValue(new Error('storage unavailable'));

    await expect(listBeats()).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
