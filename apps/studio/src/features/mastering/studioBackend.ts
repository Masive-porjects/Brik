/**
 * One mastering API over two targets (Bloque 3B S3, Strategy).
 *
 * - `demo`: a guest's anonymous session, addressed by its id (decision 4: a
 *   guest has no project and nothing is saved).
 * - `project`: a signed-in user's project. The backend resolves the project
 *   session from the id and the bearer; the client never learns a session id,
 *   a track id or a storage key.
 *
 * The workflow and the players call `studioBackend(target)` and never branch
 * on the mode themselves.
 */

import {
  ApiError,
  downloadMastered,
  getAudioUrl,
  getMixAudioUrl,
  getProcessingProgress,
  getReferenceAudioUrl,
  getSession,
  processAudio,
  renderReference,
  resetSession,
  type MasteringParameters,
  type ProcessingProgress,
  type SessionData,
  type SessionIdentity,
} from "@/lib/api";
import {
  downloadProjectMaster,
  getProjectDsp,
  processProject,
  renderProjectReference,
  resetProject,
  type MasterSource,
  type ProjectDspState,
} from "@/adapters/api/projects";
import type { MediaLocator } from "@/adapters/api/useMediaSrc";
import { hasCompletedMix, isPresetCompleted } from "@/lib/audioUtils";
import type { SignedMediaRequest } from "@/adapters/api/useSignedMediaUrl";

export type StudioTarget =
  | { mode: "demo"; sessionId: string }
  | { mode: "project"; projectId: string };


export type { MediaLocator };

export type StudioMediaKind = "original" | "mastered" | "reference" | "mix";

export interface ProcessOptions {
  signal?: AbortSignal;
  presetId?: string;
  source?: MasterSource;
}

export interface StudioBackend {
  readonly target: StudioTarget;
  read(): Promise<SessionData>;
  process(params: MasteringParameters, opts?: ProcessOptions): Promise<SessionData>;
  reset(signal?: AbortSignal): Promise<SessionData>;
  progress(): Promise<ProcessingProgress>;
  download(format: "wav" | "mp3", presetId?: string): Promise<Blob>;
  renderReference(presetId: string): Promise<void>;
  media(kind: StudioMediaKind, presetId?: string, source?: MasterSource): MediaLocator;
}

/**
 * Marks a file the project has on the server. The view keeps the session's
 * `*_path` fields as "is there a file" flags; it never carries a real path.
 */
export const PROJECT_FILE = "project";

/** The project's DSP state as the `SessionData` the Studio renders. */
export function projectStateToSession(state: ProjectDspState): SessionData {
  const presetMasters: NonNullable<SessionData["preset_masters"]> = {};
  for (const [id, entry] of Object.entries(state.preset_masters)) {
    presetMasters[id] = {
      preset_id: entry.preset_id,
      status: entry.status,
      progress: entry.progress,
      output_path: entry.status === "completed" ? PROJECT_FILE : null,
      master_result: (entry.master_result ?? null) as never,
    };
  }
  return {
    session_id: "",
    project_id: state.project_id,
    asset_id: state.asset_id,
    status: state.status as SessionData["status"],
    progress: state.progress,
    error: state.error,
    original_filename: state.original_filename,
    original_path: state.has_original ? PROJECT_FILE : null,
    mastered_path: state.has_master ? PROJECT_FILE : null,
    mix_path: state.has_mix ? PROJECT_FILE : null,
    analysis: state.analysis as SessionData["analysis"],
    parameters: state.parameters as unknown as MasteringParameters,
    master_result: state.master_result as SessionData["master_result"],
    validation: state.validation as SessionData["validation"],
    mastering_report: state.mastering_report as SessionData["mastering_report"],
    mix_analysis: state.mix_analysis as SessionData["mix_analysis"],
    mix_status: state.mix_status as SessionData["mix_status"],
    preset_masters: presetMasters,
  };
}

/** The target a session view belongs to (null without one). */
export function targetOf(session: SessionData | null | undefined): StudioTarget | null {
  if (!session) return null;
  if (session.project_id) return { mode: "project", projectId: session.project_id };
  return session.session_id ? { mode: "demo", sessionId: session.session_id } : null;
}

function projectBackend(projectId: string): StudioBackend {
  const read = async (): Promise<SessionData> => {
    const state = await getProjectDsp(projectId);
    if (!state) throw new ApiError("Project session is not open", 409);
    return projectStateToSession(state);
  };
  return {
    target: { mode: "project", projectId },
    read,
    process: async (params, opts = {}) =>
      projectStateToSession(
        await processProject(projectId, params as unknown as Record<string, unknown>, opts),
      ),
    reset: async (signal) => projectStateToSession(await resetProject(projectId, signal)),
    progress: async () => {
      const state = await read();
      return { progress: state.progress ?? 0, status: state.status, error: state.error };
    },
    download: (format, presetId) => downloadProjectMaster(projectId, format, presetId),
    renderReference: async (presetId) => {
      await renderProjectReference(projectId, presetId);
    },
    media: (kind, presetId, source) => {
      const request: SignedMediaRequest = {
        projectId,
        kind: kind === "mastered" ? "master" : kind,
      };
      if (presetId && kind !== "original" && kind !== "mix") request.presetId = presetId;
      if (source && kind === "mastered") request.source = source;
      return request;
    },
  };
}

function demoBackend(sessionId: string, identity: SessionIdentity): StudioBackend {
  return {
    target: { mode: "demo", sessionId },
    read: () => getSession(sessionId, identity),
    process: (params, opts = {}) =>
      processAudio(sessionId, params, opts.signal, opts.presetId, opts.source),
    reset: (signal) => resetSession(sessionId, signal),
    progress: () => getProcessingProgress(sessionId, identity),
    download: (format, presetId) => downloadMastered(sessionId, format, presetId),
    renderReference: async (presetId) => {
      await renderReference(sessionId, presetId);
    },
    media: (kind, presetId) => {
      if (kind === "mix") return getMixAudioUrl(sessionId);
      if (kind === "reference") return getReferenceAudioUrl(sessionId, presetId ?? "");
      return getAudioUrl(sessionId, kind, presetId);
    },
  };
}

export function studioBackend(
  target: StudioTarget,
  identity: SessionIdentity = "authenticated",
): StudioBackend {
  return target.mode === "project"
    ? projectBackend(target.projectId)
    : demoBackend(target.sessionId, identity);
}

/** The backend of a session view (demo id or project), or null. */
export function studioForSession(
  session: SessionData | null | undefined,
  identity: SessionIdentity = "authenticated",
): StudioBackend | null {
  const target = targetOf(session);
  return target ? studioBackend(target, identity) : null;
}

/**
 * What the A/B player plays: the original, and the master of the active
 * preset (or of the user's own parameters) once it is rendered. The master
 * of a project is asked by the source it was rendered from.
 */
export function playerSources(
  session: SessionData,
  activePresetId: string | null,
): { studio: StudioBackend | null; original: MediaLocator | null; mastered: MediaLocator | null } {
  const studio = studioForSession(session);
  if (!studio) return { studio: null, original: null, mastered: null };
  const source: MasterSource = hasCompletedMix(session) ? "mix" : "original";
  return {
    studio,
    original: studio.media("original"),
    mastered: isPresetCompleted(session, activePresetId)
      ? studio.media("mastered", activePresetId ?? undefined, source)
      : null,
  };
}
