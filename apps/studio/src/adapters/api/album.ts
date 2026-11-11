/* ── Album Mastering (Phase D) ───────────────────────────── */

import { API_BASE } from "./config";
import { licenseHeaders, strictAuthFetch } from "./client";

/** Pipeline the backend actually runs for one album track. */
export type RouteId = "mix_then_master" | "master_only";

/** Stable key for WHY the verdict landed where it did. The UI translates it. */
export type ReasoningKey =
  | "raw_mix_detected"
  | "finished_mix_detected"
  | "already_mastered"
  | "unmeasurable";

export interface AlbumNegotiateRequest {
  session_ids: string[];
  target_lufs_db?: number;
  /** When false, every track is mastered to the album base (no offset). */
  preserve_relative_dynamics?: boolean;
  /** Tighter ceiling for the per-track offset (album-wide cap is ±2 dB). */
  max_gain_adjustment_db?: number;
}

export interface AlbumNegotiationTrack {
  session_id: string;
  original_filename: string | null;
  input_lufs_db: number | null;
  input_true_peak_dbtp: number | null;
  input_lra_lu: number | null;
  negotiated_target_lufs_db: number | null;
  offset_db: number | null;
  /** Routing verdict (S3). Null when the track could not be measured. */
  needs_mix: boolean | null;
  recommended_path: RouteId | null;
  confidence: number | null;
  reasoning_key: ReasoningKey | null;
}

export interface AlbumNegotiateResponse {
  target_base_lufs_db: number;
  lra_median_lu: number | null;
  tracks: AlbumNegotiationTrack[];
}

export interface AlbumProcessRequest {
  session_ids: string[];
  platform_target?: "spotify" | "apple_music" | "youtube" | "tidal" | "custom";
  target_lufs_db?: number;
  preserve_relative_dynamics?: boolean;
  max_gain_adjustment_db?: number;
  processing_mode?: "master" | "transparent";
  output_sr?: "same_as_input" | "44100" | "48000" | "96000";
  output_bit_depth?: 16 | 24 | 32;
  strict_mode?: boolean;
}

export interface AlbumProcessTrack {
  session_id: string;
  original_filename: string | null;
  negotiated_target_lufs_db: number | null;
  output_lufs_db: number | null;
  output_lra_lu: number | null;
  output_crest_db: number | null;
  output_true_peak_dbtp: number | null;
  lufs_deviation_db: number | null;
  within_tolerance: boolean;
  warnings: string[];
  /** Pipeline that actually ran for this track (S4). */
  route: RouteId | null;
}

export interface AlbumProcessResponse {
  /** Registry handle for the server-side ZIP and report (S5). */
  album_id: string;
  target_base_lufs_db: number;
  lra_median_lu: number | null;
  tracks: AlbumProcessTrack[];
}

/**
 * Public JSON report of one processed album (``GET /album/{id}/report``).
 *
 * Mirrors the backend payload exactly: no internal file paths, no fabricated
 * aggregate metrics. The tracks carry the same per-track result as the process
 * response.
 */
export interface AlbumReport {
  album_id: string;
  target_base_lufs_db: number;
  lra_median_lu: number | null;
  tracks: AlbumProcessTrack[];
}

/** Response of ``POST /session/{id}/mix/preview`` (S1). */
export interface MixPreviewResult {
  preview_mix_url: string;
  preview_original_url: string;
  window_start_seconds: number;
  window_seconds: number;
  duration_seconds: number;
  mix_status: string;
}

/**
 * Resolve a backend-relative URL into an absolute one for audio elements.
 *
 * The preview endpoints answer ``/api/session/...`` while ``API_BASE`` already
 * ends in ``/api``; joining them naively would duplicate the prefix. Absolute
 * URLs pass through untouched.
 */
export function resolveBackendUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  const withoutPrefix = path.replace(/^\/api(?=\/)/i, "");
  const normalized = withoutPrefix.startsWith("/")
    ? withoutPrefix
    : `/${withoutPrefix}`;
  return `${API_BASE}${normalized}`;
}

export async function negotiateAlbum(
  request: AlbumNegotiateRequest
): Promise<AlbumNegotiateResponse> {
  const res = await strictAuthFetch(`${API_BASE}/album/negotiate`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...licenseHeaders() },
    body: JSON.stringify(request),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Album negotiate failed" }));
    throw new Error(err.detail || "Album negotiate failed");
  }
  return res.json();
}

export async function processAlbum(
  request: AlbumProcessRequest
): Promise<AlbumProcessResponse> {
  const res = await strictAuthFetch(`${API_BASE}/album/process`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...licenseHeaders() },
    body: JSON.stringify(request),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Album process failed" }));
    throw new Error(err.detail || "Album process failed");
  }
  return res.json();
}

/**
 * Render the densest ~20 s window of one track through the mix pipeline (S1).
 *
 * Cheap A/B before paying the full mix: the response carries the URLs of both
 * the mixed preview and the same window of the original.
 */
export async function previewMix(sessionId: string): Promise<MixPreviewResult> {
  const res = await strictAuthFetch(`${API_BASE}/session/${sessionId}/mix/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...licenseHeaders() },
  });
  if (!res.ok) {
    const err = await res
      .json()
      .catch(() => ({ detail: "Mix preview failed" }));
    throw new Error(err.detail || "Mix preview failed");
  }
  return res.json();
}

/**
 * Fetch one preview WAV with the license headers and return its blob.
 *
 * ``<audio>``/WaveSurfer cannot send the ``X-License-Key`` header, so the
 * Studio downloads the preview with the same headers as every other API call
 * and plays it from an object URL instead of hitting the endpoint directly.
 */
export async function fetchPreviewAudio(url: string): Promise<Blob> {
  const res = await strictAuthFetch(resolveBackendUrl(url), {
    headers: { ...licenseHeaders() },
  });
  if (!res.ok) {
    const err = await res
      .json()
      .catch(() => ({ detail: "Mix preview audio failed" }));
    throw new Error(err.detail || "Mix preview audio failed");
  }
  return res.blob();
}

export async function downloadAlbumZip(albumId: string): Promise<Blob> {
  const res = await strictAuthFetch(`${API_BASE}/album/${albumId}/download`, {
    headers: { ...licenseHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Album download failed" }));
    throw new Error(err.detail || "Album download failed");
  }
  return res.blob();
}

export async function getAlbumReport(albumId: string): Promise<AlbumReport> {
  const res = await strictAuthFetch(`${API_BASE}/album/${albumId}/report`, {
    headers: { ...licenseHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch album report");
  return res.json();
}
