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
  getMixJobState,
  mixJobBody,
  submitMixJob,
  getStemUrl,
  splitStems,
  chatWithBrik,
  fetchStemsManifest,
  getAgentJobStatus,
  streamAgentJobEvents,
  submitAgentJob,
  type AgentJobState,
  type ChatMessage,
  type ChatResponse,
  type StemSplitResult,
  type MixJobOptions,
  type MixJobState,
  getAudioUrl,
  getMixAudioUrl,
  getProcessingProgress,
  getReferenceAudioUrl,
  getSession,
  processAudio,
  renderReference,
  resetSession,
  uploadReferenceFile,
  type MasteringParameters,
  type ProcessingProgress,
  type SessionData,
  type SessionIdentity,
} from "@/lib/api";
import {
  downloadProjectMaster,
  getProjectDsp,
  getProjectJob,
  getMediaUrl,
  chatByProject,
  listProjectStems,
  submitProjectAgent,
  splitProject,
  submitProjectSessionMix,
  processProject,
  renderProjectReference,
  resetProject,
  uploadProjectReference,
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
  /** Upload the reference to master against; resolves to its filename. */
  uploadReference(file: File): Promise<string>;
  media(kind: StudioMediaKind, presetId?: string, source?: MasterSource): MediaLocator;
  /** Queue a mix of what is open; poll it with {@link mixJobState}. */
  submitMix(options: MixJobOptions, signal?: AbortSignal): Promise<{ job_id: string }>;
  mixJobState(jobId: string, signal?: AbortSignal): Promise<MixJobState>;
  /** Separate what is open into stems. A project's result names the stems
   *  only (no paths); play one with {@link stemMedia}. */
  splitStems(): Promise<StemSplitResult>;
  stemMedia(stem: string): MediaLocator;
  /** Client-side key of what is open (agent chat and stems in the store). */
  storeKey: string;
  submitAgent(
    prompt: string,
    decision: AgentDecision,
    signal?: AbortSignal,
  ): Promise<{ job_id: string }>;
  agentJobState(jobId: string, signal?: AbortSignal): Promise<AgentJobState>;
  /** Live agent snapshots (SSE), or null where only polling exists. */
  agentEvents(jobId: string, signal?: AbortSignal): AsyncGenerator<AgentJobState> | null;
  chat(message: string, history?: ChatMessage[], signal?: AbortSignal): Promise<ChatResponse>;
  /** The stems that can be played now, by name. */
  stems(): Promise<string[]>;
  /** Make the stems an agent run left on disk playable (a project stores them). */
  publishStems(): Promise<void>;
  /** A URL a plain player can load as is (a project's is signed). */
  playableUrl(locator: MediaLocator): Promise<string>;
}

export type AgentDecision = "auto" | "mix_then_master" | "master_only";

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
    reference_filename: state.reference_filename,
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
    submitMix: (options, signal) =>
      submitProjectSessionMix(projectId, mixJobBody(options), signal),
    mixJobState: (jobId, signal) => getProjectJob<MixJobState>(projectId, jobId, signal),
    splitStems: async () => {
      const split = await splitProject(projectId);
      return {
        session_id: "",
        status: split.status,
        stems: Object.fromEntries(split.stems.map((name) => [name, name])),
        sample_rate: split.sample_rate ?? 0,
        duration_seconds: split.duration_seconds ?? 0,
      };
    },
    stemMedia: (stem) => ({ projectId, kind: "stem", stem }),
    storeKey: `project:${projectId}`,
    submitAgent: (prompt, decision, signal) => {
      const body: { prompt?: string; decision?: string } = {};
      const clean = prompt.trim();
      if (clean) body.prompt = clean;
      if (decision) body.decision = decision;
      return submitProjectAgent(projectId, body, signal);
    },
    agentJobState: (jobId, signal) => getProjectJob<AgentJobState>(projectId, jobId, signal),
    agentEvents: () => null,
    chat: (message, history, signal) => chatByProject(projectId, message, history, signal),
    stems: async () => (await listProjectStems(projectId)).stems,
    publishStems: async () => {
      await splitProject(projectId);
    },
    playableUrl: async (locator) => {
      if (typeof locator === "string") return locator;
      const { projectId: id, ...query } = locator;
      return (await getMediaUrl(id, query)).url;
    },
    renderReference: async (presetId) => {
      await renderProjectReference(projectId, presetId);
    },
    uploadReference: async (file) =>
      (await uploadProjectReference(projectId, file)).reference_filename ?? file.name,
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
    uploadReference: (file) => uploadReferenceFile(sessionId, file),
    reset: (signal) => resetSession(sessionId, signal),
    progress: () => getProcessingProgress(sessionId, identity),
    download: (format, presetId) => downloadMastered(sessionId, format, presetId),
    submitMix: (options, signal) => submitMixJob(sessionId, options, signal),
    mixJobState: (jobId, signal) => getMixJobState(jobId, signal),
    splitStems: () => splitStems(sessionId),
    stemMedia: (stem) => getStemUrl(sessionId, stem),
    storeKey: sessionId,
    submitAgent: (prompt, decision, signal) => submitAgentJob(sessionId, prompt, decision, signal),
    agentJobState: (jobId, signal) => getAgentJobStatus(jobId, signal),
    agentEvents: (jobId, signal) => streamAgentJobEvents(jobId, signal),
    chat: (message, history, signal) => chatWithBrik(sessionId, message, history, signal),
    stems: async () => {
      const manifest = await fetchStemsManifest(sessionId);
      return Object.entries(manifest.stems)
        // Six-stem instruments (Bloque 6 Q1) are PART of "other": the engine
        // takes the four canonical stems only, or it would play them twice.
        .filter(([, entry]) => entry.exists && !entry.part_of)
        .map(([name]) => name);
    },
    // A demo session serves its stems from disk: nothing to publish.
    publishStems: async () => {},
    playableUrl: async (locator) => {
      if (typeof locator !== "string") throw new Error("A demo session has no signed media");
      return locator;
    },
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
