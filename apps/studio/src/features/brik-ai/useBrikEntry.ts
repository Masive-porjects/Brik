"use client";

import { useState } from "react";
import type { BrikFeatureState } from "./useBrikFeatures";

export type MasteringMode = "manual" | "ai";

/**
 * How the studio enters Brik IA (Bloque 5): "Brik IA te recomienda" lands
 * with `mode === "ai"`, which opens the studio's normal layout with the
 * proposal card.
 *
 * - While the flags load, the normal layout shows (no "Próximamente" flash).
 * - Flags on: manual layout + card open.
 * - Flags off: the "Próximamente" panel (Brik IA is not offered here).
 * - Flags unreadable: manual layout + a quiet notice; the card opens by
 *   itself once a background retry reads them.
 *
 * State is adjusted during render (React's pattern for state derived from
 * props), so no effect runs a second render.
 */
export function useBrikEntry(
  masteringMode: MasteringMode,
  setMasteringMode: (mode: MasteringMode) => void,
  features: BrikFeatureState,
) {
  const brikOn = features.brik_ai_recommend;
  const [brikOpen, setBrikOpen] = useState(false);
  const [brikRequested, setBrikRequested] = useState(false);

  if (masteringMode === "ai" && (brikOn || features.failed)) {
    setMasteringMode("manual");
    if (brikOn) setBrikOpen(true);
    else setBrikRequested(true);
  }
  if (brikRequested && brikOn) {
    setBrikRequested(false);
    setBrikOpen(true);
  }

  const showComingSoon = masteringMode === "ai" && features.loaded && !brikOn && !features.failed;
  return {
    brikOn,
    brikOpen,
    setBrikOpen,
    /** Brik IA was asked for but its flags could not be read. */
    showUnavailable: brikRequested && features.failed,
    showComingSoon,
    showManual: !showComingSoon,
  };
}
