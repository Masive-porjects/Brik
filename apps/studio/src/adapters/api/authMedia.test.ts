import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  fetchAuthorizedObjectUrl,
  mediaFetch,
  resolveMediaUrl,
  revokeObjectUrl,
} from '@/adapters/api/authMedia';
import { API_BASE } from '@/adapters/api/config';
import { bumpMediaIdentityEpoch } from '@/adapters/api/mediaSession';
import { ApiError } from '@/adapters/api/client';

const { mockGetSession } = vi.hoisted(() => ({ mockGetSession: vi.fn() }));
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: { getSession: mockGetSession, refreshSession: vi.fn(), signOut: vi.fn() },
  }),
}));

const URL_IN = 'http://localhost:8000/api/session/s1/audio/original';

const okMedia = () => ({ ok: true, status: 200, blob: async () => new Blob(['a']) });

describe('authorized media loading', () => {
  beforeEach(() => {
    mockGetSession.mockReset();
    URL.createObjectURL = vi.fn(() => 'blob:local/1') as unknown as typeof URL.createObjectURL;
    URL.revokeObjectURL = vi.fn() as unknown as typeof URL.revokeObjectURL;
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('fetchAuthorizedObjectUrl sends the Bearer and returns a blob URL without the token', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-media' } } });
    const fetchMock = vi.fn().mockResolvedValue(okMedia());
    vi.stubGlobal('fetch', fetchMock);
    const out = await fetchAuthorizedObjectUrl(URL_IN);
    expect(out).toBe('blob:local/1');
    expect(fetchMock.mock.calls[0][0]).toBe(URL_IN);
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe('Bearer tok-media');
    expect(out).not.toContain('tok-media');
  });

  it('fetchAuthorizedObjectUrl throws ApiError on a non-OK response (foreign session 404)', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-media' } } });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404 }));
    await expect(fetchAuthorizedObjectUrl(URL_IN)).rejects.toBeInstanceOf(ApiError);
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it('resolveMediaUrl returns an object URL fetched with the Bearer when signed in', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-media' } } });
    const fetchMock = vi.fn().mockResolvedValue(okMedia());
    vi.stubGlobal('fetch', fetchMock);
    await expect(resolveMediaUrl(URL_IN)).resolves.toBe('blob:local/1');
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe('Bearer tok-media');
  });

  it('resolveMediaUrl keeps the bare URL and fetches nothing for an anonymous user', async () => {
    mockGetSession.mockResolvedValue({ data: { session: null } });
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await expect(resolveMediaUrl(URL_IN)).resolves.toBe(URL_IN);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it('discards the blob when the identity changes while the fetch is in flight', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-media' } } });
    const fetchMock = vi.fn().mockImplementation(async () => {
      // The signed-in user changes before this response is published.
      bumpMediaIdentityEpoch();
      return okMedia();
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchAuthorizedObjectUrl(URL_IN)).rejects.toBeInstanceOf(ApiError);
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it('revokeObjectUrl only revokes blob: URLs', () => {
    revokeObjectUrl('blob:local/1');
    revokeObjectUrl('http://x/y');
    revokeObjectUrl(null);
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(1);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:local/1');
  });
});

/**
 * The bearer token is only for the API host. Presigned storage links and any
 * other domain must be fetched (or handed to the DOM) without it.
 */
describe('third-party media never receives the Authorization header', () => {
  const PRESIGNED = 'https://bucket.r2.cloudflarestorage.com/mix.wav?X-Amz-Signature=abc';
  const OTHER_DOMAIN = 'https://cdn.example.org/track.wav';
  const API_LOOKALIKE = `${new URL(API_BASE).origin}.evil.example/api/session/s1/audio/original`;

  beforeEach(() => {
    mockGetSession.mockReset();
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-secret' } } });
    URL.createObjectURL = vi.fn(() => 'blob:local/1') as unknown as typeof URL.createObjectURL;
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const sentHeaders = (fetchMock: ReturnType<typeof vi.fn>) =>
    fetchMock.mock.calls.map(([, init]) => JSON.stringify((init as RequestInit | undefined)?.headers ?? {}));

  it.each([PRESIGNED, OTHER_DOMAIN, API_LOOKALIKE])(
    'mediaFetch(%s) sends no Authorization header while signed in',
    async (url) => {
      const fetchMock = vi.fn().mockResolvedValue(okMedia());
      vi.stubGlobal('fetch', fetchMock);
      await mediaFetch(url);
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(fetchMock.mock.calls[0][0]).toBe(url);
      for (const headers of sentHeaders(fetchMock)) {
        expect(headers).not.toContain('Authorization');
        expect(headers).not.toContain('tok-secret');
      }
    },
  );

  it.each([PRESIGNED, OTHER_DOMAIN, API_LOOKALIKE])(
    'resolveMediaUrl(%s) returns the URL untouched and fetches nothing while signed in',
    async (url) => {
      const fetchMock = vi.fn().mockResolvedValue(okMedia());
      vi.stubGlobal('fetch', fetchMock);
      await expect(resolveMediaUrl(url)).resolves.toBe(url);
      expect(fetchMock).not.toHaveBeenCalled();
    },
  );

  it('mediaFetch sends the bearer to the API host', async () => {
    const fetchMock = vi.fn().mockResolvedValue(okMedia());
    vi.stubGlobal('fetch', fetchMock);
    await mediaFetch(`${API_BASE}/session/s1/audio/original`);
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe('Bearer tok-secret');
  });
});
