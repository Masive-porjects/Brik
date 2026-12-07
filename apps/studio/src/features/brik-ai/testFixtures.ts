/** Brik IA proposal fixtures shared by the brik-ai tests. */
import type { BrikRecommendation, BrikRecommendationRecord } from "./api";

export function brikRecommendation(overrides: Partial<BrikRecommendation> = {}): BrikRecommendation {
  return {
    rules_version: "brik-rules/1",
    route: "master_only",
    summary: "Tu pista suena a hip hop. Proponemos el preset Épico.",
    input: {
      genre: "hip_hop",
      genre_confidence: 0.8,
      tempo_bpm: 91,
      integrated_lufs: -16,
      true_peak_db: -1.5,
      crest_factor_db: 14,
      dynamic_range_db: 12,
      already_mastered: false,
      duration_seconds: 30,
      stems_ready: false,
      spectrum_measured: true,
      deficiencies: [],
    },
    master: {
      preset_id: "cinematico",
      preset_name: "Épico",
      destination: "streaming",
      target_lufs_db: -12,
      limiter_ceiling_db: -1,
      preset_explanation: "Elegimos Épico porque tu pista suena a hip hop.",
      target_explanation: "Apuntamos a −12 LUFS para streaming.",
      adjustments: [
        { param: "clarity_brightness_db", delta: 1.5, explanation: "Subimos 1,5 dB los agudos porque faltan." },
      ],
      notes: [],
    },
    mix: null,
    warnings: [],
    text_source: "rules",
    ...overrides,
  };
}

export function brikRecord(overrides: Partial<BrikRecommendationRecord> = {}): BrikRecommendationRecord {
  return {
    id: "rec-1",
    created_at: "2026-12-06T10:00:00Z",
    recommendation: brikRecommendation(),
    decision: "pending",
    decided_at: null,
    result: null,
    heard_confirmed_at: "2026-12-06T10:00:05Z",
    ...overrides,
  };
}

export const MIX_ROUTE: Partial<BrikRecommendation> = {
  route: "mix_then_master",
  mix: {
    stems_ready: true,
    auto_balance: true,
    auto_balance_explanation: "Equilibramos los stems antes del master.",
    stem_trims: [
      { stem: "bass_db", db: 1.5, explanation: "Subimos 1,5 dB el bajo porque faltan graves." },
      { stem: "vocals_db", db: 0, explanation: "La voz queda igual." },
    ],
  },
};
