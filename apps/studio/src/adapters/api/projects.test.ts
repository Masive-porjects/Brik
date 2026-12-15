/**
 * projects — the Studio works by project and asset id (Bloque 3B, S1).
 *
 * Every call goes to `/api/projects/{id}/...` with the Supabase bearer; none
 * names a DSP session, a track id or a storage key. The upload PUTs straight
 * to the signed storage URL without the bearer.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import {
  chooseMaster,
  getMediaUrl,
  getProjectDsp,
  loadProjectMasterIntent,
  openProject,
  saveProjectMasterIntent,
  processProject,
  uploadOriginalToProject,
  addOriginalToProject,
  negotiateProjectAlbum,
  processProjectAlbum,
  downloadProjectAlbumTrack,
  getAlbumTrackMediaUrl,
  uploadProjectReference,
} from '@/adapters/api/projects';
import { uploadReferenceFile } from '@/adapters/api/client';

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
const PID = 'p-1';
const PUT_URL = 'https://r2.example/put?sig=x';

/** jsdom's File has no `arrayBuffer`; the browser's does. */
const wav = (bytes: number[], name = 'toma.wav') =>
  Object.assign(new File([new Uint8Array(bytes)], name, { type: 'audio/wav' }), {
    arrayBuffer: async () => new Uint8Array(bytes).buffer,
  });

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

describe('projects adapter', () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-owner' } } });
    fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  const urlOf = (i: number) => String(fetchMock.mock.calls[i][0]);
  const initOf = (i: number) => (fetchMock.mock.calls[i][1] as RequestInit | undefined) ?? {};
  const authOf = (i: number) => {
    const headers = initOf(i).headers;
    if (headers instanceof Headers) return headers.get('Authorization');
    return (headers as Record<string, string> | undefined)?.Authorization ?? null;
  };
  const allUrls = () => fetchMock.mock.calls.map((c) => String(c[0])).join(' ');

  it('uploads an original: create, presign, PUT without bearer, confirm with media_hash', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ id: PID, user_id: 'u', name: 'toma', bpm: null, musical_key: null, created_at: null, updated_at: null }, 201))
      .mockResolvedValueOnce(json({ asset_id: 'a-1', project_id: PID, put_url: PUT_URL, content_type: 'audio/wav', expires_in: 900 }, 201))
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(json({ id: 'a-1', project_id: PID, user_id: 'u', kind: 'original' }));
    const out = await uploadOriginalToProject(wav([1, 2, 3]), {
      meta: { duration: 12.5, sampleRate: 44100, channels: 2, format: 'wav' },
    });

    expect(out).toEqual({ projectId: PID, assetId: 'a-1' });
    expect(urlOf(0)).toBe(`${API}/projects`);
    expect(JSON.parse(String(initOf(0).body))).toEqual({ name: 'toma' });
    expect(urlOf(1)).toBe(`${API}/projects/${PID}/assets/presign`);
    expect(urlOf(2)).toBe(PUT_URL);
    expect(initOf(2).method).toBe('PUT');
    expect(authOf(2)).toBeNull();
    expect(urlOf(3)).toBe(`${API}/projects/${PID}/assets/a-1`);
    const confirm = JSON.parse(String(initOf(3).body));
    expect(confirm).toMatchObject({ size_bytes: 3, duration_seconds: 12.5, sample_rate: 44100, channels: 2, format: 'wav' });
    expect(confirm.media_hash).toMatch(/^[0-9a-f]{64}$/);
    for (const i of [0, 1, 3]) expect(authOf(i)).toBe('Bearer tok-owner');
  });

  it('adds an original to an existing project without creating one', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ asset_id: 'a-2', project_id: PID, put_url: PUT_URL, content_type: 'audio/wav', expires_in: 900 }, 201))
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(json({ id: 'a-2', project_id: PID, user_id: 'u', kind: 'original' }));

    const out = await addOriginalToProject(PID, wav([1, 2], 'pista2.wav'));

    expect(out).toEqual({ projectId: PID, assetId: 'a-2' });
    expect(urlOf(0)).toBe(`${API}/projects/${PID}/assets/presign`);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('masters an album by asset ids and downloads each track by asset', async () => {
    const tracks = [{ asset_id: 'a-1' }, { asset_id: 'a-2' }];
    fetchMock
      .mockResolvedValueOnce(json({ target_base_lufs_db: -14, lra_median_lu: 6, tracks }))
      .mockResolvedValueOnce(json({ target_base_lufs_db: -14, lra_median_lu: 6, tracks }))
      .mockResolvedValueOnce(new Response('RIFF', { status: 200 }));

    const negotiated = await negotiateProjectAlbum(PID, { assetIds: ['a-1', 'a-2'], targetLufsDb: -12 });
    await processProjectAlbum(PID, { assetIds: ['a-1', 'a-2'] });
    const blob = await downloadProjectAlbumTrack(PID, 'a-2', 'wav');

    expect(negotiated.tracks.map((t) => t.asset_id)).toEqual(['a-1', 'a-2']);
    expect(urlOf(0)).toBe(`${API}/projects/${PID}/album/negotiate`);
    expect(JSON.parse(String(initOf(0).body))).toEqual({ asset_ids: ['a-1', 'a-2'], target_lufs_db: -12 });
    expect(urlOf(1)).toBe(`${API}/projects/${PID}/album/process`);
    expect(JSON.parse(String(initOf(1).body))).toEqual({ asset_ids: ['a-1', 'a-2'] });
    expect(urlOf(2)).toBe(`${API}/projects/${PID}/album/download/a-2/wav`);
    expect(blob.size).toBe(4);
    for (const i of [0, 1, 2]) expect(authOf(i)).toBe('Bearer tok-owner');
    expect(allUrls()).not.toMatch(/session/);
  });

  it('a failed PUT stops before confirming', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ id: PID, user_id: 'u', name: 'x' }, 201))
      .mockResolvedValueOnce(json({ asset_id: 'a-1', project_id: PID, put_url: PUT_URL, content_type: 'audio/wav', expires_in: 900 }, 201))
      .mockResolvedValueOnce(new Response(null, { status: 403 }));

    await expect(uploadOriginalToProject(wav([1], 'x.wav'))).rejects.toMatchObject({ status: 403 });
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('opens, reads, masters and chooses by project only', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ project_id: PID, asset_id: 'a-1', status: 'analyzing', reused: false }, 201))
      .mockResolvedValueOnce(json({ project_id: PID, preset_masters: {} }))
      .mockResolvedValueOnce(json({ project_id: PID }))
      .mockResolvedValueOnce(json({ id: 'm-1', kind: 'master' }));

    await openProject(PID, 'a-1');
    await getProjectDsp(PID);
    await processProject(PID, { target_lufs_db: -14 }, { presetId: 'fuego', source: 'mix' });
    await chooseMaster(PID, 'fuego', 'mix');

    expect(urlOf(0)).toBe(`${API}/projects/${PID}/session`);
    expect(JSON.parse(String(initOf(0).body))).toEqual({ asset_id: 'a-1' });
    expect(urlOf(1)).toBe(`${API}/projects/${PID}/dsp`);
    expect(urlOf(2)).toBe(`${API}/projects/${PID}/dsp/process?preset_id=fuego&source=mix`);
    expect(urlOf(3)).toBe(`${API}/projects/${PID}/masters`);
    expect(JSON.parse(String(initOf(3).body))).toEqual({ preset_id: 'fuego', source: 'mix' });
    expect(allUrls()).not.toMatch(/session_id|track_id|r2_key/);
  });

  it('getProjectDsp is null when no session is open (409)', async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: { code: 'session_not_open' } }, 409));
    await expect(getProjectDsp(PID)).resolves.toBeNull();
  });

  it('getMediaUrl asks by asset or kind and returns the signed URL', async () => {
    fetchMock.mockResolvedValueOnce(json({ url: 'https://r2.example/get', expires_in: 900 }));
    const media = await getMediaUrl(PID, { kind: 'master', presetId: 'fuego', source: 'original' });
    expect(media).toEqual({ url: 'https://r2.example/get', expires_in: 900 });
    expect(urlOf(0)).toBe(`${API}/projects/${PID}/media?kind=master&preset_id=fuego&source=original`);
  });

  it('getMediaUrl downloads from the admin-only route and plays from /media', async () => {
    fetchMock.mockImplementation(async () => json({ url: 'https://r2.example/get', expires_in: 900 }));
    await getMediaUrl(PID, { kind: 'stem', stem: 'vocals', download: true });
    await getMediaUrl(PID, { kind: 'stem', stem: 'vocals', download: false });
    expect(urlOf(0)).toBe(`${API}/projects/${PID}/media/download?kind=stem&stem=vocals`);
    expect(urlOf(1)).toBe(`${API}/projects/${PID}/media?kind=stem&stem=vocals`);
  });

  it('getAlbumTrackMediaUrl signs the playback URL of one album track by asset id', async () => {
    fetchMock.mockResolvedValueOnce(json({ url: 'https://r2.example/album', expires_in: 600 }));
    const media = await getAlbumTrackMediaUrl(PID, 'a 1');
    expect(media).toEqual({ url: 'https://r2.example/album', expires_in: 600 });
    expect(urlOf(0)).toBe(`${API}/projects/${PID}/album/media/a%201`);
    expect(initOf(0).method ?? 'GET').toBe('GET');
  });
  describe('master intent (S3c)', () => {
    const doc = (version: number, intent: Record<string, unknown> = {}) => ({
      project_id: PID,
      version,
      updated_at: null,
      document: {
        schema_version: 1,
        structure: { stems: {}, groups: [] },
        mix_intent: { proposals: [] },
        master_intent: {
          preset_id: null,
          platform_target: null,
          format: 'wav',
          output_bit_depth: 24,
          parameters: null,
          ...intent,
        },
        updated_by: 'user',
        updated_at: null,
      },
    });

    it('writes the preset and parameters over the current version, keeping the rest', async () => {
      fetchMock
        .mockResolvedValueOnce(json(doc(3, { format: 'mp3' })))
        .mockResolvedValueOnce(json(doc(4)));

      await saveProjectMasterIntent(PID, { target_lufs_db: -12 } as never, 'fuego');

      expect(urlOf(1)).toBe(`${API}/projects/${PID}/document`);
      expect(initOf(1).method).toBe('PUT');
      const body = JSON.parse(String(initOf(1).body));
      expect(body.expected_version).toBe(3);
      expect(body.document.master_intent).toMatchObject({
        preset_id: 'fuego',
        format: 'mp3',
        parameters: { target_lufs_db: -12 },
      });
      expect(body.document.updated_by).toBe('user');
    });

    it('retries once on a version conflict, from the newer version', async () => {
      fetchMock
        .mockResolvedValueOnce(json(doc(3)))
        .mockResolvedValueOnce(json({ detail: 'version_conflict' }, 409))
        .mockResolvedValueOnce(json(doc(5)))
        .mockResolvedValueOnce(json(doc(6)));

      await saveProjectMasterIntent(PID, {} as never, 'claridad');

      expect(fetchMock).toHaveBeenCalledTimes(4);
      expect(JSON.parse(String(initOf(3).body)).expected_version).toBe(5);
    });

    it('a preset outside the document set is saved as none', async () => {
      fetchMock.mockResolvedValueOnce(json(doc(1))).mockResolvedValueOnce(json(doc(2)));

      await saveProjectMasterIntent(PID, {} as never, 'mine-123');

      expect(JSON.parse(String(initOf(1).body)).document.master_intent.preset_id).toBeNull();
    });

    it('reads back the saved preset and parameters', async () => {
      fetchMock.mockResolvedValueOnce(
        json(doc(4, { preset_id: 'fuego', parameters: { target_lufs_db: -12 } })),
      );

      expect(await loadProjectMasterIntent(PID)).toEqual({
        presetId: 'fuego',
        parameters: { target_lufs_db: -12 },
      });
    });
  });

  it('uploads the reference by project and by demo session as multipart (master-quality-pass S5)', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ project_id: PID, reference_filename: 'hit.wav', preset_masters: {} }))
      .mockResolvedValueOnce(json({ reference_path: '/srv/x_reference.wav', reference_filename: 'hit.wav' }));
    const file = wav([1, 2, 3], 'hit.wav');

    const state = await uploadProjectReference(PID, file);
    const name = await uploadReferenceFile('s-1', file);

    expect(urlOf(0)).toBe(`${API}/projects/${PID}/dsp/reference-file`);
    expect(urlOf(1)).toBe(`${API}/session/s-1/reference-file`);
    for (const i of [0, 1]) {
      expect(initOf(i).method).toBe('POST');
      expect(initOf(i).body).toBeInstanceOf(FormData);
      expect((initOf(i).body as FormData).get('file')).toBeInstanceOf(File);
      expect(authOf(i)).toBe('Bearer tok-owner');
    }
    expect(state.reference_filename).toBe('hit.wav');
    expect(name).toBe('hit.wav');
  });
});
