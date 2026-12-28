/**
 * client — URL builders de audio/download (demo multi-preset):
 *  - getAudioUrl: mastered + preset => ?preset_id; original nunca lo lleva
 *  - getDownloadUrl: appendea ?preset_id para wav y mp3 cuando hay preset
 *  - processAudio: ?source=original|mix elige qué archivo consume el master
 *    (T2); sin source no manda la query (default smart del backend)
 *  - Sin presetId la URL queda intacta (ruta legacy)
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import {
  getAudioUrl,
  getDownloadUrl,
  getMixAudioUrl,
  createSession,
  generateBeat,
  saveBeat,
  listBeats,
  getBeat,
  deleteBeat,
  fetchBeatAudioBlob,
  getSavedBeatAudioUrl,
  mixTracks,
  processAudio,
  submitMixJob,
  getMixJobState,
  submitAgentJob,
  getAgentJobStatus,
  streamAgentJobEvents,
  getProjectDocument,
  putProjectDocument,
  getProjectMixState,
  submitProjectMixJob,
  createProject,
  listProjects,
  presignAsset,
  completeAsset,
  listAssets,
  getAssetDownloadUrl,
  apiRequest,
  ApiError,
  authHeaders,
  strictAuthFetch,
  getSession,
  getProcessingProgress,
  uploadAudio,
  DEFAULT_PARAMS,
  resetSession,
  renderReference,
  splitStems,
  listStems,
  downloadStem,
  fetchStemsManifest,
  submitAgentAnalyzeJob,
  chatWithBrik,
  downloadMastered,
  type ProjectDocumentV1,
} from '@/adapters/api/client';

// Supabase browser singleton stub: `authHeaders()` reads the session from it.
// `vi.hoisted` lets the module factory below close over the mock.
const { mockGetSession } = vi.hoisted(() => ({ mockGetSession: vi.fn() }));
const { mockSignOut } = vi.hoisted(() => ({ mockSignOut: vi.fn() }));
const { mockRefreshSession } = vi.hoisted(() => ({ mockRefreshSession: vi.fn() }));
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: { getSession: mockGetSession, signOut: mockSignOut, refreshSession: mockRefreshSession },
  }),
}));

// Mock de window.location para probar la redirección en 401.
const mockHref = vi.hoisted(() => ({ href: '' }));
Object.defineProperty(window, 'location', {
  configurable: true,
  get: () => mockHref,
  set: (v) => { mockHref.href = v; },
});

// Mismo fallback que config.ts en tests (sin NEXT_PUBLIC_API_URL).
const API = 'http://localhost:8000/api';
const SID = 'session-123';

/** A structurally valid V1 document (mirrors backend ProjectDocument). */
function validDocument(): ProjectDocumentV1 {
  return {
    schema_version: 1,
    structure: {
      stems: {
        drums: { display_name: 'Drums', order: 0, group_id: null, color_token: null, hidden: false },
        bass: { display_name: 'Bass', order: 1, group_id: null, color_token: null, hidden: false },
        other: { display_name: 'Other', order: 2, group_id: null, color_token: null, hidden: false },
        vocals: { display_name: 'Vocals', order: 3, group_id: null, color_token: null, hidden: false },
      },
      groups: [],
    },
    mix_intent: { genre: null, character: null, proposals: [] },
    master_intent: {
      preset_id: null,
      platform_target: null,
      format: 'wav',
      output_bit_depth: 24,
      master_name: null,
      parameters: null,
    },
    updated_by: 'user',
    updated_at: null,
  };
}

describe('getAudioUrl', () => {
  it('mastered con preset appendea ?preset_id', () => {
    expect(getAudioUrl(SID, 'mastered', 'urban')).toBe(
      `${API}/session/${SID}/audio/mastered?preset_id=urban`,
    );
  });

  it('mastered sin preset NO appendea la query', () => {
    expect(getAudioUrl(SID, 'mastered')).toBe(
      `${API}/session/${SID}/audio/mastered`,
    );
  });

  it('original nunca appendea preset_id', () => {
    expect(getAudioUrl(SID, 'original', 'urban')).toBe(
      `${API}/session/${SID}/audio/original`,
    );
  });

  it('codifica el preset_id', () => {
    expect(getAudioUrl(SID, 'mastered', 'rock & roll')).toBe(
      `${API}/session/${SID}/audio/mastered?preset_id=rock%20%26%20roll`,
    );
  });
});

describe('getDownloadUrl', () => {
  it('wav con preset appendea la query', () => {
    expect(getDownloadUrl(SID, 'wav', 'urban')).toBe(
      `${API}/session/${SID}/download/wav?preset_id=urban`,
    );
  });

  it('mp3 con preset appendea la query', () => {
    expect(getDownloadUrl(SID, 'mp3', 'urban')).toBe(
      `${API}/session/${SID}/download/mp3?preset_id=urban`,
    );
  });

  it('sin presetId deja la URL intacta', () => {
    expect(getDownloadUrl(SID, 'wav')).toBe(`${API}/session/${SID}/download/wav`);
    expect(getDownloadUrl(SID, 'mp3')).toBe(`${API}/session/${SID}/download/mp3`);
  });
});

describe('getMixAudioUrl', () => {
  it('apunta al WAV mezclado persistido de la sesión', () => {
    expect(getMixAudioUrl(SID)).toBe(`${API}/session/${SID}/audio/mix`);
  });
});

describe('processAudio — ?source (T2)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function okFetch() {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ session_id: SID, mix_status: 'completed' }),
    });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  it('envía source=mix cuando el master parte de la mezcla entregada', async () => {
    const fetchMock = okFetch();

    await processAudio(SID, DEFAULT_PARAMS, undefined, undefined, 'mix');

    expect(fetchMock.mock.calls[0][0].toString()).toBe(
      `${API}/session/${SID}/process?source=mix`,
    );
  });

  it('envía source=original cuando no hay mezcla entregada', async () => {
    const fetchMock = okFetch();

    await processAudio(SID, DEFAULT_PARAMS, undefined, undefined, 'original');

    expect(fetchMock.mock.calls[0][0].toString()).toBe(
      `${API}/session/${SID}/process?source=original`,
    );
  });

  it('omite la query cuando no se pasa source (default smart del backend)', async () => {
    const fetchMock = okFetch();

    await processAudio(SID, DEFAULT_PARAMS);

    expect(fetchMock.mock.calls[0][0].toString()).toBe(
      `${API}/session/${SID}/process`,
    );
  });

  it('combina source con preset_id', async () => {
    const fetchMock = okFetch();

    await processAudio(SID, DEFAULT_PARAMS, undefined, 'urbano', 'mix');

    const url = new URL(fetchMock.mock.calls[0][0].toString());
    expect(url.searchParams.get('source')).toBe('mix');
    expect(url.searchParams.get('preset_id')).toBe('urbano');
  });
});

describe('mixTracks', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  /** Stub de jsdom: URL.createObjectURL no está implementado. */
  function stubObjectUrl() {
    URL.createObjectURL = vi.fn(() => 'blob:mock-mix') as unknown as typeof URL.createObjectURL;
  }

  it('POSTea /mix y parsea el header X-Mix-Result', async () => {
    const payload = {
      tempo_bpm: 128,
      genre: 'urban',
      genre_confidence: 0.87,
      sample_rate: 48000,
      duration_seconds: 96.5,
      stem_presence: { drums: true, bass: true, other: false, vocals: true },
      qc_report: { summary: { all_ok: true, flagged: [] } },
    };
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      blob: async () => new Blob(['RIFF...'], { type: 'audio/wav' }),
      headers: { get: (name: string) => (name === 'X-Mix-Result' ? JSON.stringify(payload) : null) },
    });
    vi.stubGlobal('fetch', fetchMock);
    stubObjectUrl();

    const { audioUrl, result } = await mixTracks(SID);

    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/session/${SID}/mix`,
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ dimension_enabled: true }),
      }),
    );
    expect(audioUrl).toBe('blob:mock-mix');
    expect(result?.tempo_bpm).toBe(128);
    expect(result?.genre).toBe('urban');
    expect(result?.stem_presence).toEqual({
      drums: true,
      bass: true,
      other: false,
      vocals: true,
    });
    expect(result?.qc_report).toEqual(payload.qc_report);
  });

  it('devuelve result null cuando el header no parsea como JSON', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      blob: async () => new Blob(['x']),
      headers: { get: () => 'not-json{' },
    });
    vi.stubGlobal('fetch', fetchMock);
    stubObjectUrl();

    const { result } = await mixTracks(SID);
    expect(result).toBeNull();
  });

  it('lanza error con el detail del backend cuando !res.ok', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 500,
      json: async () => ({ detail: 'Mix failed: boom' }),
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(mixTracks(SID)).rejects.toThrow('Mix failed: boom');
  });

  it('propaga un AbortSignal opcional al fetch de /mix', async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      blob: async () => new Blob(['x']),
      headers: { get: () => null },
    });
    vi.stubGlobal('fetch', fetchMock);
    stubObjectUrl();

    const { audioUrl } = await mixTracks(SID, { signal: controller.signal });

    expect(audioUrl).toBe('blob:mock-mix');
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/session/${SID}/mix`,
      expect.objectContaining({
        method: 'POST',
        signal: controller.signal,
      }),
    );
  });

  it('envía dimension_enabled: false cuando dimensionEnabled es false', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      blob: async () => new Blob(['x']),
      headers: { get: () => null },
    });
    vi.stubGlobal('fetch', fetchMock);
    stubObjectUrl();

    await mixTracks(SID, { dimensionEnabled: false });

    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/session/${SID}/mix`,
      expect.objectContaining({
        body: JSON.stringify({ dimension_enabled: false }),
      }),
    );
  });

  it('envía auto_balance: true solo cuando autoBalance es true', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      blob: async () => new Blob(['x']),
      headers: { get: () => null },
    });
    vi.stubGlobal('fetch', fetchMock);
    stubObjectUrl();

    await mixTracks(SID, { autoBalance: true });

    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/session/${SID}/mix`,
      expect.objectContaining({
        body: JSON.stringify({ dimension_enabled: true, auto_balance: true }),
      }),
    );
  });

  it('envía stem_trims con los faders ≠ 0 y omite los ceros', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      blob: async () => new Blob(['x']),
      headers: { get: () => null },
    });
    vi.stubGlobal('fetch', fetchMock);
    stubObjectUrl();

    await mixTracks(SID, { stemTrims: { drums_db: 2, bass_db: 0, vocals_db: 0 } });

    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/session/${SID}/mix`,
      expect.objectContaining({
        body: JSON.stringify({ dimension_enabled: true, stem_trims: { drums_db: 2 } }),
      }),
    );
  });

  it('omite stem_trims cuando todos valen 0 (body previo exacto)', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      blob: async () => new Blob(['x']),
      headers: { get: () => null },
    });
    vi.stubGlobal('fetch', fetchMock);
    stubObjectUrl();

    await mixTracks(SID, { stemTrims: { drums_db: 0, bass_db: 0 } });

    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/session/${SID}/mix`,
      expect.objectContaining({
        body: JSON.stringify({ dimension_enabled: true }),
      }),
    );
  });
});

describe('submitMixJob', () => {
  function okFetch() {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        job_id: 'mix_abc123',
        session_id: SID,
        status: 'processing',
        poll_url: `/api/jobs/mix/mix_abc123`,
      }),
    });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  it('devuelve el job_id sin esperar al DSP', async () => {
    okFetch();
    const accepted = await submitMixJob(SID);
    expect(accepted.job_id).toBe('mix_abc123');
    expect(accepted.status).toBe('processing');
  });

  it('pega al endpoint async, no al blocking /session/{id}/mix', async () => {
    const fetchMock = okFetch();
    await submitMixJob(SID);
    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/jobs/mix/${SID}`);
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe('POST');
  });

  it('manda dimension_enabled y filtra los trims neutros', async () => {
    const fetchMock = okFetch();
    await submitMixJob(SID, {
      dimensionEnabled: false,
      autoBalance: true,
      stemTrims: { drums_db: 0, bass_db: -1.5, vocal_db: 0 },
    });
    expect(JSON.parse((fetchMock.mock.calls[0][1] as RequestInit).body as string)).toEqual({
      dimension_enabled: false,
      auto_balance: true,
      stem_trims: { bass_db: -1.5 },
    });
  });

  it('omite auto_balance y stem_trims cuando no aplican', async () => {
    const fetchMock = okFetch();
    await submitMixJob(SID);
    expect(JSON.parse((fetchMock.mock.calls[0][1] as RequestInit).body as string)).toEqual({
      dimension_enabled: true,
    });
  });

  it('propaga el error del backend con su status', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false,
      status: 404,
      json: async () => ({ detail: 'session not found' }),
    }));
    await expect(submitMixJob('nope')).rejects.toThrow('session not found');
  });

  it('rechaza una sesión sin audio en vez de encolar un job muerto', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false,
      status: 400,
      json: async () => ({ detail: 'La sesión no tiene audio cargado' }),
    }));
    await expect(submitMixJob(SID)).rejects.toThrow(
      'La sesión no tiene audio cargado',
    );
  });
});

describe('getMixJobState', () => {
  it('lee el estado real del job', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        job_id: 'mix_abc123',
        kind: 'mix',
        status: 'processing',
        progress: 0,
        stage: null,
        session_id: SID,
      }),
    });
    vi.stubGlobal('fetch', fetchMock);

    const state = await getMixJobState('mix_abc123');
    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/jobs/mix/mix_abc123`);
    expect(state.status).toBe('processing');
    expect(state.progress).toBe(0);
  });

  it('expone la URL de R2 al completar', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        job_id: 'mix_abc123',
        kind: 'mix',
        status: 'completed',
        progress: 100,
        stage: null,
        session_id: SID,
        result: {
          r2_key: `mixes/${SID}/final.wav`,
          download_url: 'https://r2.example/final.wav?sig=1',
          content_type: 'audio/wav',
        },
      }),
    }));

    const state = await getMixJobState('mix_abc123');
    expect(state.status).toBe('completed');
    expect(state.result?.download_url).toBe('https://r2.example/final.wav?sig=1');
  });

  it('codifica el job_id', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ job_id: 'x', status: 'processing', progress: 0 }),
    });
    vi.stubGlobal('fetch', fetchMock);
    await getMixJobState('mix_weird/id');
    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/jobs/mix/mix_weird%2Fid`);
  });

  it('propaga el error de un job caódo', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false,
      status: 404,
      json: async () => ({ detail: 'Job no encontrado' }),
    }));
    await expect(getMixJobState('mix_abc123')).rejects.toThrow('Job no encontrado');
  });

  it('propaga el AbortError cuando el usuario cancela', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(
      new DOMException('Aborted', 'AbortError'),
    ));
    const controller = new AbortController();
    controller.abort();
    await expect(
      getMixJobState('mix_abc123', controller.signal),
    ).rejects.toThrow(/abort/i);
  });
});

describe('project endpoints — auth header (B1)', () => {
  beforeEach(() => {
    mockGetSession.mockReset();
    mockGetSession.mockResolvedValue({ data: { session: null } });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function okDocumentFetch() {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        project_id: 'p1',
        version: 0,
        document: validDocument(),
        updated_at: null,
      }),
    });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  it('envía Authorization: Bearer cuando hay sesión de Supabase', async () => {
    mockGetSession.mockResolvedValueOnce({
      data: { session: { access_token: 'tok-123' } },
    });
    const fetchMock = okDocumentFetch();

    await getProjectDocument('p1');

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect((init.headers as Record<string, string>).Authorization).toBe(
      'Bearer tok-123',
    );
  });

  it('omite Authorization cuando no hay sesión (no rompe el modo dev)', async () => {
    mockGetSession.mockResolvedValueOnce({ data: { session: null } });
    const fetchMock = okDocumentFetch();

    await getProjectDocument('p1');

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it('no rompe la llamada si getSession falla (Supabase sin configurar)', async () => {
    mockGetSession.mockRejectedValueOnce(new Error('no supabase env'));
    const fetchMock = okDocumentFetch();

    await getProjectDocument('p1');

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe('project endpoints — DTO normalization (B2)', () => {
  beforeEach(() => {
    mockGetSession.mockReset();
    mockGetSession.mockResolvedValue({ data: { session: null } });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('getProjectDocument normaliza project_id/updated_at a camelCase', async () => {
    const doc = validDocument();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        project_id: 'p1',
        version: 7,
        document: doc,
        updated_at: '2026-10-09T00:00:00Z',
      }),
    }));

    const res = await getProjectDocument('p1');

    expect(res.projectId).toBe('p1');
    expect(res.version).toBe(7);
    expect(res.updatedAt).toBe('2026-10-09T00:00:00Z');
    expect(res.document).toEqual(doc);
    expect((res as unknown as { project_id?: unknown }).project_id).toBeUndefined();
  });

  it('putProjectDocument normaliza la respuesta', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        project_id: 'p1',
        version: 1,
        document: validDocument(),
        updated_at: '2026-10-09T00:00:01Z',
      }),
    }));

    const res = await putProjectDocument('p1', {
      document: validDocument(),
      expected_version: 0,
    });

    expect(res.projectId).toBe('p1');
    expect(res.updatedAt).toBe('2026-10-09T00:00:01Z');
  });

  it('getProjectMixState renombra undo_stack → undoStack', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        project_id: 'p1',
        state: { faders: { drums_db: -3 }, toggles: {} },
        undo_stack: [{ faders: {}, toggles: {}, timestamp: 1 }],
        updated_at: '2026-10-09T00:00:00Z',
      }),
    }));

    const res = await getProjectMixState('p1');

    expect(res.projectId).toBe('p1');
    expect(res.undoStack).toHaveLength(1);
    expect(res.updatedAt).toBe('2026-10-09T00:00:00Z');
    expect(
      (res as unknown as { undo_stack?: unknown }).undo_stack,
    ).toBeUndefined();
  });

  it('submitProjectMixJob normaliza job_id/poll_url', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        job_id: 'j1',
        project_id: 'p1',
        asset_id: 'a1',
        status: 'processing',
        poll_url: '/api/jobs/mix/j1',
      }),
    }));

    const res = await submitProjectMixJob('p1');

    expect(res.jobId).toBe('j1');
    expect(res.pollUrl).toBe('/api/jobs/mix/j1');
  });
});

describe('project endpoints — PUT body (B3)', () => {
  beforeEach(() => {
    mockGetSession.mockReset();
    mockGetSession.mockResolvedValue({ data: { session: null } });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('envía expected_version (snake_case) y no expectedVersion', async () => {
    const doc = validDocument();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        project_id: 'p1',
        version: 1,
        document: doc,
        updated_at: null,
      }),
    });
    vi.stubGlobal('fetch', fetchMock);

    await putProjectDocument('p1', { document: doc, expected_version: 3 });

    const body = JSON.parse(
      (fetchMock.mock.calls[0][1] as RequestInit).body as string,
    );
    expect(body.expected_version).toBe(3);
    expect(body.expectedVersion).toBeUndefined();
    expect(body.document).toEqual(doc);
  });
});

describe('project assets — subida directa a R2', () => {
  beforeEach(() => {
    mockGetSession.mockReset();
    mockGetSession.mockResolvedValue({ data: { session: null } });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  const p1 = 'p1';
  const a1 = 'a1';

  function stub(payload: unknown, ok = true, status = 200) {
    const fetchMock = vi.fn().mockResolvedValue({
      ok,
      status,
      json: async () => payload,
    });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  it('createProject hace POST a /projects y normaliza user_id → userId', async () => {
    const fetchMock = stub({
      id: 'p1',
      user_id: 'u1',
      name: 'Tema',
      bpm: null,
      musical_key: null,
      created_at: null,
      updated_at: null,
    });

    const res = await createProject('Tema');

    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/projects`);
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe('POST');
    expect(
      JSON.parse((fetchMock.mock.calls[0][1] as RequestInit).body as string),
    ).toEqual({ name: 'Tema' });
    expect(res.userId).toBe('u1');
    expect(res.musicalKey).toBeNull();
    expect((res as unknown as { user_id?: unknown }).user_id).toBeUndefined();
  });

  it('createProject manda musical_key (snake_case) cuando se pasa', async () => {
    const fetchMock = stub({
      id: 'p1',
      user_id: 'u1',
      name: 'Tema',
      bpm: 120,
      musical_key: 'Am',
      created_at: null,
      updated_at: null,
    });

    await createProject('Tema', { bpm: 120, musicalKey: 'Am' });

    const body = JSON.parse(
      (fetchMock.mock.calls[0][1] as RequestInit).body as string,
    );
    expect(body.musical_key).toBe('Am');
    expect(body.musicalKey).toBeUndefined();
  });

  it('listProjects normaliza cada fila', async () => {
    stub([
      {
        id: 'p1',
        user_id: 'u1',
        name: 'A',
        bpm: null,
        musical_key: null,
        created_at: null,
        updated_at: null,
      },
    ]);

    const res = await listProjects();

    expect(res).toHaveLength(1);
    expect(res[0].userId).toBe('u1');
  });

  it('presignAsset manda kind/original_filename/content_type y normaliza put_url', async () => {
    const fetchMock = stub({
      asset_id: a1,
      project_id: p1,
      r2_key: `projects/${p1}/original/${a1}.wav`,
      put_url: 'https://r2.example/put',
      content_type: 'audio/wav',
      expires_in: 900,
    });

    const res = await presignAsset(p1, {
      kind: 'original',
      originalFilename: 'Toma con espacios & signos.wav',
      contentType: 'audio/wav',
    });

    expect(fetchMock.mock.calls[0][0]).toBe(
      `${API}/projects/${p1}/assets/presign`,
    );
    const body = JSON.parse(
      (fetchMock.mock.calls[0][1] as RequestInit).body as string,
    );
    // El nombre original viaja tal cual, sin limpiar (S3).
    expect(body.kind).toBe('original');
    expect(body.original_filename).toBe('Toma con espacios & signos.wav');
    expect(body.content_type).toBe('audio/wav');
    expect(body.originalFilename).toBeUndefined();
    expect(res.putUrl).toBe('https://r2.example/put');
    // The storage key stays on the server (Bloque 3B S7).
    expect(res).not.toHaveProperty('r2Key');
  });

  it('presignAsset omite original_filename/content_type cuando no se pasan', async () => {
    const fetchMock = stub({
      asset_id: a1,
      project_id: p1,
      r2_key: 'k',
      put_url: 'u',
      content_type: 'audio/wav',
      expires_in: 900,
    });

    await presignAsset(p1, { kind: 'stem', stemName: 'vocals' });

    const body = JSON.parse(
      (fetchMock.mock.calls[0][1] as RequestInit).body as string,
    );
    expect(body).toEqual({ kind: 'stem', stem_name: 'vocals' });
  });

  it('completeAsset hace PATCH en snake_case y normaliza la respuesta', async () => {
    const fetchMock = stub({
      id: a1,
      project_id: p1,
      user_id: 'u1',
      kind: 'original',
      stem_name: null,
      r2_key: 'k',
      media_hash: 'h',
      original_filename: 'x.wav',
      duration_seconds: 3,
      sample_rate: 44100,
      channels: 2,
      format: 'wav',
      size_bytes: 10,
      created_at: null,
    });

    const res = await completeAsset(p1, a1, {
      durationSeconds: 3,
      sampleRate: 44100,
      channels: 2,
      format: 'wav',
      sizeBytes: 10,
      mediaHash: 'h',
    });

    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/projects/${p1}/assets/${a1}`);
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe('PATCH');
    const body = JSON.parse(
      (fetchMock.mock.calls[0][1] as RequestInit).body as string,
    );
    expect(body.duration_seconds).toBe(3);
    expect(body.media_hash).toBe('h');
    expect(body.durationSeconds).toBeUndefined();
    expect(res.originalFilename).toBe('x.wav');
    expect(res.sizeBytes).toBe(10);
  });

  it('listAssets normaliza el array', async () => {
    stub([
      {
        id: a1,
        project_id: p1,
        user_id: 'u1',
        kind: 'original',
        stem_name: null,
        r2_key: 'k',
        media_hash: null,
        original_filename: 'n.wav',
        duration_seconds: null,
        sample_rate: null,
        channels: null,
        format: null,
        size_bytes: null,
        created_at: null,
      },
    ]);

    const res = await listAssets(p1);

    expect(res[0]).not.toHaveProperty('r2Key');
    expect(res[0].originalFilename).toBe('n.wav');
  });

  it('getAssetDownloadUrl devuelve la URL firmada y el nombre original', async () => {
    const fetchMock = stub({
      project_id: p1,
      asset_id: a1,
      r2_key: 'k',
      original_filename: 'Toma (demo).wav',
      download_url: 'https://r2.example/get',
      expires_in: 3600,
    });

    const res = await getAssetDownloadUrl(p1, a1);

    expect(fetchMock.mock.calls[0][0]).toBe(
      `${API}/projects/${p1}/assets/${a1}/download`,
    );
    expect(res.downloadUrl).toBe('https://r2.example/get');
    expect(res.originalFilename).toBe('Toma (demo).wav');
    expect(res.expiresIn).toBe(3600);
  });

  it('presignAsset rechaza cuando el backend falla', async () => {
    stub({ detail: 'Proyecto no encontrado.' }, false, 404);

    await expect(presignAsset(p1, { kind: 'original' })).rejects.toThrow();
  });
});

describe('submitAgentJob', () => {
  function okFetch() {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        job_id: 'agent_abc123',
        session_id: SID,
        status: 'processing',
        poll_url: '/api/jobs/agent/agent_abc123',
      }),
    });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  it('devuelve el job_id sin esperar al bucle agéntico', async () => {
    okFetch();
    const accepted = await submitAgentJob(SID);
    expect(accepted.job_id).toBe('agent_abc123');
    expect(accepted.status).toBe('processing');
  });

  it('pega al endpoint async con el session_id en la ruta', async () => {
    const fetchMock = okFetch();
    await submitAgentJob(SID);
    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/jobs/agent/${SID}`);
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe('POST');
  });

  it('manda el prompt del usuario, sin espacios sobrantes', async () => {
    const fetchMock = okFetch();
    await submitAgentJob(SID, '  quiero la voz al frente  ');
    expect(JSON.parse((fetchMock.mock.calls[0][1] as RequestInit).body as string)).toEqual({
      prompt: 'quiero la voz al frente',
    });
  });

  it('omite prompt cuando viene vacío: el loop usa su directiva por defecto', async () => {
    const fetchMock = okFetch();
    await submitAgentJob(SID, '   ');
    expect(JSON.parse((fetchMock.mock.calls[0][1] as RequestInit).body as string)).toEqual({});
  });

  it('propaga el 503 sin credencial de LLM con el detalle del backend', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false,
      status: 503,
      json: async () => ({ detail: 'No hay transporte LLM disponible' }),
    }));
    await expect(submitAgentJob(SID)).rejects.toThrow('No hay transporte LLM disponible');
  });
});

describe('getAgentJobStatus', () => {
  it('lee el resultado completo: diagnóstico, herramientas y audio durable', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        job_id: 'agent_abc123',
        kind: 'agent',
        status: 'completed',
        progress: 100,
        stage: null,
        session_id: SID,
        result: {
          session_id: SID,
          diagnosis: 'La mezcla estaba apretada en graves.',
          iterations: 2,
          intent: { warmth: 0.6, punch: 0.5 },
          analysis: null,
          mix_metrics: { iteration: 2, qc_report: {} },
          master_metrics: { integrated_lufs: -9.4, source: 'mix' },
          tools_executed: [
            { tool: 'trigger_stem_separation', ok: true, detail: '4 stems', payload: {}, error: null },
          ],
          audio: {
            mix: null,
            master: {
              r2_key: 'masters/session-123/master.wav',
              url: 'https://r2.example/master.wav',
              local_path: null,
              durable: true,
              note: null,
            },
          },
        },
        error: null,
      }),
    });
    vi.stubGlobal('fetch', fetchMock);

    const state = await getAgentJobStatus('agent_abc123');

    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/jobs/agent/agent_abc123`);
    expect(state.status).toBe('completed');
    expect(state.result?.diagnosis).toBe('La mezcla estaba apretada en graves.');
    expect(state.result?.tools_executed?.[0].tool).toBe('trigger_stem_separation');
    expect(state.result?.audio?.master?.durable).toBe(true);
  });

  it('reporta el job interrumpido como error, no como processing eterno', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        job_id: 'agent_abc123',
        kind: 'agent',
        status: 'error',
        progress: 0,
        stage: null,
        session_id: SID,
        result: {},
        error: 'The job was interrupted (the worker stopped before it finished)',
      }),
    }));

    const state = await getAgentJobStatus('agent_abc123');

    expect(state.status).toBe('error');
    expect(state.error).toContain('interrupted');
  });

  it('escapa el job_id en la URL', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ job_id: 'a/b', kind: 'agent', status: 'processing' }),
    });
    vi.stubGlobal('fetch', fetchMock);

    await getAgentJobStatus('a/b');

    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/jobs/agent/a%2Fb`);
  });
});

describe('streamAgentJobEvents', () => {
  it('parses status snapshots and completed stems from an SSE response', async () => {
    const encoder = new TextEncoder();
    const snapshots = [
      { job_id: 'agent_abc123', status: 'processing', result: { stem_names: ['drums'] } },
      { job_id: 'agent_abc123', status: 'completed', result: { stem_names: ['drums', 'bass'] } },
    ];
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const snapshot of snapshots) {
          controller.enqueue(encoder.encode(`event: status\ndata: ${JSON.stringify(snapshot)}\n\n`));
        }
        controller.close();
      },
    });
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, body });
    vi.stubGlobal('fetch', fetchMock);

    const received = [];
    for await (const snapshot of streamAgentJobEvents('agent_abc123')) {
      received.push(snapshot);
    }

    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/jobs/agent/agent_abc123/events`);
    expect(received.map((snapshot) => snapshot.result?.stem_names)).toEqual([
      ['drums'],
      ['drums', 'bass'],
    ]);
    expect(received[1].status).toBe('completed');
  });

  it('cancels the reader when the consumer closes the iterator early', async () => {
    const encoder = new TextEncoder();
    const cancel = vi.fn();
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode(
            'event: status\ndata: {"job_id":"agent_abc123","status":"processing"}\n\n',
          ),
        );
      },
      cancel,
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, body }));

    const iterator = streamAgentJobEvents('agent_abc123');
    expect((await iterator.next()).value?.status).toBe('processing');
    await iterator.return(undefined);

    expect(cancel).toHaveBeenCalledTimes(1);
  });
});

describe('apiRequest — Authorization header y 401', () => {
  beforeEach(() => {
    mockGetSession.mockReset();
    mockSignOut.mockReset();
    mockRefreshSession.mockReset();
    mockHref.href = '';
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('adjunta Authorization: Bearer a cada petición', async () => {
    mockGetSession.mockResolvedValueOnce({
      data: { session: { access_token: 'tok-abc' } },
    });
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);

    await apiRequest(`${API}/projects`);

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect((init.headers as Record<string, string>).Authorization).toBe(
      'Bearer tok-abc',
    );
  });

  it('no envía Authorization cuando no hay sesión', async () => {
    mockGetSession.mockResolvedValueOnce({ data: { session: null } });
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);

    await apiRequest(`${API}/projects`);

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it('lanza ApiError cuando la respuesta no es OK (sin 401)', async () => {
    mockGetSession.mockResolvedValueOnce({ data: { session: null } });
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 500,
      json: async () => ({ detail: 'error interno' }),
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(apiRequest(`${API}/projects`)).rejects.toBeInstanceOf(ApiError);
  });

  it('preserva el detail string del backend en un 422 (cap de duración)', async () => {
    mockGetSession.mockResolvedValueOnce({ data: { session: null } });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 422,
        json: async () => ({ detail: 'Demo: carga hasta 240 segundos de audio.' }),
      }),
    );

    const error = await apiRequest(`${API}/projects/p-1/dsp/process`).catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(422);
    expect(error.hasDetail).toBe(true);
    expect(error.message).toBe('Demo: carga hasta 240 segundos de audio.');
  });

  it('aplana el detail de validación de FastAPI (lista de {msg}) en un 422', async () => {
    mockGetSession.mockResolvedValueOnce({ data: { session: null } });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 422,
        json: async () => ({
          detail: [
            { loc: ['body', 'target_lufs'], msg: 'Input should be a valid number' },
            { loc: ['body', 'ceiling_db'], msg: 'Input should be less than or equal to 0' },
          ],
        }),
      }),
    );

    const error = await apiRequest(`${API}/projects/p-1/dsp/process`).catch((e) => e);
    expect(error.message).toBe(
      'Input should be a valid number; Input should be less than or equal to 0',
    );
    expect(error.hasDetail).toBe(true);
  });

  it('sin cuerpo JSON conserva el mensaje genérico y hasDetail=false (error de transporte)', async () => {
    mockGetSession.mockResolvedValueOnce({ data: { session: null } });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 502,
        json: async () => {
          throw new SyntaxError('no JSON');
        },
      }),
    );

    const error = await apiRequest(`${API}/projects`).catch((e) => e);
    expect(error.message).toBe('Request failed with status 502');
    expect(error.hasDetail).toBe(false);
  });

  it('reintenta una vez un GET que falla por arranque en frío (500) y devuelve el segundo intento', async () => {
    vi.useFakeTimers();
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-abc' } } });
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, status: 500, json: async () => ({}) })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ id: 'p-1' }) });
    vi.stubGlobal('fetch', fetchMock);

    const pending = apiRequest(`${API}/projects/p-1`);
    await vi.advanceTimersByTimeAsync(1000);
    const res = await pending;
    vi.useRealTimers();

    expect(await res.json()).toEqual({ id: 'p-1' });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('no reintenta un POST que falla con 500', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-abc' } } });
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, status: 500, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      apiRequest(`${API}/projects`, { method: 'POST', body: '{}' }),
    ).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('en 401 intenta refresh; si falla, llama a signOut y redirige a /login', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-expired' } },
    });
    // refreshSession devuelve null (fallo) → handleUnauthorized hace signOut + redirect.
    mockRefreshSession.mockResolvedValue({ data: { session: null } });
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 401,
      json: async () => ({ detail: 'Token inválido o expirado.' }),
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(apiRequest(`${API}/projects`)).rejects.toThrow(
      /sesión expirada o inválida/i,
    );

    expect(mockRefreshSession).toHaveBeenCalled();
    expect(mockSignOut).toHaveBeenCalledTimes(1);
    expect(mockHref.href).toBe('/login');
  });

  it('en 401 con refresh exitoso reintenta y NO hace signOut', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-old' } },
    });
    // Primera llamada a getSession → tok-old; después del refresh → tok-new.
    mockGetSession.mockResolvedValueOnce({
      data: { session: { access_token: 'tok-old' } },
    }).mockResolvedValueOnce({
      data: { session: { access_token: 'tok-new' } },
    });
    mockRefreshSession.mockResolvedValue({
      data: { session: { access_token: 'tok-new' } },
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 401,
        json: async () => ({ detail: 'Token inválido o expirado.' }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ project_id: 'p1' }),
      });
    vi.stubGlobal('fetch', fetchMock);

    const result = await apiRequest(`${API}/projects`);

    // Se hizo el retry y la segunda respuesta fue 200.
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(result.ok).toBe(true);
    // No se hizo signOut ni redirección.
    expect(mockSignOut).not.toHaveBeenCalled();
    expect(mockHref.href).toBe('');
  });

  it('en 401 no intenta leer el body de la respuesta cuando todo falla', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-expired' } },
    });
    mockRefreshSession.mockResolvedValue({ data: { session: null } });
    const jsonSpy = vi.fn();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 401,
      json: jsonSpy,
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(apiRequest(`${API}/projects`)).rejects.toBeInstanceOf(ApiError);

    // El body del primer 401 no se lee (solo se maneja el status).
    expect(jsonSpy).not.toHaveBeenCalled();
    expect(mockSignOut).toHaveBeenCalledTimes(1);
  });
});

describe('strictAuthFetch — autenticación estricta de álbumes', () => {
  beforeEach(() => {
    mockGetSession.mockReset();
    mockSignOut.mockReset();
    mockRefreshSession.mockReset();
    mockHref.href = '';
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    sessionStorage.setItem('waveai_license_key', 'license-123');
  });

  afterEach(() => {
    sessionStorage.removeItem('waveai_license_key');
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('envía un Bearer estricto y conserva X-License-Key', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-strict' } },
    });
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200 });
    vi.stubGlobal('fetch', fetchMock);

    await strictAuthFetch(`${API}/album/negotiate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-License-Key': 'license-123' },
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][1].headers).toEqual({
      'Content-Type': 'application/json',
      'X-License-Key': 'license-123',
      Authorization: 'Bearer tok-strict',
    });
  });

  it('no hace fetch si getSession y el refresh no pueden establecer identidad', async () => {
    mockGetSession.mockRejectedValue(new Error('Supabase unavailable'));
    mockRefreshSession.mockResolvedValue({ data: { session: null } });
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    await expect(strictAuthFetch(`${API}/album/negotiate`, {
      headers: { 'X-License-Key': 'license-123' },
    })).rejects.toThrow(/sesión.*inicia sesión/i);

    expect(fetchMock).not.toHaveBeenCalled();
    expect(mockRefreshSession).toHaveBeenCalledTimes(1);
    expect(mockSignOut).toHaveBeenCalledTimes(1);
    expect(mockHref.href).toBe('/login');
  });

  it('refresca ante 401 y reintenta exactamente una vez conservando la licencia', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-old' } },
    });
    mockRefreshSession.mockResolvedValue({
      data: { session: { access_token: 'tok-new' } },
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: false, status: 401 })
      .mockResolvedValueOnce({ ok: true, status: 200 });
    vi.stubGlobal('fetch', fetchMock);

    await strictAuthFetch(`${API}/album/negotiate`, {
      headers: { 'X-License-Key': 'license-123' },
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls.map(([, init]) => init.headers)).toEqual([
      { 'X-License-Key': 'license-123', Authorization: 'Bearer tok-old' },
      { 'X-License-Key': 'license-123', Authorization: 'Bearer tok-new' },
    ]);
    expect(mockRefreshSession).toHaveBeenCalledTimes(1);
    expect(mockSignOut).not.toHaveBeenCalled();
  });

  it('cierra sesión y muestra recuperación tras un segundo 401 sin otro retry', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-old' } },
    });
    mockRefreshSession.mockResolvedValue({
      data: { session: { access_token: 'tok-new' } },
    });
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, status: 401 });
    vi.stubGlobal('fetch', fetchMock);

    await expect(strictAuthFetch(`${API}/album/negotiate`, {
      headers: { 'X-License-Key': 'license-123' },
    })).rejects.toThrow(/sesión.*inicia sesión/i);

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(mockRefreshSession).toHaveBeenCalledTimes(1);
    expect(mockSignOut).toHaveBeenCalledTimes(1);
    expect(mockHref.href).toBe('/login');
  });

  it('refresh previo al primer fetch seguido de 401 no genera un segundo refresh', async () => {
    mockGetSession.mockResolvedValueOnce({ data: { session: null } });
    mockRefreshSession.mockResolvedValue({ data: { session: { access_token: 'tok-new' } } });
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, status: 401 });
    vi.stubGlobal('fetch', fetchMock);

    await expect(strictAuthFetch(`${API}/album/negotiate`, {
      headers: { 'X-License-Key': 'license-123' },
    })).rejects.toThrow(/sesión.*inicia sesión/i);

    expect(mockRefreshSession).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(mockSignOut).toHaveBeenCalledTimes(1);
  });

  it('authHeaders sigue permitiendo continuar sin Authorization si falla getSession', async () => {
    mockGetSession.mockRejectedValueOnce(new Error('Supabase unavailable'));

    await expect(authHeaders()).resolves.toEqual({ 'X-License-Key': 'license-123' });
    expect(mockRefreshSession).not.toHaveBeenCalled();
  });
});

describe('getSession y getProcessingProgress — identidad estricta en GET /session/{id}', () => {
  const SESSION_JSON = { session_id: SID, status: 'processing', progress: 0.5, error: null };
  const okResponse = () => ({ ok: true, status: 200, json: async () => SESSION_JSON });
  const errorResponse = (status: number) => ({
    ok: false,
    status,
    json: async () => ({ detail: 'error' }),
  });

  beforeEach(() => {
    mockGetSession.mockReset();
    mockRefreshSession.mockReset();
    mockSignOut.mockReset();
    mockHref.href = '';
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    sessionStorage.setItem('waveai_license_key', 'license-123');
  });

  afterEach(() => {
    sessionStorage.removeItem('waveai_license_key');
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('getSession envía Bearer válido y conserva X-License-Key', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-ok' } } });
    const fetchMock = vi.fn().mockResolvedValue(okResponse());
    vi.stubGlobal('fetch', fetchMock);

    await getSession(SID);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/session/${SID}`);
    expect(fetchMock.mock.calls[0][1].headers).toEqual({
      'X-License-Key': 'license-123',
      Authorization: 'Bearer tok-ok',
    });
  });

  it('getSession sin sesión autenticada no hace fetch anónimo', async () => {
    mockGetSession.mockResolvedValue({ data: { session: null } });
    mockRefreshSession.mockResolvedValue({ data: { session: null } });
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    await expect(getSession(SID)).rejects.toMatchObject({ status: 401 });

    expect(fetchMock).not.toHaveBeenCalled();
    expect(mockSignOut).toHaveBeenCalledTimes(1);
  });

  it('getSession con error al obtener el token no hace fetch anónimo', async () => {
    mockGetSession.mockRejectedValue(new Error('Supabase unavailable'));
    mockRefreshSession.mockRejectedValue(new Error('network error'));
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    await expect(getSession(SID)).rejects.toMatchObject({ status: 401 });

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('getSession refresca un token vencido y reintenta exactamente una vez', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-old' } } });
    mockRefreshSession.mockResolvedValue({ data: { session: { access_token: 'tok-new' } } });
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(errorResponse(401))
      .mockResolvedValueOnce(okResponse());
    vi.stubGlobal('fetch', fetchMock);

    const session = await getSession(SID);

    expect(session.session_id).toBe(SID);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][1].headers).toEqual({
      'X-License-Key': 'license-123',
      Authorization: 'Bearer tok-new',
    });
    expect(mockRefreshSession).toHaveBeenCalledTimes(1);
    expect(mockSignOut).not.toHaveBeenCalled();
  });

  it('getSession con refresh fallido termina en 401 y cierra sesión', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-old' } } });
    mockRefreshSession.mockResolvedValue({ data: { session: null } });
    const fetchMock = vi.fn().mockResolvedValue(errorResponse(401));
    vi.stubGlobal('fetch', fetchMock);

    await expect(getSession(SID)).rejects.toMatchObject({ status: 401 });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(mockRefreshSession).toHaveBeenCalledTimes(1);
    expect(mockSignOut).toHaveBeenCalledTimes(1);
  });

  it('getSession con 401 persistente no inicia otro ciclo de refresh', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-old' } } });
    mockRefreshSession.mockResolvedValue({ data: { session: { access_token: 'tok-new' } } });
    const fetchMock = vi.fn().mockResolvedValue(errorResponse(401));
    vi.stubGlobal('fetch', fetchMock);

    await expect(getSession(SID)).rejects.toMatchObject({ status: 401 });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(mockRefreshSession).toHaveBeenCalledTimes(1);
    expect(mockSignOut).toHaveBeenCalledTimes(1);
  });

  it('getSession con refresh previo al primer fetch y 401 hace como máximo un refresh total', async () => {
    mockGetSession.mockResolvedValue({ data: { session: null } });
    mockRefreshSession.mockResolvedValue({ data: { session: { access_token: 'tok-new' } } });
    const fetchMock = vi.fn().mockResolvedValue(errorResponse(401));
    vi.stubGlobal('fetch', fetchMock);

    await expect(getSession(SID)).rejects.toMatchObject({ status: 401 });

    expect(mockRefreshSession).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(mockSignOut).toHaveBeenCalledTimes(1);
  });

  it('getSession con 404 conserva el status sin refrescar', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-ok' } } });
    const fetchMock = vi.fn().mockResolvedValue(errorResponse(404));
    vi.stubGlobal('fetch', fetchMock);

    await expect(getSession(SID)).rejects.toMatchObject({ status: 404 });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(mockRefreshSession).not.toHaveBeenCalled();
  });

  it('getSession en modo anonymous-demo solo envía X-License-Key', async () => {
    const fetchMock = vi.fn().mockResolvedValue(okResponse());
    vi.stubGlobal('fetch', fetchMock);

    await getSession(SID, 'anonymous-demo');

    expect(mockGetSession).not.toHaveBeenCalled();
    expect(fetchMock.mock.calls[0][1].headers).toEqual({ 'X-License-Key': 'license-123' });
  });

  it('getProcessingProgress envía Bearer válido y conserva X-License-Key', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-ok' } } });
    const fetchMock = vi.fn().mockResolvedValue(okResponse());
    vi.stubGlobal('fetch', fetchMock);

    const progress = await getProcessingProgress(SID);

    expect(progress).toEqual({ progress: 0.5, status: 'processing', error: null });
    expect(fetchMock.mock.calls[0][1].headers).toEqual({
      'X-License-Key': 'license-123',
      Authorization: 'Bearer tok-ok',
    });
  });

  it('getProcessingProgress con 401 persistente cierra sesión y no clasifica como 404', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-old' } } });
    mockRefreshSession.mockResolvedValue({ data: { session: null } });
    const fetchMock = vi.fn().mockResolvedValue(errorResponse(401));
    vi.stubGlobal('fetch', fetchMock);

    await expect(getProcessingProgress(SID)).rejects.toMatchObject({ status: 401 });

    expect(mockSignOut).toHaveBeenCalledTimes(1);
  });

  it('getProcessingProgress sin identidad no hace fetch anónimo', async () => {
    mockGetSession.mockResolvedValue({ data: { session: null } });
    mockRefreshSession.mockResolvedValue({ data: { session: null } });
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    await expect(getProcessingProgress(SID)).rejects.toMatchObject({ status: 401 });

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('getProcessingProgress en modo anonymous-demo no envía Bearer', async () => {
    const fetchMock = vi.fn().mockResolvedValue(okResponse());
    vi.stubGlobal('fetch', fetchMock);

    await getProcessingProgress(SID, 'anonymous-demo');

    expect(mockGetSession).not.toHaveBeenCalled();
    expect(fetchMock.mock.calls[0][1].headers).toEqual({ 'X-License-Key': 'license-123' });
  });

  it('getProcessingProgress con 404 conserva el status sin refrescar', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-ok' } } });
    const fetchMock = vi.fn().mockResolvedValue(errorResponse(404));
    vi.stubGlobal('fetch', fetchMock);

    await expect(getProcessingProgress(SID)).rejects.toMatchObject({ status: 404 });

    expect(mockRefreshSession).not.toHaveBeenCalled();
  });
});

describe('handleUnauthorized — refresh primero, luego signOut + redirect', () => {
  beforeEach(() => {
    mockSignOut.mockReset();
    mockRefreshSession.mockReset();
    mockHref.href = '';
  });

  it('si refresh tiene éxito, NO hace signOut ni redirige', async () => {
    mockRefreshSession.mockResolvedValue({
      data: { session: { access_token: 'tok-refreshed' } },
    });

    const { handleUnauthorized } = await import('@/adapters/api/client');
    await handleUnauthorized();

    expect(mockRefreshSession).toHaveBeenCalledTimes(1);
    expect(mockSignOut).not.toHaveBeenCalled();
    expect(mockHref.href).toBe('');
  });

  it('si refresh falla, hace signOut y redirige a /login', async () => {
    mockRefreshSession.mockResolvedValue({ data: { session: null } });

    const { handleUnauthorized } = await import('@/adapters/api/client');
    await handleUnauthorized();

    expect(mockRefreshSession).toHaveBeenCalledTimes(1);
    expect(mockSignOut).toHaveBeenCalledTimes(1);
    expect(mockHref.href).toBe('/login');
  });

  it('si refresh lanza excepción, hace signOut y redirige a /login', async () => {
    mockRefreshSession.mockRejectedValue(new Error('network error'));

    const { handleUnauthorized } = await import('@/adapters/api/client');
    await handleUnauthorized();

    expect(mockSignOut).toHaveBeenCalledTimes(1);
    expect(mockHref.href).toBe('/login');
  });
});

/* ── SongStarter: auth headers en las llamadas de beat ──────────────────── */

describe('SongStarter auth headers', () => {
  const API = 'http://localhost:8000/api';
  const SID = 'session-123';
  const BEAT_ID = 'abc123def456';

  beforeEach(() => {
    // Sesión autenticada: authHeaders() adjunta Authorization.
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-test' } },
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    mockGetSession.mockReset();
  });

  const stubFetch = (response: Response) => {
    const fetchMock = vi.fn().mockResolvedValue(response);
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  };

  it('createSession envía Authorization y POSTea /session/new', async () => {
    const fetchMock = stubFetch(
      new Response(JSON.stringify({ session_id: SID }), { status: 200 }),
    );
    await createSession();
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/session/new`,
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({
          'Content-Type': 'application/json',
          Authorization: 'Bearer tok-test',
        }),
        body: JSON.stringify({}),
      }),
    );
  });

  it('generateBeat envía Authorization', async () => {
    const fetchMock = stubFetch(
      new Response(
        JSON.stringify({
          beat_id: BEAT_ID,
          bpm: 120,
          scale: 'major',
          root_note: 'C',
          swing_amount: 0.3,
          duration: 8,
          output_path: '/tmp/mix.wav',
          stems: { kick: '/tmp/kick.wav' },
        }),
        { status: 200 },
      ),
    );
    await generateBeat(SID, { bpm: 120, scale: 'major', root_note: 'C' });
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/session/${SID}/beat/generate`,
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({
          'Content-Type': 'application/json',
          Authorization: 'Bearer tok-test',
        }),
      }),
    );
  });

  it('saveBeat envía Authorization', async () => {
    const fetchMock = stubFetch(
      new Response(JSON.stringify({ message: 'ok', beat_id: BEAT_ID }), {
        status: 200,
      }),
    );
    await saveBeat(SID, BEAT_ID, 'mi beat');
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/beat/save`,
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({
          'Content-Type': 'application/json',
          Authorization: 'Bearer tok-test',
        }),
      }),
    );
  });

  it('listBeats envía Authorization', async () => {
    const fetchMock = stubFetch(new Response(JSON.stringify([]), { status: 200 }));
    await listBeats();
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/beats`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer tok-test' }),
      }),
    );
  });

  it('getBeat envía Authorization', async () => {
    const fetchMock = stubFetch(
      new Response(JSON.stringify({ id: BEAT_ID }), { status: 200 }),
    );
    await getBeat(BEAT_ID);
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/beat/${BEAT_ID}`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer tok-test' }),
      }),
    );
  });

  it('deleteBeat envía Authorization y método DELETE', async () => {
    const fetchMock = stubFetch(
      new Response(JSON.stringify({ message: 'deleted' }), { status: 200 }),
    );
    await deleteBeat(BEAT_ID);
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/beat/${BEAT_ID}`,
      expect.objectContaining({
        method: 'DELETE',
        headers: expect.objectContaining({ Authorization: 'Bearer tok-test' }),
      }),
    );
  });

  it('fetchBeatAudioBlob envía Authorization y devuelve un Blob', async () => {
    const fetchMock = stubFetch(
      new Response('audio-bytes', {
        status: 200,
        headers: { 'content-type': 'audio/wav' },
      }),
    );
    const blob = await fetchBeatAudioBlob(SID, BEAT_ID);
    expect(blob.type).toBe('audio/wav');
    // Not blob.text(): jsdom's Blob, used on some Node versions, lacks it.
    expect(blob.size).toBe('audio-bytes'.length);
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/session/${SID}/beat/${BEAT_ID}/audio`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer tok-test' }),
      }),
    );
  });

  it('getSavedBeatAudioUrl envía Authorization y devuelve la URL firmada', async () => {
    const signed = { url: 'https://r2.example/beat.wav?sig=1', expires_in: 900 };
    const fetchMock = stubFetch(
      new Response(JSON.stringify(signed), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    expect(await getSavedBeatAudioUrl(BEAT_ID)).toEqual(signed);
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/beat/${BEAT_ID}/audio`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer tok-test' }),
      }),
    );
  });

  it('fetchBeatAudioBlob con stem appendea ?stem=', async () => {
    const fetchMock = stubFetch(
      new Response(new Blob(['x'], { type: 'audio/wav' }), { status: 200 }),
    );
    await fetchBeatAudioBlob(SID, BEAT_ID, 'kick');
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/session/${SID}/beat/${BEAT_ID}/audio?stem=kick`,
      expect.anything(),
    );
  });
});

/* ── Session/job ownership (master-remediation T1, S3) ─────────────────
 * The backend now answers session- and job-scoped routes only to their
 * owner, identified by the Supabase JWT bearer. Every such call must send
 * `Authorization: Bearer <token>` when signed in, and no Authorization at all
 * for an anonymous caller (anonymous sessions keep working).
 */
describe('session/job routes — Supabase bearer (ownership)', () => {
  const API = 'http://localhost:8000/api';
  const SID = 'session-123';
  const JOB = 'job-1';

  type Call = { name: string; url: string; run: () => Promise<unknown> };
  const drain = async (gen: AsyncGenerator<unknown>) => {
    for await (const _ of gen) void _;
  };
  const calls: Call[] = [
    { name: 'processAudio', url: `${API}/session/${SID}/process`, run: () => processAudio(SID, DEFAULT_PARAMS) },
    { name: 'resetSession', url: `${API}/session/${SID}/reset`, run: () => resetSession(SID) },
    { name: 'renderReference', url: `${API}/session/${SID}/reference/p1`, run: () => renderReference(SID, 'p1') },
    { name: 'splitStems', url: `${API}/session/${SID}/split`, run: () => splitStems(SID) },
    { name: 'listStems', url: `${API}/session/${SID}/stems`, run: () => listStems(SID) },
    { name: 'downloadStem', url: `${API}/session/${SID}/stem/drums`, run: () => downloadStem(SID, 'drums') },
    { name: 'fetchStemsManifest', url: `${API}/session/${SID}/stems-manifest`, run: () => fetchStemsManifest(SID) },
    { name: 'mixTracks', url: `${API}/session/${SID}/mix`, run: () => mixTracks(SID) },
    { name: 'submitMixJob', url: `${API}/jobs/mix/${SID}`, run: () => submitMixJob(SID) },
    { name: 'getMixJobState', url: `${API}/jobs/mix/${JOB}`, run: () => getMixJobState(JOB) },
    { name: 'submitAgentAnalyzeJob', url: `${API}/jobs/agent/${SID}/analyze`, run: () => submitAgentAnalyzeJob(SID) },
    { name: 'submitAgentJob', url: `${API}/jobs/agent/${SID}`, run: () => submitAgentJob(SID) },
    { name: 'getAgentJobStatus', url: `${API}/jobs/agent/${JOB}`, run: () => getAgentJobStatus(JOB) },
    { name: 'streamAgentJobEvents', url: `${API}/jobs/agent/${JOB}/events`, run: () => drain(streamAgentJobEvents(JOB)) },
    { name: 'chatWithBrik', url: `${API}/agent/chat`, run: () => chatWithBrik(SID, 'hola') },
    { name: 'downloadMastered', url: `${API}/session/${SID}/download/wav`, run: () => downloadMastered(SID, 'wav') },
  ];

  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    mockGetSession.mockReset();
    mockRefreshSession.mockReset();
    mockSignOut.mockReset();
    mockHref.href = '';
    URL.createObjectURL = vi.fn(() => 'blob:mock') as unknown as typeof URL.createObjectURL;
    fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    mockGetSession.mockReset();
  });

  const headersOf = (index = 0): Record<string, string> =>
    ((fetchMock.mock.calls[index][1] as RequestInit | undefined)?.headers ?? {}) as Record<string, string>;
  const urlOf = (index = 0): string => String(fetchMock.mock.calls[index][0]);

  it.each(calls)('$name sends Authorization: Bearer when signed in', async ({ url, run }) => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-owner' } } });
    await run().catch(() => undefined);
    expect(fetchMock).toHaveBeenCalled();
    expect(urlOf()).toBe(url);
    expect(headersOf().Authorization).toBe('Bearer tok-owner');
  });

  it.each(calls)('$name sends no Authorization for an anonymous caller', async ({ url, run }) => {
    mockGetSession.mockResolvedValue({ data: { session: null } });
    await run().catch(() => undefined);
    expect(fetchMock).toHaveBeenCalled();
    expect(urlOf()).toBe(url);
    expect(headersOf().Authorization).toBeUndefined();
    // Anonymous callers are never redirected to login by a session read.
    expect(mockHref.href).toBe('');
  });

  it('keeps the license header next to the bearer', async () => {
    sessionStorage.setItem('waveai_license_key', 'LIC-1');
    try {
      mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-owner' } } });
      await processAudio(SID, DEFAULT_PARAMS);
      expect(headersOf()).toMatchObject({
        'Content-Type': 'application/json',
        'X-License-Key': 'LIC-1',
        Authorization: 'Bearer tok-owner',
      });
    } finally {
      sessionStorage.removeItem('waveai_license_key');
    }
  });

  it('refreshes once and retries with the new token after a 401', async () => {
    mockGetSession
      .mockResolvedValueOnce({ data: { session: { access_token: 'tok-old' } } })
      .mockResolvedValue({ data: { session: { access_token: 'tok-new' } } });
    mockRefreshSession.mockResolvedValue({ data: { session: { access_token: 'tok-new' } } });
    fetchMock
      .mockResolvedValueOnce(new Response('{}', { status: 401 }))
      .mockResolvedValueOnce(new Response('{}', { status: 200 }));
    await listStems(SID);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(headersOf(0).Authorization).toBe('Bearer tok-old');
    expect(headersOf(1).Authorization).toBe('Bearer tok-new');
  });

  it('a foreign or missing session (404) surfaces as an error, not a redirect', async () => {
    mockGetSession.mockResolvedValue({ data: { session: { access_token: 'tok-other' } } });
    fetchMock.mockResolvedValue(new Response('{"detail":"Session not found"}', { status: 404 }));
    await expect(listStems(SID)).rejects.toThrow();
    expect(mockHref.href).toBe('');
  });
});

/**
 * H-01: an `sb-*-auth-token` left in localStorage by the previous identity must
 * never authenticate an upload. These tests inspect the headers actually
 * handed to XMLHttpRequest, not the mocked session lookup.
 */
describe('uploadAudio — getSession is the only identity source', () => {
  const STALE_KEY = 'sb-project-auth-token';
  const STALE_TOKEN = 'tok-user-a-stale';

  class XhrStub {
    static instances: XhrStub[] = [];
    upload = { onprogress: null as ((event: ProgressEvent) => void) | null };
    headers: Record<string, string> = {};
    responseType = '';
    withCredentials = false;
    status = 200;
    response: unknown = { session_id: SID };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;

    constructor() {
      XhrStub.instances.push(this);
    }

    open(): void {}

    setRequestHeader(name: string, value: string): void {
      this.headers[name] = value;
    }

    send(): void {
      void Promise.resolve().then(() => this.onload?.());
    }
  }

  beforeEach(() => {
    XhrStub.instances = [];
    mockGetSession.mockReset();
    mockSignOut.mockReset();
    mockRefreshSession.mockReset();
    mockHref.href = '';
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith('sb-')) localStorage.removeItem(key);
    }
    localStorage.setItem(STALE_KEY, JSON.stringify({ access_token: STALE_TOKEN }));
    vi.stubGlobal('XMLHttpRequest', XhrStub);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    localStorage.removeItem(STALE_KEY);
  });

  it('after switching to user B, the upload sends only B token and never reads localStorage', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-user-b' } },
    });
    const getItem = vi.spyOn(Storage.prototype, 'getItem');

    const session = await uploadAudio(new File(['x'], 'a.wav', { type: 'audio/wav' }));

    expect(session.session_id).toBe(SID);
    expect(XhrStub.instances).toHaveLength(1);
    expect(XhrStub.instances[0].headers.Authorization).toBe('Bearer tok-user-b');
    expect(JSON.stringify(XhrStub.instances[0].headers)).not.toContain(STALE_TOKEN);
    expect(getItem.mock.calls.some(([key]) => String(key).startsWith('sb-'))).toBe(false);
    expect(mockSignOut).not.toHaveBeenCalled();
  });

  it('with a valid A session, only A token is sent even with stale tokens stored', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-user-a' } },
    });

    await uploadAudio(new File(['x'], 'a.wav', { type: 'audio/wav' }));

    expect(XhrStub.instances).toHaveLength(1);
    expect(XhrStub.instances[0].headers.Authorization).toBe('Bearer tok-user-a');
    expect(XhrStub.instances[0].headers.Authorization).not.toBe(`Bearer ${STALE_TOKEN}`);
  });

  it('with a valid B session, only B token is sent even with stale tokens stored', async () => {
    mockGetSession.mockResolvedValue({
      data: { session: { access_token: 'tok-user-b' } },
    });

    await uploadAudio(new File(['x'], 'b.wav', { type: 'audio/wav' }));

    expect(XhrStub.instances).toHaveLength(1);
    expect(XhrStub.instances[0].headers.Authorization).toBe('Bearer tok-user-b');
    expect(XhrStub.instances[0].headers.Authorization).not.toBe(`Bearer ${STALE_TOKEN}`);
  });

  it.each([
    [
      'getSession returns null',
      () => mockGetSession.mockResolvedValue({ data: { session: null } }),
    ],
    [
      'getSession throws',
      () => mockGetSession.mockRejectedValue(new Error('Supabase unavailable')),
    ],
    [
      'session has no access_token',
      () => mockGetSession.mockResolvedValue({ data: { session: { user: { id: 'b' } } } }),
    ],
  ])('%s: no XHR is sent, recovery runs, stale token is never used', async (_name, arrange) => {
    arrange();
    // Reading any stored Supabase key would mean this path consulted a
    // previous user's token instead of the verified session.
    const getItem = vi.spyOn(Storage.prototype, 'getItem');
    const onProgress = vi.fn();

    const error = await uploadAudio(
      new File(['x'], 'a.wav', { type: 'audio/wav' }),
      onProgress,
    ).catch((err: unknown) => err);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(401);
    expect(XhrStub.instances).toHaveLength(0);
    expect(onProgress).not.toHaveBeenCalled();
    expect(mockRefreshSession).not.toHaveBeenCalled();
    expect(mockSignOut).toHaveBeenCalledTimes(1);
    expect(mockHref.href).toBe('/login');
    expect(
      getItem.mock.calls.some(([key]) => String(key).startsWith('sb-')),
    ).toBe(false);
  });
});
