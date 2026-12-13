/* ── Album Mastering (Phase D) ───────────────────────────── */

// Album routes act on the caller's own sessions: they go through
// `authorizedFetch`, which adds the Supabase bearer (plus license headers)
// when signed in and sends an anonymous request for guest/demo sessions.

import { API_BASE } from "./config";
import { authorizedFetch, type MasteringReport } from "./client";

export interface AlbumTrackInput {
  session_id: string;
  track_number: number;
}

export interface AlbumNegotiateRequest {
  session_ids: string[];
  target_lufs_db?: number;
}

export interface AlbumNegotiationTrack {
  session_id: string;
  track_number: number;
  input_lufs_db: number | null;
  input_true_peak_dbtp: number | null;
  input_lra_lu: number | null;
  negotiated_target_lufs_db: number | null;
  offset_db: number | null;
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
  /** How the engine delivered this master; `null` when the track failed. */
  mastering_report?: MasteringReport | null;
}

export interface AlbumProcessResponse {
  target_base_lufs_db: number;
  lra_median_lu: number | null;
  tracks: AlbumProcessTrack[];
}

export interface AlbumReport {
  album_id: string;
  platform_target: string;
  album_lufs_target: number;
  album_true_peak_ceiling: number;
  tracks: AlbumProcessTrack[];
  album_integrated_lufs: number | null;
  album_lra: number | null;
  consistency_check: "PASS" | "FAIL";
  created_at: string;
}

export async function negotiateAlbum(
  request: AlbumNegotiateRequest
): Promise<AlbumNegotiateResponse> {
  const res = await authorizedFetch(`${API_BASE}/album/negotiate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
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
  const res = await authorizedFetch(`${API_BASE}/album/process`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Album process failed" }));
    throw new Error(err.detail || "Album process failed");
  }
  return res.json();
}
