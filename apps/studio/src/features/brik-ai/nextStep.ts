/**
 * ONE suggested next step once an approved plan finished (Bloque 5C, C4).
 * Deterministic, from the proposal and what the DSP delivered; the card shows
 * it with a single button and runs nothing on its own.
 */
import type { BrikRecommendation, BrikRecommendationResult } from "./api";

/** A master this far (LU) under its target is worth a listen before deciding. */
export const SHORTFALL_LU = 1;

export type NextStep =
  | { key: "mixFirst" }
  | { key: "compare"; params: { gap: number } }
  | { key: "download" };

export function nextStep(rec: BrikRecommendation, result: BrikRecommendationResult): NextStep {
  // "Masterizar igual" skipped the mix the proposal asked for.
  if (rec.route === "mix_then_master" && result.source === "original") return { key: "mixFirst" };
  const reached = result.integrated_lufs;
  if (reached !== null && reached !== undefined) {
    const gap = Math.round((rec.master.target_lufs_db - reached) * 10) / 10;
    if (gap >= SHORTFALL_LU) return { key: "compare", params: { gap } };
  }
  return { key: "download" };
}
