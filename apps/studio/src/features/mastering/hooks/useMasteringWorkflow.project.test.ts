/**
 * useMasteringWorkflow — a signed-in user masters a project (Bloque 3B S3b).
 *
 *  P1. Upload creates a project with its original, opens it and waits for the
 *      analysis on /dsp; no demo upload, no track row, no session id.
 *  P2. Mastering and presets go through the project routes (with the source).
 *  P3. Opening a project from the URL reads its state; nothing is stored in
 *      sessionStorage or IndexedDB.
 *  P4. Keeping the master chooses it in the project and downloads it.
 *  P5. A guest keeps the demo upload.
 */
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => {
  class ApiError extends Error {
    status: number;
    hasDetail: boolean;
    constructor(message: string, status: number, hasDetail = true) {
      super(message);
      this.status = status;
      this.hasDetail = hasDetail;
    }
  }
  return {
    ApiError,
    DEFAULT_PARAMS: {},
    getSession: vi.fn(),
    getProcessingProgress: vi.fn(),
    uploadAudio: vi.fn(),
    processAudio: vi.fn(),
    downloadMastered: vi.fn(),
    splitStems: vi.fn(),
    resetSession: vi.fn(),
    renderReference: vi.fn(),
    getAudioUrl: vi.fn(() => "demo-url"),
    getMixAudioUrl: vi.fn(() => "demo-mix-url"),
    getReferenceAudioUrl: vi.fn(() => "demo-ref-url"),
  };
});
vi.mock("@/adapters/api/projects", () => ({
  uploadOriginalToProject: vi.fn(),
  openProject: vi.fn(),
  getProjectDsp: vi.fn(),
  processProject: vi.fn(),
  resetProject: vi.fn(),
  chooseMaster: vi.fn(),
  setProjectGenre: vi.fn(),
  downloadProjectMaster: vi.fn(),
  renderProjectReference: vi.fn(),
  saveProjectMasterIntent: vi.fn(),
  loadProjectMasterIntent: vi.fn(),
}));
vi.mock("@/components/DeliveryPanel", () => ({ PLATFORM_DEFAULTS: {} }));
vi.mock("@/components/StemSplitter", () => ({ createDefaultStemState: () => ({}) }));
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ t: (_k: string, fallback?: string) => fallback ?? _k, locale: "es" }),
}));
vi.mock("@/features/auth/hooks/useAuth", () => ({ useAuth: () => mockUseAuth() }));
vi.mock("@/features/tracks", () => ({
  extractAudioMetadata: vi.fn(async () => ({ duration: 10, sampleRate: 44100, channels: 2, format: "wav" })),
  uploadOriginalToR2: vi.fn(),
  R2_PATH_PREFIX: "r2:",
  createTrackRecord: vi.fn(),
  updateTrackStatus: vi.fn(async () => undefined),
  uploadMasterAudio: vi.fn(),
  createMasterRecord: vi.fn(),
  clearTrackDraft: vi.fn(),
  getOriginalSignedUrl: vi.fn(),
  logTrackEvent: vi.fn(),
}));
type AutosaveProps = {
  saveKey: string | null;
  enabled?: boolean;
  save: (params: unknown, presetId: string | null) => Promise<void>;
};
const autosave = vi.hoisted(() => ({ props: null as AutosaveProps | null }));
vi.mock("./useAutosaveDraft", () => ({
  useAutosaveDraft: (props: unknown) => {
    autosave.props = props as AutosaveProps;
    return { autosaveStatus: "idle", forceSave: vi.fn() };
  },
}));
vi.mock("@/lib/idbStore", () => ({
  idbGetSession: vi.fn(async () => undefined),
  idbSetSession: vi.fn(async () => undefined),
  idbDelSession: vi.fn(async () => undefined),
  idbMigrateFromLocalStorage: vi.fn(async () => undefined),
}));

const { mockUseAuth } = vi.hoisted(() => ({ mockUseAuth: vi.fn() }));

import { processAudio, uploadAudio } from "@/lib/api";
import * as projects from "@/adapters/api/projects";
import { idbSetSession } from "@/lib/idbStore";
import { useMasteringWorkflow } from "./useMasteringWorkflow";

const PID = "p-1";
const ANALYSIS = { detected_genre: "pop", is_already_mastered: false, mastering_confidence: 0.1 };

function dsp(overrides: Record<string, unknown> = {}) {
  return {
    project_id: PID,
    asset_id: "a-1",
    status: "uploaded",
    progress: 1,
    error: null,
    original_filename: "toma.wav",
    reference_filename: null,
    analysis: ANALYSIS,
    verdict: null,
    parameters: {},
    master_result: null,
    mastering_report: null,
    validation: null,
    reference_comparison: null,
    preset_masters: {},
    mix_status: "none",
    mix_analysis: null,
    change_report: null,
    has_original: true,
    has_master: false,
    has_mix: false,
    ...overrides,
  };
}

const wav = () => new File([new Uint8Array([1, 2, 3])], "toma.wav", { type: "audio/wav" });

describe("signed-in user: the workflow works on a project", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sessionStorage.clear();
    mockUseAuth.mockReturnValue({ user: { id: "u-1" }, isLoading: false });
    vi.mocked(projects.uploadOriginalToProject).mockResolvedValue({ projectId: PID, assetId: "a-1" });
    vi.mocked(projects.openProject).mockResolvedValue({
      project_id: PID,
      asset_id: "a-1",
      status: "analyzing",
      reused: false,
    });
    vi.mocked(projects.getProjectDsp)
      .mockResolvedValueOnce(dsp({ status: "analyzing", analysis: null }) as never)
      .mockResolvedValue(dsp() as never);
    vi.mocked(projects.loadProjectMasterIntent).mockResolvedValue({ presetId: null, parameters: null });
  });
  afterEach(() => cleanup());

  it("P1: upload creates the project, opens it and waits for the analysis", async () => {
    const { result } = renderHook(() => useMasteringWorkflow());

    await act(async () => {
      await result.current.handleFileSelected(wav());
    });

    expect(projects.uploadOriginalToProject).toHaveBeenCalledTimes(1);
    expect(projects.openProject).toHaveBeenCalledWith(PID, "a-1");
    expect(result.current.session?.project_id).toBe(PID);
    expect(result.current.session?.session_id).toBe("");
    expect(result.current.session?.analysis).toEqual(ANALYSIS);
    expect(uploadAudio).not.toHaveBeenCalled();
  });

  it("P2: mastering and presets go through the project routes", async () => {
    vi.mocked(projects.processProject).mockResolvedValue(
      dsp({ status: "completed", has_master: true }) as never,
    );
    const { result } = renderHook(() => useMasteringWorkflow());
    await act(async () => {
      await result.current.handleFileSelected(wav());
    });

    await act(async () => {
      await result.current.handleProcess();
    });
    await act(async () => {
      await result.current.handlePresetSelect({} as never, "fuego");
    });

    const calls = vi.mocked(projects.processProject).mock.calls;
    expect(calls[0][0]).toBe(PID);
    expect(calls[0][2]).toMatchObject({ source: "original" });
    expect(calls[1][2]).toMatchObject({ presetId: "fuego" });
    expect(processAudio).not.toHaveBeenCalled();
    expect(result.current.session?.mastered_path).toBeTruthy();
  });

  it("P3: opening a project reads its state and stores no session pointer", async () => {
    vi.mocked(projects.openProject).mockResolvedValue({
      project_id: PID,
      asset_id: "a-1",
      status: "completed",
      reused: true,
    });
    vi.mocked(projects.getProjectDsp).mockReset().mockResolvedValue(dsp({ has_master: true }) as never);
    const { result } = renderHook(() => useMasteringWorkflow());

    await act(async () => {
      await result.current.handleOpenProject(PID, "a-1");
    });

    await waitFor(() => expect(result.current.session?.project_id).toBe(PID));
    expect(projects.openProject).toHaveBeenCalledWith(PID, "a-1");
    expect(sessionStorage.length).toBe(0);
    expect(idbSetSession).not.toHaveBeenCalled();
  });

  it("P6: opening a project restores the knobs and preset kept in its document", async () => {
    vi.mocked(projects.getProjectDsp).mockReset().mockResolvedValue(
      dsp({
        has_master: true,
        preset_masters: {
          fuego: {
            preset_id: "fuego",
            source: "original",
            status: "completed",
            progress: 1,
            error: null,
            created_at: null,
            master_result: null,
            validation: null,
          },
        },
      }) as never,
    );
    vi.mocked(projects.loadProjectMasterIntent).mockResolvedValue({
      presetId: "fuego",
      parameters: { target_lufs_db: -9.5 },
    });
    const { result } = renderHook(() => useMasteringWorkflow());

    await act(async () => {
      await result.current.handleOpenProject(PID);
    });

    expect(projects.loadProjectMasterIntent).toHaveBeenCalledWith(PID);
    expect(result.current.params.target_lufs_db).toBe(-9.5);
    expect(result.current.activePresetId).toBe("fuego");
  });

  it("P7: the open project autosaves its knobs and preset to its document", async () => {
    vi.mocked(projects.getProjectDsp).mockReset().mockResolvedValue(dsp() as never);
    vi.mocked(projects.saveProjectMasterIntent).mockResolvedValue(undefined);
    const { result } = renderHook(() => useMasteringWorkflow());

    await act(async () => {
      await result.current.handleOpenProject(PID);
    });

    await waitFor(() => expect(autosave.props?.saveKey).toBe(PID));
    expect(autosave.props?.enabled).toBe(true);
    await autosave.props?.save({ target_lufs_db: -11 } as never, "claridad");
    expect(projects.saveProjectMasterIntent).toHaveBeenCalledWith(
      PID,
      { target_lufs_db: -11 },
      "claridad",
    );
  });

  it("P8: an older library track never opens by its storage key: its project is in the list", async () => {
    const { result } = renderHook(() => useMasteringWorkflow());
    const track = {
      id: "t-1",
      storage_path: "r2:scope/projects/p-1/original/a-1.wav",
    } as never;

    await act(async () => {
      await result.current.handleLoadTrackProject(track);
    });

    expect(projects.openProject).not.toHaveBeenCalled();
    expect(result.current.errorModal?.message).toBe(
      "Esta canción ya está en tus proyectos: ábrela desde la lista de proyectos.",
    );
  });

  async function keepMaster() {
    vi.mocked(projects.getProjectDsp).mockReset().mockResolvedValue(
      dsp({
        status: "completed",
        has_master: true,
        preset_masters: {
          fuego: { preset_id: "fuego", source: "original", status: "completed", progress: 1, error: null, created_at: null, master_result: null, validation: null },
        },
      }) as never,
    );
    vi.mocked(projects.chooseMaster).mockResolvedValue({ id: "m-1" });
    vi.mocked(projects.downloadProjectMaster).mockResolvedValue(new Blob(["x"]));
    globalThis.URL.createObjectURL = vi.fn(() => "blob:x");
    globalThis.URL.revokeObjectURL = vi.fn();
    const { result } = renderHook(() => useMasteringWorkflow());
    await act(async () => {
      await result.current.handleOpenProject(PID);
    });
    act(() => result.current.setActivePresetId("fuego"));

    let kept: boolean | undefined;
    await act(async () => {
      kept = await result.current.handleConsolidateMaster({ format: "wav" });
    });
    return kept;
  }

  it("P4: keeping the master chooses it in the project and an admin downloads it", async () => {
    mockUseAuth.mockReturnValue({ user: { id: "u-1" }, isLoading: false, isAdmin: true });
    const kept = await keepMaster();

    expect(kept).toBe(true);
    expect(projects.chooseMaster).toHaveBeenCalledWith(PID, "fuego", "original");
    expect(projects.downloadProjectMaster).toHaveBeenCalledWith(PID, "wav", "fuego");
  });

  it("P4: a common user keeps the master without downloading it (role gating S3)", async () => {
    mockUseAuth.mockReturnValue({ user: { id: "u-1" }, isLoading: false, isAdmin: false });
    const kept = await keepMaster();

    expect(kept).toBe(true);
    expect(projects.chooseMaster).toHaveBeenCalledWith(PID, "fuego", "original");
    expect(projects.downloadProjectMaster).not.toHaveBeenCalled();
    expect(globalThis.URL.createObjectURL).not.toHaveBeenCalled();
  });

  it("editing the genre keeps it on the project and shows the analysis with it", async () => {
    mockUseAuth.mockReturnValue({ user: { id: "u-1" }, isLoading: false, isAdmin: false });
    vi.mocked(projects.getProjectDsp).mockReset().mockResolvedValue(dsp() as never);
    vi.mocked(projects.setProjectGenre).mockResolvedValue(
      dsp({
        analysis: { ...ANALYSIS, detected_genre: "electronic", genre_confidence: 1, genre_source: "user" },
      }) as never,
    );
    const { result } = renderHook(() => useMasteringWorkflow());
    await act(async () => {
      await result.current.handleOpenProject(PID);
    });

    await act(async () => {
      await result.current.handleGenreChange("electronic");
    });

    expect(projects.setProjectGenre).toHaveBeenCalledWith(PID, "electronic");
    expect(result.current.session?.analysis?.detected_genre).toBe("electronic");
    expect(result.current.session?.analysis?.genre_source).toBe("user");
  });
});

describe("guest: the demo upload stays", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseAuth.mockReturnValue({ user: null, isLoading: false });
  });
  afterEach(() => cleanup());

  it("P5: a guest uploads to a demo session and creates no project", async () => {
    vi.mocked(uploadAudio).mockRejectedValue(new Error("stop here"));
    const { result } = renderHook(() => useMasteringWorkflow());

    await act(async () => {
      await result.current.handleFileSelected(wav());
    });

    expect(uploadAudio).toHaveBeenCalledTimes(1);
    expect(projects.uploadOriginalToProject).not.toHaveBeenCalled();
  });
});

describe("Bloque 5B IA6: discarding the masters", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sessionStorage.clear();
    mockUseAuth.mockReturnValue({ user: { id: "u-1" }, isLoading: false });
    vi.mocked(projects.uploadOriginalToProject).mockResolvedValue({ projectId: PID, assetId: "a-1" });
    vi.mocked(projects.openProject).mockResolvedValue({ project_id: PID, asset_id: "a-1", status: "completed", reused: false });
    vi.mocked(projects.getProjectDsp).mockReset().mockResolvedValue(dsp() as never);
    vi.mocked(projects.loadProjectMasterIntent).mockResolvedValue({ presetId: null, parameters: null });
    vi.mocked(projects.processProject).mockResolvedValue(
      dsp({
        status: "completed",
        has_master: true,
        master_result: { integrated_lufs: -16.6 },
        mastering_report: { lufs_i: -16.6 },
        validation: { status: "warning" },
      }) as never,
    );
  });
  afterEach(() => cleanup());

  async function mastered() {
    const hook = renderHook(() => useMasteringWorkflow());
    await act(async () => {
      await hook.result.current.handleFileSelected(wav());
    });
    await act(async () => {
      await hook.result.current.handlePresetSelect({} as never, "fuego");
    });
    return hook;
  }

  it("clears the old master readings and the preset cache", async () => {
    vi.mocked(projects.resetProject).mockResolvedValue(dsp() as never);
    const { result } = await mastered();
    expect(result.current.session?.master_result).toBeTruthy();

    await act(async () => {
      await result.current.handleReset();
    });

    expect(result.current.session?.master_result ?? null).toBeNull();
    expect(result.current.session?.mastering_report ?? null).toBeNull();
    expect(result.current.session?.validation ?? null).toBeNull();
    await act(async () => {
      await result.current.handlePresetSelect({} as never, "fuego");
    });
    // Served again by the backend, never from the discarded cache.
    expect(vi.mocked(projects.processProject)).toHaveBeenCalledTimes(2);
  });

  it("keeps everything and says so when the reset fails", async () => {
    vi.mocked(projects.resetProject).mockRejectedValue(new Error("offline"));
    const { result } = await mastered();

    await act(async () => {
      await result.current.handleReset();
    });

    expect(result.current.activePresetId).toBe("fuego");
    expect(result.current.session?.master_result).toBeTruthy();
    expect(result.current.error).toBeTruthy();
  });
});
