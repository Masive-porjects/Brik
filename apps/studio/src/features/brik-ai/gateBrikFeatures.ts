import type { BrikFeatureState } from "./useBrikFeatures";

/**
 * The Brik IA flags a viewer may use (role gating S2).
 *
 * - Full access: the backend flags as read.
 * - Role still loading: every AI flag off and `loaded: false`, so nothing is
 *   offered, nothing is fetched and no "Próximamente" panel flashes.
 * - Common user: the recommendation as the backend reports it (owner
 *   decision 2026-12-16: every user gets the proposal after the analysis);
 *   the LLM chat and the target options stay off.
 */
export function gateBrikFeatures(
  features: BrikFeatureState,
  hasFullAccess: boolean,
  roleLoading: boolean,
): BrikFeatureState {
  if (hasFullAccess) return features;
  if (roleLoading) {
    return {
      ...features,
      brik_ai_recommend: false,
      brik_ai_llm: false,
      master_genre_targets: false,
      loaded: false,
      failed: false,
    };
  }
  return {
    ...features,
    brik_ai_llm: false,
    master_genre_targets: false,
  };
}
