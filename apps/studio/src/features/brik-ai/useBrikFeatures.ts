"use client";

import { useEffect, useState } from "react";
import { fetchBrikFeatures, type BrikFeatures } from "./api";

const OFF: BrikFeatures = { brik_ai_recommend: false, brik_ai_llm: false };

let cached: Promise<BrikFeatures> | null = null;

/** Test seam: forget the flags read so far. */
export function resetBrikFeaturesCache(): void {
  cached = null;
}

/**
 * The Brik IA flags of the backend this studio talks to (`BRIK_AI_RECOMMEND`,
 * `BRIK_AI_LLM`), read once per page load. Off until they arrive and when the
 * backend cannot be reached, so a hidden feature never flashes on.
 */
export function useBrikFeatures(): BrikFeatures & { loaded: boolean } {
  const [state, setState] = useState<BrikFeatures & { loaded: boolean }>({
    ...OFF,
    loaded: false,
  });
  useEffect(() => {
    let alive = true;
    cached ??= fetchBrikFeatures();
    cached.then((features) => {
      if (alive) setState({ ...features, loaded: true });
    });
    return () => {
      alive = false;
    };
  }, []);
  return state;
}
