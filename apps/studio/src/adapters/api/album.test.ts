import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  downloadAlbumZip,
  fetchPreviewAudio,
  getAlbumReport,
  negotiateAlbum,
  previewMix,
  processAlbum,
} from '@/adapters/api/album';

const { mockGetSession, mockRefreshSession, mockSignOut } = vi.hoisted(() => ({
  mockGetSession: vi.fn(),
  mockRefreshSession: vi.fn(),
  mockSignOut: vi.fn(),
}));

vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: {
      getSession: mockGetSession,
      refreshSession: mockRefreshSession,
      signOut: mockSignOut,
    },
  }),
}));

const API = 'http://localhost:8000/api';
const SID = 'session-123';
const LICENSE = 'license-123';
const TOKEN = 'album-user-token';

describe('album adapter strict auth', () => {
  beforeEach(() => {
    mockGetSession.mockReset().mockResolvedValue({
      data: { session: { access_token: TOKEN } },
    });
    mockRefreshSession.mockReset();
    mockSignOut.mockReset();
    sessionStorage.setItem('waveai_license_key', LICENSE);
  });

  afterEach(() => {
    sessionStorage.removeItem('waveai_license_key');
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  async function expectAuthHeaders(operation: () => Promise<unknown>, url: string) {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await operation();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe(url);
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({
      Authorization: `Bearer ${TOKEN}`,
      'X-License-Key': LICENSE,
    });
  }

  it('negotiateAlbum envía Bearer y licencia', async () => {
    await expectAuthHeaders(
      () => negotiateAlbum({ session_ids: [SID] }),
      `${API}/album/negotiate`,
    );
  });

  it('processAlbum envía Bearer y licencia', async () => {
    await expectAuthHeaders(
      () => processAlbum({ session_ids: [SID] }),
      `${API}/album/process`,
    );
  });

  it('previewMix envía Bearer y licencia', async () => {
    await expectAuthHeaders(() => previewMix(SID), `${API}/session/${SID}/mix/preview`);
  });

  it('fetchPreviewAudio envía Bearer y licencia', async () => {
    await expectAuthHeaders(
      () => fetchPreviewAudio(`/api/session/${SID}/mix/preview/audio`),
      `${API}/session/${SID}/mix/preview/audio`,
    );
  });

  it('downloadAlbumZip envía Bearer y licencia', async () => {
    await expectAuthHeaders(() => downloadAlbumZip('album-1'), `${API}/album/album-1/download`);
  });

  it('getAlbumReport envía Bearer y licencia', async () => {
    await expectAuthHeaders(() => getAlbumReport('album-1'), `${API}/album/album-1/report`);
  });
});
