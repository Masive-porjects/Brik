/**
 * album — session ownership (Bloque 3B, T12).
 *
 * The backend answers `/album/*` only for sessions owned by the caller,
 * identified by the Supabase JWT bearer. Every album request must send
 * `Authorization: Bearer <token>` when signed in, and no Authorization at all
 * for an anonymous caller (guest/demo sessions keep working), exactly like
 * the other session routes in `client.ts`.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { negotiateAlbum, processAlbum } from '@/adapters/api/album';

const { mockGetSession, mockRefreshSession, mockSignOut } = vi.hoisted(() => ({
  mockGetSession: vi.fn(),
  mockRefreshSession: vi.fn(),
  mockSignOut: vi.fn(),
}));
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: { getSession: mockGetSession, signOut: mockSignOut, refreshSession: mockRefreshSession },
  }),
}));

const API = 'http://localhost:8000/api';
const SIDS = ['session-a', 'session-b'];

type Call = { name: string; url: string; run: () => Promise<unknown> };
const calls: Call[] = [
  { name: 'negotiateAlbum', url: `${API}/album/negotiate`, run: () => negotiateAlbum({ session_ids: SIDS }) },
  { name: 'processAlbum', url: `${API}/album/process`, run: () => processAlbum({ session_ids: SIDS }) },
];

describe('album routes — Supabase bearer (ownership)', () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    mockGetSession.mockReset();
    mockRefreshSession.mockReset();
    mockSignOut.mockReset();
    fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    sessionStorage.removeItem('waveai_license_key');
  });

  const initOf = (index = 0): RequestInit =>
    (fetchMock.mock.calls[index][1] as RequestInit | undefined) ?? {};
  const headersOf = (index = 0): Record<string, string> =>
    (initOf(index).headers ?? {}) as Record<string, string>;
  const urlOf = (index = 0): string => String(fetchMock.mock.calls[index][0]);

  it.each(calls)('$name sends Authorization: Bearer when signed in', async ({ url, run }) => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-owner' } } });
    await run();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(urlOf()).toBe(url);
    expect(initOf().method).toBe('POST');
    expect(headersOf().Authorization).toBe('Bearer tok-owner');
  });

  it.each(calls)('$name sends no Authorization for an anonymous caller', async ({ url, run }) => {
    mockGetSession.mockResolvedValue({ data: { session: null } });
    await run();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(urlOf()).toBe(url);
    expect(headersOf().Authorization).toBeUndefined();
  });

  it.each(calls)('$name keeps the JSON body and license header next to the bearer', async ({ run }) => {
    sessionStorage.setItem('waveai_license_key', 'LIC-1');
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-owner' } } });
    await run();
    expect(headersOf()).toMatchObject({
      'Content-Type': 'application/json',
      'X-License-Key': 'LIC-1',
      Authorization: 'Bearer tok-owner',
    });
    expect(JSON.parse(String(initOf().body))).toMatchObject({ session_ids: SIDS });
  });

  it.each(calls)('$name surfaces a foreign or missing session (404) as its error detail', async ({ run }) => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-other' } } });
    fetchMock.mockResolvedValue(new Response('{"detail":"Session not found"}', { status: 404 }));
    await expect(run()).rejects.toThrow('Session not found');
  });
});
