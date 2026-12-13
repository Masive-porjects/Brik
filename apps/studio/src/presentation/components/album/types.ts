import type { MasteringReport, MixResult } from "@/adapters/api/client";
import type { AlbumTrackAnalysis } from "@/adapters/api/projects";

export type AlbumUploadStatus = "pending" | "uploading" | "completed" | "error";

/** What negotiate measured of one track, and the target it was given. */
export interface AlbumMeasure {
  input_lufs_db: number | null;
  input_true_peak_dbtp: number | null;
  input_lra_lu: number | null;
  negotiated_target_lufs_db: number | null;
  /** Signed in only: the track's own analysis and verdict (`null` when not measured). */
  analysis: AlbumTrackAnalysis | null;
}

/** What one track's master measures. */
export interface AlbumMaster {
  output_lufs_db: number | null;
  output_true_peak_dbtp: number | null;
  lufs_deviation_db: number | null;
  warnings: string[];
  /** How the engine delivered this master (album-mix-master-steps S3). */
  report: MasteringReport | null;
}

export interface AlbumTrackState {
  /** Local row key: stable across removals, never shown. */
  key: string;
  file: File;
  /** The track's handle: its asset id in the album's project, or a guest's demo session id. */
  ref: string | null;
  uploadProgress: number;
  uploadStatus: AlbumUploadStatus;
  uploadError: string | null;
  measure: AlbumMeasure | null;
  master: AlbumMaster | null;
  /** Where this track's mix stands; a delivered mix survives re-analysis. */
  mixStatus: AlbumMixStatus;
  /** While mixing: the DSP stage the engine reports, and its real progress (0..100). */
  mixStage: string | null;
  mixPercent: number;
  /** What the delivered mix measured and did, as its job reported it (S3). */
  mixReport: MixResult | null;
}

export type AlbumMixStatus = "idle" | "mixing" | "mixed" | "failed";

/**
 * Whether this track is mixed before mastering. The analysis alone decides
 * (album-mix-master-steps S1): there is no manual override to disagree with it.
 */
export const wantsMix = (track: AlbumTrackState): boolean => track.measure?.analysis?.needs_mix ?? false;

/** The Mix step's group: tracks the analysis sent to mixing whose mix isn't delivered yet. */
export const inMixGroup = (track: AlbumTrackState): boolean =>
  track.ref !== null && wantsMix(track) && track.mixStatus !== "mixed";

/**
 * The Master step's group: measured tracks that go straight to mastering or
 * whose mix is delivered, and have no master yet. A track waiting for its mix
 * is never mastered (album-mix-master-steps S1).
 */
export const inMasterGroup = (track: AlbumTrackState): boolean =>
  track.ref !== null && track.measure !== null && !inMixGroup(track) && track.master === null;

/** Guest-only processing settings: the project route ignores them. */
export interface GuestAlbumSettings {
  platformTarget: "spotify" | "apple_music" | "youtube" | "tidal" | "custom";
  processingMode: "master" | "transparent";
  outputSr: "same_as_input" | "44100" | "48000" | "96000";
  outputBitDepth: 16 | 24 | 32;
  strictMode: boolean;
  preserveDynamics: boolean;
  maxGainAdjustment: number;
}

export const DEFAULT_GUEST_SETTINGS: GuestAlbumSettings = {
  platformTarget: "spotify",
  processingMode: "master",
  outputSr: "same_as_input",
  outputBitDepth: 24,
  strictMode: false,
  preserveDynamics: true,
  maxGainAdjustment: 3.0,
};

/** Which preview row is loading, playing or failed. */
export interface AlbumPreviewState {
  playingKey: string | null;
  loadingKey: string | null;
  failedKey: string | null;
}

/** A measure as text: one decimal, or a dash when not measured. */
export const formatDb = (value: number | null | undefined, digits = 1): string =>
  value === null || value === undefined || Number.isNaN(value) ? "—" : value.toFixed(digits);
