import type { BrikFeatureState } from "./useBrikFeatures";

/**
 * The Brik IA flags a viewer may use (role gating S2): AI is for admins only.
 *
 * - Full access: the backend flags as read.
 * - Role still loading: every AI flag off and `loaded: false`, so nothing is
 *   offered, nothing is fetched and no "Próximamente" panel flashes.
 * - Common user: every AI flag off, settled (`loaded: true`, `failed: false`),
 *   so no Brik IA call is ever made and no retry notice shows.
 */
export function gateBrikFeatures(
  features: BrikFeatureState,
  hasFullAccess: boolean,
  roleLoading: boolean,
): BrikFeatureState {
  if (hasFullAccess) return features;
  return {
    ...features,
    brik_ai_recommend: false,
    brik_ai_llm: false,
    master_genre_targets: false,
    loaded: !roleLoading,
    failed: false,
  };
}
