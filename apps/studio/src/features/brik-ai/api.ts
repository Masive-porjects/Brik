/**
 * Brik IA API (Bloque 5): "Brik IA recomienda, tú apruebas".
 *
 * The backend writes every value of a proposal (deterministic rules); the
 * studio only shows it, applies it after the user approves, and records the
 * decision and the result back on the project.
 */

import { apiRequest } from "@/adapters/api/client";
import { API_BASE } from "@/adapters/api/config";
import type { ProjectDspState } from "@/adapters/api/projects";

export type BrikPresetId =
  | "universal"
  | "fuego"
  | "claridad"
  | "cinta"
  | "natural"
  | "espacial"
  | "cinematico"
  | "empuje";

export type BrikAdjustableParam =
  | "clarity_brightness_db"
  | "compression_ratio"
  | "transient_boost_db";

export type BrikStemTrimKey = "drums_db" | "bass_db" | "other_db" | "vocals_db";

export type BrikDecision = "pending" | "approved" | "adjusted" | "discarded";

export interface BrikFeatures {
  brik_ai_recommend: boolean;
  brik_ai_llm: boolean;
  /** Bloque 6 Q3: the card offers destination and the louder option. */
  master_genre_targets?: boolean;
  /** preview-30s: the 30 s preset preview. Not an AI flag: every user gets it. */
  preview_30s?: boolean;
}

export interface BrikDeficiency {
  band_hz: number;
  delta_db: number;
  direction: "lacks" | "excess";
}

export interface BrikRecommendationInput {
  genre: string;
  genre_confidence: number;
  tempo_bpm: number;
  integrated_lufs: number;
  true_peak_db: number;
  crest_factor_db: number;
  dynamic_range_db: number;
  already_mastered: boolean;
  duration_seconds: number;
  stems_ready: boolean;
  spectrum_measured: boolean;
  deficiencies: BrikDeficiency[];
  /** Bloque 5B (IA3): false = the genre is a guess under 75 %. */
  genre_confident?: boolean;
  genre_source?: "detected" | "user";
  detected_genre?: string | null;
  /** "Lo que escuché" (Bloque 5C, C1). Optional: older records lack them. */
  mix_state?: BrikMixState;
  mix_state_source?: "detected" | "user";
  detected_mix_state?: BrikMixState | null;
  key_tonic?: string | null;
  key_mode?: "major" | "minor" | null;
  key_confidence?: number | null;
  recording_quality?: "good" | "limited";
  recording_issues?: string[];
  instruments?: string[];
}

/** Where the track is in production (Bloque 5C, C1). */
export type BrikMixState = "unmixed" | "mixed" | "mastered";
export const BRIK_MIX_STATES: readonly BrikMixState[] = ["unmixed", "mixed", "mastered"];

export interface BrikParameterAdjustment {
  param: BrikAdjustableParam;
  /** The safe cap held the move back (Bloque 5B, IA4). */
  capped?: boolean;
  delta: number;
  explanation: string;
}

export interface BrikStemTrim {
  stem: BrikStemTrimKey;
  db: number;
  capped?: boolean;
  explanation: string;
}

export interface BrikNote {
  code: string;
  explanation: string;
}

export interface BrikWarning {
  code: string;
  message: string;
}

export interface BrikMasterRecommendation {
  preset_id: BrikPresetId;
  preset_name: string;
  /** "club" and "cd" only behind MASTER_GENRE_TARGETS (Bloque 6 Q3). */
  destination: BrikDestination;
  target_lufs_db: number;
  limiter_ceiling_db: number;
  preset_explanation: string;
  target_explanation: string;
  adjustments: BrikParameterAdjustment[];
  notes: BrikNote[];
}

export interface BrikMixRecommendation {
  stems_ready: boolean;
  auto_balance: boolean;
  auto_balance_explanation: string;
  stem_trims: BrikStemTrim[];
}

export interface BrikRecommendation {
  rules_version: string;
  route: "mix_then_master" | "master_only";
  summary: string;
  /** Route mix_then_master only: the measured reason (Bloque 5B, IA1). */
  mix_reason?: string | null;
  input: BrikRecommendationInput;
  master: BrikMasterRecommendation;
  mix: BrikMixRecommendation | null;
  warnings: BrikWarning[];
  text_source: "rules" | "llm";
}

export interface BrikRecommendationResult {
  preset_id: BrikPresetId;
  source: "original" | "mix";
  integrated_lufs: number | null;
  true_peak_db: number | null;
  /** The ceiling the engine applied; absent on older results. */
  limiter_ceiling_db?: number | null;
  completed_at: string;
}

export interface BrikRecommendationRecord {
  id: string;
  created_at: string;
  recommendation: BrikRecommendation;
  decision: BrikDecision;
  decided_at: string | null;
  result: BrikRecommendationResult | null;
  /** The user confirmed or corrected "Lo que escuché" (Bloque 5C, C1). */
  heard_confirmed_at?: string | null;
  /** "Deshacer" put the project back before this plan (Bloque 5C, C2). */
  undone_at?: string | null;
}

/** Genres the card offers (the analyzer ids; Bloque 5B, IA3). */
export const BRIK_GENRES = [
  "hip_hop",
  "reggaeton",
  "electronic",
  "metal",
  "pop",
  "rock",
  "jazz",
  "acoustic",
  "classical",
  "other",
] as const;
export type BrikGenre = (typeof BRIK_GENRES)[number];
/** A genre, or "auto": forget the picked genre and follow the detected one. */
export type BrikGenreChoice = BrikGenre | "auto";

const brikUrl = (projectId: string, path = ""): string =>
  `${API_BASE}/projects/${encodeURIComponent(projectId)}/brik/recommendation${path}`;

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/** The two flags. Throws when the backend cannot be reached, so the caller
 *  can retry instead of hiding Brik IA for the whole visit. */
export async function fetchBrikFeatures(): Promise<BrikFeatures> {
  const res = await apiRequest(`${API_BASE}/brik/features`);
  const body = (await res.json()) as Partial<BrikFeatures>;
  return {
    brik_ai_recommend: body.brik_ai_recommend === true,
    brik_ai_llm: body.brik_ai_llm === true,
    master_genre_targets: body.master_genre_targets === true,
    preview_30s: body.preview_30s === true,
  };
}

export type BrikDestination = "streaming" | "club" | "cd";

/** What the user corrected or confirmed in "Lo que escuché" (5C, C1). */
export interface BrikCreateBody {
  genre?: BrikGenreChoice;
  mix_state?: BrikMixState | "auto";
  confirmed?: boolean;
  /** Bloque 6 Q3 (MASTER_GENRE_TARGETS): where the master goes, and the
   *  "más fuerte" option for urban genres. For this proposal only. */
  destination?: BrikDestination;
  louder?: boolean;
}

/** Measure the project's audio and keep a new (pending) proposal. */
export async function createBrikRecommendation(
  projectId: string,
  signal?: AbortSignal,
  body?: BrikCreateBody,
): Promise<BrikRecommendationRecord> {
  const init: RequestInit = body ? json("POST", body) : { method: "POST" };
  const res = await apiRequest(brikUrl(projectId), { ...init, signal });
  return res.json();
}

/** The project's latest proposal, or null. */
export async function latestBrikRecommendation(
  projectId: string,
  signal?: AbortSignal,
): Promise<BrikRecommendationRecord | null> {
  const res = await apiRequest(brikUrl(projectId), { signal });
  const body = (await res.json()) as { record: BrikRecommendationRecord | null };
  return body.record ?? null;
}

/** Keep the project's mix and master before the approved plan runs, so
 *  "Deshacer" can put them back (Bloque 5C, C2). */
export async function checkpointBrikRecommendation(projectId: string, recordId: string): Promise<void> {
  await apiRequest(brikUrl(projectId, `/${encodeURIComponent(recordId)}/checkpoint`), { method: "POST" });
}

/** "Deshacer": the project goes back to the version before the plan. */
export async function undoBrikRecommendation(
  projectId: string,
  recordId: string,
): Promise<{ record: BrikRecommendationRecord; state: ProjectDspState }> {
  const res = await apiRequest(brikUrl(projectId, `/${encodeURIComponent(recordId)}/undo`), { method: "POST" });
  return res.json();
}

/** Keep the user's decision and, once the DSP finished, its result. */
export async function decideBrikRecommendation(
  projectId: string,
  recordId: string,
  body: {
    decision?: Exclude<BrikDecision, "pending">;
    result?: BrikRecommendationResult;
    confirm_heard?: boolean;
  },
): Promise<BrikRecommendationRecord> {
  const res = await apiRequest(
    brikUrl(projectId, `/${encodeURIComponent(recordId)}`),
    json("PATCH", body),
  );
  return res.json();
}
