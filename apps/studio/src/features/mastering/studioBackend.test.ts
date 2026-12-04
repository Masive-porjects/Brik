/**
 * studioBackend — one mastering API, two targets (Bloque 3B S3).
 *
 * A guest works on a demo session by its id; a signed-in user works on a
 * project and the client never learns a session id. The workflow and the
 * players talk to `studioBackend(target)` and do not branch themselves.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const projects = vi.hoisted(() => ({
  getProjectDsp: vi.fn(),
  processProject: vi.fn(),
  resetProject: vi.fn(),
  downloadProjectMaster: vi.fn(),
  renderProjectReference: vi.fn(),
}));
vi.mock('@/adapters/api/projects', () => projects);

const demo = vi.hoisted(() => ({
  getSession: vi.fn(),
  processAudio: vi.fn(),
  resetSession: vi.fn(),
  downloadMastered: vi.fn(),
  renderReference: vi.fn(),
  getProcessingProgress: vi.fn(),
}));
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  ...demo,
}));

import {
  projectStateToSession,
  studioBackend,
  targetOf,
} from '@/features/mastering/studioBackend';
import type { ProjectDspState } from '@/adapters/api/projects';

const STATE: ProjectDspState = {
  project_id: 'p-1',
  asset_id: 'a-1',
  status: 'completed',
  progress: 1,
  error: null,
  original_filename: 'toma.wav',
  reference_filename: null,
  analysis: null,
  verdict: null,
  parameters: { target_lufs_db: -14 },
  master_result: null,
  mastering_report: null,
  validation: null,
  reference_comparison: null,
  preset_masters: {
    fuego: {
      preset_id: 'fuego',
      source: 'original',
      status: 'completed',
      progress: 1,
      error: null,
      created_at: null,
      master_result: null,
      validation: null,
    },
    claridad: {
      preset_id: 'claridad',
      source: 'original',
      status: 'processing',
      progress: 0.4,
      error: null,
      created_at: null,
      master_result: null,
      validation: null,
    },
  },
  mix_status: 'none',
  mix_analysis: null,
  change_report: null,
  has_original: true,
  has_master: true,
  has_mix: false,
};

describe('projectStateToSession', () => {
  it('is a session view of the project with no session id and no paths', () => {
    const view = projectStateToSession(STATE);
    expect(view.session_id).toBe('');
    expect(view.project_id).toBe('p-1');
    expect(view.asset_id).toBe('a-1');
    expect(view.mastered_path).toBeTruthy();
    expect(view.original_path).toBeTruthy();
    expect(view.mix_path).toBeNull();
    expect(view.preset_masters?.fuego.output_path).toBeTruthy();
    expect(view.preset_masters?.claridad.output_path).toBeNull();
    expect(JSON.stringify(view)).not.toMatch(/r2_key|\/tmp|uploads\/|outputs\//);
  });

  it('a project without master has no master pointer', () => {
    const view = projectStateToSession({ ...STATE, has_master: false, has_original: false });
    expect(view.mastered_path).toBeNull();
    expect(view.original_path).toBeNull();
  });
});

describe('targetOf', () => {
  it('a project view targets the project, a demo session its id', () => {
    expect(targetOf(projectStateToSession(STATE))).toEqual({ mode: 'project', projectId: 'p-1' });
    expect(targetOf({ session_id: 's-1' } as never)).toEqual({ mode: 'demo', sessionId: 's-1' });
    expect(targetOf(null)).toBeNull();
  });
});

describe('studioBackend', () => {
  beforeEach(() => {
    Object.values(projects).forEach((fn) => fn.mockReset());
    Object.values(demo).forEach((fn) => fn.mockReset());
  });

  it('a project masters, resets and downloads through the project routes only', async () => {
    projects.processProject.mockResolvedValue(STATE);
    projects.resetProject.mockResolvedValue({ ...STATE, has_master: false });
    projects.downloadProjectMaster.mockResolvedValue(new Blob(['x']));
    const backend = studioBackend({ mode: 'project', projectId: 'p-1' });
    const signal = new AbortController().signal;

    const processed = await backend.process({ target_lufs_db: -14 } as never, {
      signal,
      presetId: 'fuego',
      source: 'original',
    });
    const reset = await backend.reset();
    await backend.download('wav', 'fuego');

    expect(projects.processProject).toHaveBeenCalledWith('p-1', { target_lufs_db: -14 }, {
      signal,
      presetId: 'fuego',
      source: 'original',
    });
    expect(processed.project_id).toBe('p-1');
    expect(reset.mastered_path).toBeNull();
    expect(projects.downloadProjectMaster).toHaveBeenCalledWith('p-1', 'wav', 'fuego');
    for (const fn of Object.values(demo)) expect(fn).not.toHaveBeenCalled();
  });

  it('a project reads its state and progress from /dsp', async () => {
    projects.getProjectDsp.mockResolvedValue({ ...STATE, status: 'processing', progress: 0.5 });
    const backend = studioBackend({ mode: 'project', projectId: 'p-1' });

    expect((await backend.read()).status).toBe('processing');
    expect(await backend.progress()).toEqual({ progress: 0.5, status: 'processing', error: null });
  });

  it('a project with no open session reads as an error the workflow can reopen', async () => {
    projects.getProjectDsp.mockResolvedValue(null);
    await expect(studioBackend({ mode: 'project', projectId: 'p-1' }).read()).rejects.toMatchObject({
      status: 409,
    });
  });

  it('project media are signed requests; demo media are session URLs', () => {
    const project = studioBackend({ mode: 'project', projectId: 'p-1' });
    expect(project.media('original')).toEqual({ projectId: 'p-1', kind: 'original' });
    expect(project.media('mastered', 'fuego', 'mix')).toEqual({
      projectId: 'p-1',
      kind: 'master',
      presetId: 'fuego',
      source: 'mix',
    });
    expect(project.media('mastered')).toEqual({ projectId: 'p-1', kind: 'master' });
    expect(project.media('reference', 'fuego')).toEqual({
      projectId: 'p-1',
      kind: 'reference',
      presetId: 'fuego',
    });

    const guest = studioBackend({ mode: 'demo', sessionId: 's-1' }, 'anonymous-demo');
    expect(guest.media('original')).toMatch(/\/session\/s-1\/audio\/original$/);
    expect(guest.media('mastered', 'fuego')).toMatch(/\/session\/s-1\/audio\/mastered\?preset_id=fuego$/);
  });

  it('a demo session keeps the session routes', async () => {
    demo.processAudio.mockResolvedValue({ session_id: 's-1' });
    demo.getProcessingProgress.mockResolvedValue({ progress: 1, status: 'completed', error: null });
    const guest = studioBackend({ mode: 'demo', sessionId: 's-1' }, 'anonymous-demo');

    await guest.process({} as never, { presetId: 'fuego', source: 'original' });
    await guest.progress();

    expect(demo.processAudio).toHaveBeenCalledWith('s-1', {}, undefined, 'fuego', 'original');
    expect(demo.getProcessingProgress).toHaveBeenCalledWith('s-1', 'anonymous-demo');
    for (const fn of Object.values(projects)) expect(fn).not.toHaveBeenCalled();
  });
});
