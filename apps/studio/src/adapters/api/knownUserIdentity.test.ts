/**
 * A signed-in user (known to the auth store) is never sent anonymously
 * (Bloque 2 U6, review #2 finding 5).
 *
 * When the browser knows a user is signed in and `getSession()` fails, reports
 * an error, or returns `{ session: null, error: null }` (corrupt or lost
 * storage), the call is refused with a visible `ApiError(401)` before any
 * request is sent. Going out without the bearer would turn the user's own
 * session into a 404 and prompt a re-upload that leaves the original session
 * orphaned. With no known user (guest, local dev) the anonymous path is
 * unchanged.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { mockGetSession } = vi.hoisted(() => ({ mockGetSession: vi.fn() }));
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: { getSession: mockGetSession, refreshSession: vi.fn(), signOut: vi.fn() },
  }),
}));

import { ApiError, authHeaders, identityHeaders, processAudio } from '@/adapters/api/client';
import { setKnownUserId } from '@/adapters/api/knownUser';

const USER = 'user-a';
const noSession = { data: { session: null }, error: null };
const withToken = { data: { session: { access_token: 'tok-a' } }, error: null };

describe('a known user never degrades to anonymous', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockGetSession.mockReset();
    fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
  });
  afterEach(() => {
    setKnownUserId(null);
    vi.unstubAllGlobals();
  });

  it.each([
    ['getSession throws', () => mockGetSession.mockRejectedValue(new Error('storage'))],
    ['getSession reports an error', () =>
      mockGetSession.mockResolvedValue({ data: { session: null }, error: new Error('x') })],
    ['the stored session is gone', () => mockGetSession.mockResolvedValue(noSession)],
  ])('authHeaders refuses with a 401 when %s', async (_label, arrange) => {
    setKnownUserId(USER);
    arrange();

    await expect(authHeaders()).rejects.toMatchObject({ status: 401 });
  });

  it('identityHeaders refuses a lost session for a known user', async () => {
    setKnownUserId(USER);
    mockGetSession.mockResolvedValue(noSession);

    await expect(identityHeaders()).rejects.toBeInstanceOf(ApiError);
  });

  it('a known user with a session still gets the bearer', async () => {
    setKnownUserId(USER);
    mockGetSession.mockResolvedValue(withToken);

    await expect(authHeaders()).resolves.toMatchObject({ Authorization: 'Bearer tok-a' });
  });

  it('a guest keeps the anonymous path (previous behaviour)', async () => {
    setKnownUserId(null);
    mockGetSession.mockRejectedValue(new Error('storage'));
    await expect(authHeaders()).resolves.not.toHaveProperty('Authorization');

    mockGetSession.mockResolvedValue(noSession);
    await expect(identityHeaders()).resolves.not.toHaveProperty('Authorization');
  });

  it('processAudio sends nothing and asks for no re-upload when identity is lost', async () => {
    setKnownUserId(USER);
    mockGetSession.mockResolvedValue(noSession);

    const call = processAudio('s-1', {} as never);

    await expect(call).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('a genuine 404 on /process asks for a new upload in neutral Spanish', async () => {
    setKnownUserId(USER);
    mockGetSession.mockResolvedValue(withToken);
    fetchMock.mockResolvedValue({ ok: false, status: 404, json: async () => ({}) });

    const error = await processAudio('s-1', {} as never).catch((e: Error) => e);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const sent = fetchMock.mock.calls[0][1] as RequestInit;
    expect((sent.headers as Record<string, string>).Authorization).toBe('Bearer tok-a');
    expect((error as Error).message).not.toMatch(/Reintentá/);
    expect((error as Error).message).toMatch(/Vuelve a subir/);
  });
});
