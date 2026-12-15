/**
 * Project-scoped API (Bloque 3B, F2–F8): the Studio drives a signed-in user's
 * work by project and asset id. Nothing here names a DSP session, a track id
 * or a storage key: the backend resolves the caller's project session from
 * `{projectId}` and the bearer (`/api/projects/{id}/...`).
 *
 * Guests have no project (decision 4): they keep the demo session routes in
 * `client.ts`.
 */

import {
  ApiError,
  apiRequest,
  completeAsset,
  createProject,
  presignAsset,
  getProjectDocument,
  putProjectDocument,
  type MasterIntent,
  type MasteringParameters,
  type MasteringReport,
  type ChatMessage,
  type ChatResponse,
} from "./client";
import { API_BASE } from "./config";

export type MasterSource = "original" | "mix";
export type MediaKind = "original" | "master" | "mix" | "reference" | "stem";

/** One preset's master as the project state shows it (no path, no key). */
export interface ProjectPresetMaster {
  preset_id: string;
  source: MasterSource;
  status: string;
  progress: number;
  error: string | null;
  created_at: number | null;
  master_result: Record<string, unknown> | null;
  validation: Record<string, unknown> | null;
}

/** `GET /projects/{id}/dsp`: the project's DSP state, whitelisted by the backend. */
export interface ProjectDspState {
  project_id: string;
  asset_id: string | null;
  status: string;
  progress: number;
  error: string | null;
  original_filename: string | null;
  reference_filename: string | null;
  analysis: Record<string, unknown> | null;
  verdict: Record<string, unknown> | null;
  parameters: Record<string, unknown>;
  master_result: Record<string, unknown> | null;
  mastering_report: Record<string, unknown> | null;
  validation: Record<string, unknown> | null;
  reference_comparison: Record<string, unknown> | null;
  preset_masters: Record<string, ProjectPresetMaster>;
  mix_status: string;
  mix_analysis: Record<string, unknown> | null;
  change_report: Record<string, unknown> | null;
  has_original: boolean;
  has_master: boolean;
  has_mix: boolean;
}

/** `POST /projects/{id}/session`. */
export interface OpenedProject {
  project_id: string;
  asset_id: string;
  status: string;
  reused: boolean;
}

/** A signed media URL; `expires_in` is in seconds. */
export interface SignedMedia {
  url: string;
  expires_in: number;
}

export interface MediaQuery {
  kind?: MediaKind;
  presetId?: string;
  source?: MasterSource;
  assetId?: string;
  /** With `kind: "stem"`: which stem (drums, bass, other, vocals). */
  stem?: string;
  /** Sign it as an attachment (the browser saves the file, it does not play it). */
  download?: boolean;
}

/** A project's job, as `GET /projects/{id}/jobs` lists it. */
export interface ProjectJob {
  job_id: string;
  kind: string;
  status: string;
}

/** What the browser could read of the file before uploading it. */
export interface OriginalMeta {
  duration?: number;
  sampleRate?: number;
  channels?: number;
  format?: string;
}

/** Answer of the job submit routes: polled by project. */
export interface SubmittedProjectJob {
  job_id: string;
  status: string;
  poll_url: string;
}

const projectUrl = (projectId: string, path = ""): string =>
  `${API_BASE}/projects/${encodeURIComponent(projectId)}${path}`;

const jsonInit = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

/** Hex SHA-256 of the file's bytes: the asset's `media_hash`. */
export async function sha256Hex(file: Blob): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

/**
 * Create a project and upload `file` as its original: presign, PUT straight
 * to storage (no bearer leaves for the storage host), then confirm with the
 * size and `media_hash`.
 */
export async function uploadOriginalToProject(
  file: File,
  opts: {
    projectName?: string;
    meta?: OriginalMeta;
    signal?: AbortSignal;
    onProgress?: (pct: number) => void;
  } = {},
): Promise<{ projectId: string; assetId: string }> {
  const name = opts.projectName ?? file.name.replace(/\.[^/.]+$/, "");
  const project = await createProject(name);
  return addOriginalToProject(project.id, file, opts);
}

/** Upload `file` as one more original of project `projectId`: presign, PUT, confirm. */
export async function addOriginalToProject(
  projectId: string,
  file: File,
  opts: { meta?: OriginalMeta; signal?: AbortSignal; onProgress?: (pct: number) => void } = {},
): Promise<{ projectId: string; assetId: string }> {
  const presigned = await presignAsset(projectId, {
    kind: "original",
    originalFilename: file.name,
    contentType: file.type || "audio/wav",
  });
  const put = await fetch(presigned.putUrl, {
    method: "PUT",
    headers: { "Content-Type": presigned.contentType },
    body: file,
    signal: opts.signal,
  });
  if (!put.ok) {
    throw new ApiError(`Upload failed with status ${put.status}`, put.status, false);
  }
  opts.onProgress?.(90);
  const ext = file.name.includes(".") ? file.name.split(".").pop()?.toLowerCase() : undefined;
  await completeAsset(projectId, presigned.assetId, {
    durationSeconds: opts.meta?.duration || undefined,
    sampleRate: opts.meta?.sampleRate || undefined,
    channels: opts.meta?.channels || undefined,
    format: opts.meta?.format || ext,
    sizeBytes: file.size,
    mediaHash: await sha256Hex(file),
  });
  opts.onProgress?.(100);
  return { projectId, assetId: presigned.assetId };
}

/** Open (or reuse) the project's DSP session on `assetId` (default: newest original). */
export async function openProject(projectId: string, assetId?: string): Promise<OpenedProject> {
  const res = await apiRequest(
    projectUrl(projectId, "/session"),
    jsonInit("POST", assetId ? { asset_id: assetId } : {}),
  );
  return res.json();
}

/** The project's DSP state; `null` when no session is open (409 `session_not_open`). */
export async function getProjectDsp(projectId: string): Promise<ProjectDspState | null> {
  try {
    const res = await apiRequest(projectUrl(projectId, "/dsp"));
    return await res.json();
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) return null;
    throw err;
  }
}

/** Master the project's audio with `params`, optionally as preset `presetId`. */
export async function processProject(
  projectId: string,
  params: Record<string, unknown>,
  opts: { presetId?: string; source?: MasterSource; signal?: AbortSignal } = {},
): Promise<ProjectDspState> {
  const query = new URLSearchParams();
  if (opts.presetId) query.set("preset_id", opts.presetId);
  if (opts.source) query.set("source", opts.source);
  const qs = query.toString();
  const res = await apiRequest(
    projectUrl(projectId, `/dsp/process${qs ? `?${qs}` : ""}`),
    { ...jsonInit("POST", params), signal: opts.signal },
  );
  return res.json();
}

/** Upload the reference to master the project against (master-quality-pass S4). */
export async function uploadProjectReference(
  projectId: string,
  file: File,
): Promise<ProjectDspState> {
  const form = new FormData();
  form.append("file", file);
  const res = await apiRequest(projectUrl(projectId, "/dsp/reference-file"), {
    method: "POST",
    body: form,
  });
  return res.json();
}

/** Drop the project session's master (back to the analysed original). */
export async function resetProject(
  projectId: string,
  signal?: AbortSignal,
): Promise<ProjectDspState> {
  const res = await apiRequest(projectUrl(projectId, "/dsp/reset"), {
    ...jsonInit("POST"),
    signal,
  });
  return res.json();
}

/** The open session's master (or preset `presetId`) as a file, via the bearer. */
export async function downloadProjectMaster(
  projectId: string,
  format: "wav" | "mp3",
  presetId?: string,
): Promise<Blob> {
  const qs = presetId ? `?preset_id=${encodeURIComponent(presetId)}` : "";
  const res = await apiRequest(projectUrl(projectId, `/dsp/download/${format}${qs}`));
  return res.blob();
}

/** One track of a project album, named by its asset id (Bloque 3B S7). */
export interface ProjectAlbumTrack {
  asset_id: string;
  [field: string]: unknown;
}

export interface ProjectAlbumResult<T extends ProjectAlbumTrack = ProjectAlbumTrack> {
  target_base_lufs_db: number;
  lra_median_lu: number | null;
  tracks: T[];
}

/** How the verdict routes a track: mix first, or straight to the master. */
export type AlbumRecommendedPath = "mix_then_master" | "master_only";

/** One album track's own analysis and verdict, as negotiate answers it. */
export interface AlbumTrackAnalysis {
  integrated_lufs: number | null;
  true_peak_dbtp: number | null;
  /** The genre in charge: the user's pick or the detector's guess. */
  genre: string | null;
  genre_source: "detected" | "user";
  /** The detector's own guess, kept even when the user picked another genre. */
  auto_genre: string | null;
  is_already_mastered: boolean;
  needs_mix: boolean;
  recommended_path: AlbumRecommendedPath;
}

/** One track of `negotiateProjectAlbum`: its loudness, its target and its analysis. */
export interface ProjectAlbumNegotiationTrack extends ProjectAlbumTrack {
  track_number: number;
  input_lufs_db: number | null;
  input_true_peak_dbtp: number | null;
  input_lra_lu: number | null;
  negotiated_target_lufs_db: number | null;
  offset_db: number | null;
  /** `null` when the track was not measured. */
  analysis: AlbumTrackAnalysis | null;
}

/** One track of `processProjectAlbum`: what its master measures. */
export interface ProjectAlbumProcessTrack extends ProjectAlbumTrack {
  original_filename: string | null;
  negotiated_target_lufs_db: number | null;
  output_lufs_db: number | null;
  output_lra_lu: number | null;
  output_crest_db: number | null;
  output_true_peak_dbtp: number | null;
  lufs_deviation_db: number | null;
  within_tolerance: boolean;
  warnings: string[];
  /** What was mastered: the track's mix when it has one, otherwise its original. */
  source?: MasterSource;
  /** How the engine delivered this master; `null` when the track failed. */
  mastering_report?: MasteringReport | null;
}

export interface ProjectAlbumRequest {
  assetIds: string[];
  targetLufsDb?: number;
  /**
   * Mastering only: the whole album's LRA median (from negotiate) when only
   * part of the album is mastered, so its offsets stay relative to the album.
   */
  lraMedianLu?: number;
}

const albumBody = (req: ProjectAlbumRequest) => ({
  asset_ids: req.assetIds,
  ...(req.targetLufsDb === undefined ? {} : { target_lufs_db: req.targetLufsDb }),
  ...(req.lraMedianLu === undefined ? {} : { lra_median_lu: req.lraMedianLu }),
});

/** Measure every track of the album and negotiate its target, by asset. */
export async function negotiateProjectAlbum<T extends ProjectAlbumTrack = ProjectAlbumTrack>(
  projectId: string,
  req: ProjectAlbumRequest,
): Promise<ProjectAlbumResult<T>> {
  const res = await apiRequest(projectUrl(projectId, "/album/negotiate"), jsonInit("POST", albumBody(req)));
  return res.json();
}

/** Master every track of the album toward its negotiated target, by asset. */
export async function processProjectAlbum<T extends ProjectAlbumTrack = ProjectAlbumTrack>(
  projectId: string,
  req: ProjectAlbumRequest,
): Promise<ProjectAlbumResult<T>> {
  const res = await apiRequest(projectUrl(projectId, "/album/process"), jsonInit("POST", albumBody(req)));
  return res.json();
}

/** One mastered album track as a file, by its asset id. */
export async function downloadProjectAlbumTrack(
  projectId: string,
  assetId: string,
  format: "wav" | "mp3",
): Promise<Blob> {
  const res = await apiRequest(
    projectUrl(projectId, `/album/download/${encodeURIComponent(assetId)}/${format}`),
  );
  return res.blob();
}

/** What can be heard of one album track: its album master, its delivered mix or its original. */
export type AlbumMedium = "master" | "mix" | "original";

/**
 * A signed, short-lived PLAYBACK URL of one album track, by its asset id: its
 * master unless `kind` asks for its mix or original. Open to every owner:
 * listening is not downloading (S2, S6; album-mix-master-steps S3).
 */
export async function getAlbumTrackMediaUrl(
  projectId: string,
  assetId: string,
  kind?: AlbumMedium,
): Promise<SignedMedia> {
  const query = kind ? `?kind=${kind}` : "";
  const res = await apiRequest(projectUrl(projectId, `/album/media/${encodeURIComponent(assetId)}${query}`));
  return res.json();
}

/** Render the "Crudo" reference of preset `presetId`; play it via `getMediaUrl(kind=reference)`. */
export async function renderProjectReference(
  projectId: string,
  presetId: string,
): Promise<Record<string, unknown>> {
  const res = await apiRequest(
    projectUrl(projectId, `/dsp/reference/${encodeURIComponent(presetId)}`),
    jsonInit("POST"),
  );
  return res.json();
}

/** Keep preset `presetId` (of `source`) as the project's durable master. */
export async function chooseMaster(
  projectId: string,
  presetId: string,
  source: MasterSource = "original",
): Promise<Record<string, unknown>> {
  const res = await apiRequest(
    projectUrl(projectId, "/masters"),
    jsonInit("POST", { preset_id: presetId, source }),
  );
  return res.json();
}

/**
 * Keep the genre the user picked on the project, or `"auto"` to follow the
 * detector again. The answer is the session state with the genre applied.
 */
export async function setProjectGenre(
  projectId: string,
  genre: string,
): Promise<ProjectDspState> {
  const res = await apiRequest(projectUrl(projectId, "/genre"), jsonInit("PUT", { genre }));
  return res.json();
}

/**
 * A signed, short-lived URL of a project's media (asset or session render).
 * `download` signs it as an attachment through the admin-only route: a
 * common user listens but downloads nothing (role gating S3).
 */
export async function getMediaUrl(projectId: string, query: MediaQuery): Promise<SignedMedia> {
  const params = new URLSearchParams();
  if (query.kind) params.set("kind", query.kind);
  if (query.presetId) params.set("preset_id", query.presetId);
  if (query.source) params.set("source", query.source);
  if (query.assetId) params.set("asset_id", query.assetId);
  if (query.stem) params.set("stem", query.stem);
  const route = query.download ? "/media/download" : "/media";
  const res = await apiRequest(projectUrl(projectId, `${route}?${params.toString()}`));
  return res.json();
}

/** The stems of a project, by name: no paths, no keys. */
export interface ProjectSplit {
  status: "completed";
  stems: string[];
  sample_rate: number | null;
  duration_seconds: number | null;
}

const DOCUMENT_PRESETS: ReadonlySet<string> = new Set([
  "universal",
  "fuego",
  "claridad",
  "cinta",
  "natural",
  "espacial",
  "cinematico",
  "empuje",
]);

/** What the Studio keeps of a project's master between visits. */
export interface ProjectMasterIntent {
  presetId: string | null;
  parameters: Partial<MasteringParameters> | null;
}

/** Keep the knobs and the chosen preset in the project document
 *  (`master_intent`), with optimistic concurrency: on a version conflict the
 *  document is read again and the write retried once. The rest of the
 *  document is kept as it is. */
export async function saveProjectMasterIntent(
  projectId: string,
  params: MasteringParameters,
  presetId: string | null,
): Promise<void> {
  const presetIdForDoc = (
    presetId && DOCUMENT_PRESETS.has(presetId) ? presetId : null
  ) as MasterIntent["preset_id"];
  for (let attempt = 0; ; attempt += 1) {
    const current = await getProjectDocument(projectId);
    try {
      await putProjectDocument(projectId, {
        expected_version: current.version,
        document: {
          ...current.document,
          master_intent: {
            ...current.document.master_intent,
            preset_id: presetIdForDoc,
            parameters: { ...params },
          },
          updated_by: "user",
        },
      });
      return;
    } catch (err) {
      if (attempt === 0 && err instanceof ApiError && err.status === 409) continue;
      throw err;
    }
  }
}

/** The knobs and preset kept for a project, as the last visit left them. */
export async function loadProjectMasterIntent(projectId: string): Promise<ProjectMasterIntent> {
  const { document } = await getProjectDocument(projectId);
  const intent = document.master_intent;
  return {
    presetId: intent?.preset_id ?? null,
    parameters: (intent?.parameters as Partial<MasteringParameters> | null | undefined) ?? null,
  };
}

/** Copy a saved beat ("Mis beats") into a project as its original. The beat
 *  stays in "Mis beats"; the answer is the new asset (no storage key). */
export async function attachBeatToProject(
  projectId: string,
  beatId: string,
): Promise<{ id: string }> {
  const res = await apiRequest(
    projectUrl(projectId, "/assets/from-beat"),
    jsonInit("POST", { beat_id: beatId }),
  );
  return res.json();
}

/** The stems of a project already in storage, playable by name. */
export async function listProjectStems(projectId: string): Promise<{ stems: string[] }> {
  const res = await apiRequest(projectUrl(projectId, "/stems"));
  return res.json();
}

/** Queue the Productor IA on the project; poll it with {@link getProjectJob}. */
export async function submitProjectAgent(
  projectId: string,
  body: { prompt?: string; decision?: string },
  signal?: AbortSignal,
): Promise<SubmittedProjectJob> {
  const res = await apiRequest(projectUrl(projectId, "/jobs/agent"), {
    ...jsonInit("POST", body),
    signal,
  });
  return res.json();
}

/** Brik's chat on the project (`POST /agent/chat` by project). */
export async function chatByProject(
  projectId: string,
  message: string,
  history?: ChatMessage[],
  signal?: AbortSignal,
): Promise<ChatResponse> {
  const res = await apiRequest(projectUrl(projectId, "/agent/chat"), {
    ...jsonInit("POST", { message, history }),
    signal,
  });
  return res.json();
}

/** Separate the project's original into stems (Demucs, synchronous). */
export async function splitProject(projectId: string, signal?: AbortSignal): Promise<ProjectSplit> {
  const res = await apiRequest(projectUrl(projectId, "/split"), { method: "POST", signal });
  return res.json();
}

/**
 * Queue the mix of the project's session. `assetId` names one original of the
 * project (an album track); without it the newest original is mixed.
 */
export async function submitProjectSessionMix(
  projectId: string,
  body: Record<string, unknown> = {},
  signal?: AbortSignal,
  assetId?: string,
): Promise<SubmittedProjectJob> {
  const query = assetId ? `?asset_id=${encodeURIComponent(assetId)}` : "";
  const res = await apiRequest(projectUrl(projectId, `/jobs/session-mix${query}`), {
    ...jsonInit("POST", body),
    signal,
  });
  return res.json();
}

/** The project's jobs, newest first (`active`: only those still running). */
export async function listProjectJobs(projectId: string, active = false): Promise<ProjectJob[]> {
  const res = await apiRequest(projectUrl(projectId, `/jobs${active ? "?active=1" : ""}`));
  return res.json();
}

/** Status and result of one job of the project. */
export async function getProjectJob<T = Record<string, unknown>>(
  projectId: string,
  jobId: string,
  signal?: AbortSignal,
): Promise<T> {
  const res = await apiRequest(projectUrl(projectId, `/jobs/${encodeURIComponent(jobId)}`), {
    signal,
  });
  return res.json();
}

/** Soft-delete the project: hidden at once, its audio kept 30 days. */
export async function deleteProject(projectId: string): Promise<void> {
  await apiRequest(projectUrl(projectId), { method: "DELETE" });
}
