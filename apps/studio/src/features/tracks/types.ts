import type { MasteringParameters } from "@/lib/api";

/**
 * Parameter blob persisted in `tracks.draft_parameters`, `track_drafts.parameters`
 * and `masters.parameters_applied`.
 *
 * Rows written before the parameter rename still carry the legacy `warmth`,
 * `brightness` and `compression` keys that the library UI reads, so those are kept
 * alongside the current `MasteringParameters` names. Declared as a type alias rather
 * than an interface so it keeps an implicit index signature and therefore stays
 * assignable to the `Record<string, unknown>` payloads sent to Supabase.
 */
export type StoredMasteringParams = Partial<MasteringParameters> & {
  warmth?: number;
  brightness?: number;
  compression?: number;
};

export type TrackStatus =
  | "uploaded"
  | "analyzing"
  | "ready"
  | "mastering"
  | "completed"
  | "error";

export interface Track {
  id: string;
  user_id: string;
  title: string;
  original_filename: string;
  storage_path: string;
  file_size_bytes: number;
  duration_seconds: number | null;
  sample_rate: number | null;
  channels: number | null;
  format: string | null;
  status: TrackStatus;
  draft_parameters?: StoredMasteringParams | null;
  active_preset?: string | null;
  draft_name?: string | null;
  created_at: string;
  updated_at: string;
  masters?: MasterRecord[];
  drafts?: TrackDraft[];
}

export interface TrackDraft {
  id: string;
  track_id: string;
  user_id: string;
  name: string;
  version_number: number;
  parameters: StoredMasteringParams;
  active_preset: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface CreateTrackInput {
  id?: string;
  title: string;
  original_filename: string;
  storage_path: string;
  file_size_bytes: number;
  duration_seconds?: number | null;
  sample_rate?: number | null;
  channels?: number | null;
  format?: string | null;
  status?: TrackStatus;
  draft_parameters?: StoredMasteringParams | null;
  active_preset?: string | null;
  draft_name?: string | null;
}

export interface AudioMetadata {
  duration: number;
  sampleRate: number;
  channels: number;
  format: string;
  fileSizeBytes: number;
}

export interface MasterRecord {
  id: string;
  track_id: string;
  user_id: string;
  name?: string | null;
  storage_path: string;
  format: string;
  file_size_bytes: number;
  integrated_lufs: number | null;
  true_peak_db: number | null;
  parameters_applied: StoredMasteringParams;
  preset_name: string | null;
  created_at: string;
  status?: string | null;
}

export interface CreateMasterInput {
  id?: string;
  track_id: string;
  name?: string | null;
  storage_path: string;
  format: string;
  file_size_bytes: number;
  integrated_lufs?: number | null;
  true_peak_db?: number | null;
  parameters_applied?: StoredMasteringParams;
  preset_name?: string | null;
  status?: string | null;
}

export type TrackFilterStatus = "all" | "draft" | "completed";

export type TrackEventType =
  | "uploaded"
  | "analyzed"
  | "draft_saved"
  | "reprocessed"
  | "preset_applied"
  | "master_consolidated"
  | "master_downloaded";

export interface TrackEvent {
  id: string;
  track_id: string;
  user_id: string;
  event_type: TrackEventType;
  details: unknown;
  created_at: string;
}

