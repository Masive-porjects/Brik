import { matchedGains } from "@/shared/loudnessMatch";
import { matchedPresetGains } from "./presetPreview";

const isLufs = (value: number | null | undefined): value is number =>
  typeof value === "number" && Number.isFinite(value);

/** Player key of the untouched 30 s slice. */
export const ORIGINAL_KEY = "original";

export interface PreviewGainsInput {
  /** The loudness-matching toggle (on by default). */
  matching: boolean;
  /** Every source in play: `ORIGINAL_KEY` and preset ids. */
  keys: readonly string[];
  originalLufs: number | null | undefined;
  /** Integrated LUFS of each preset's full-track master. */
  presetLufs: Record<string, number | null | undefined>;
}

/**
 * Volume of each preview source (S3). Presets are matched to each other with
 * `matchedPresetGains`, then the quietest preset and the original are matched
 * with `matchedGains`; both only attenuate, so nothing can clip and no
 * source wins just for being louder. Matching off plays everything at 1.
 */
export function previewGains({
  matching,
  keys,
  originalLufs,
  presetLufs,
}: PreviewGainsInput): Record<string, number> {
  const presetIds = keys.filter((key) => key !== ORIGINAL_KEY);
  const gains: Record<string, number> = {};
  if (!matching) {
    for (const key of keys) gains[key] = 1;
    return gains;
  }
  const lufsInPlay = Object.fromEntries(presetIds.map((id) => [id, presetLufs[id]]));
  const presetGains = matchedPresetGains(lufsInPlay);
  const usable = presetIds
    .map((id) => presetLufs[id])
    .filter(isLufs);
  const pair = usable.length ? matchedGains(originalLufs, Math.min(...usable)) : null;
  for (const key of keys) {
    if (key === ORIGINAL_KEY) gains[key] = pair?.original ?? 1;
    // A preset without a usable measurement plays at full volume (no guess).
    else if (!isLufs(presetLufs[key])) gains[key] = 1;
    else gains[key] = (presetGains[key] ?? 1) * (pair?.mastered ?? 1);
  }
  return gains;
}
