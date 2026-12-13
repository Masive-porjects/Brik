/**
 * Library master download (album-flow-and-download-gating S2): the backend
 * signs the URL after its admin gate; the browser never signs storage itself.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { deleteLibraryTrack, getLibraryMasterDownloadUrl } from './library';

const { mockGetSession } = vi.hoisted(() => ({ mockGetSession: vi.fn() }));
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: { getSession: mockGetSession, signOut: vi.fn(), refreshSession: vi.fn() },
  }),
}));

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

describe('library adapter', () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-admin' } } });
    fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('asks the backend to sign a master download by its storage path and file name', async () => {
    fetchMock.mockResolvedValueOnce(json({ url: 'https://sb.example/m?token=t', expires_in: 300 }));

    const signed = await getLibraryMasterDownloadUrl('u-1/t-1/master 1.wav', 'Mi canción.wav');

    expect(signed).toEqual({ url: 'https://sb.example/m?token=t', expires_in: 300 });
    const url = new URL(String(fetchMock.mock.calls[0][0]));
    expect(url.pathname).toBe('/api/library/masters/download');
    expect(url.searchParams.get('path')).toBe('u-1/t-1/master 1.wav');
    expect(url.searchParams.get('filename')).toBe('Mi canción.wav');
  });

  it('deletes a library track through the backend by its id', async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));

    await deleteLibraryTrack('t-1');

    const url = new URL(String(fetchMock.mock.calls[0][0]));
    expect(url.pathname).toBe('/api/library/tracks/t-1');
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe('DELETE');
  });
});
