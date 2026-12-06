/**
 * Loudness-matched A/B (Bloque 5, R3): play the original and the result at
 * the same integrated loudness so "louder" never passes for "better".
 *
 * Only ever ATTENUATES: the louder side is turned down by the LUFS gap and
 * the quieter one plays at full volume, so matching can never push either
 * source into clipping.
 */

export interface MatchedGains {
  /** Linear volume (0..1) for the original. */
  original: number;
  /** Linear volume (0..1) for the master. */
  mastered: number;
  /** master LUFS − original LUFS: positive when the master is louder. */
  offsetDb: number;
}

/** Gaps beyond this are not loudness differences but a broken measurement. */
export const MAX_MATCH_DB = 40;

const dbToGain = (db: number): number => Math.pow(10, db / 20);

/** The two volumes that play both sources at the same LUFS, or null when
 *  either measurement is missing or implausible. */
export function matchedGains(
  originalLufs: number | null | undefined,
  masteredLufs: number | null | undefined,
): MatchedGains | null {
  if (
    originalLufs === null ||
    originalLufs === undefined ||
    masteredLufs === null ||
    masteredLufs === undefined ||
    !Number.isFinite(originalLufs) ||
    !Number.isFinite(masteredLufs)
  ) {
    return null;
  }
  const offsetDb = masteredLufs - originalLufs;
  if (Math.abs(offsetDb) > MAX_MATCH_DB) return null;
  return offsetDb >= 0
    ? { original: 1, mastered: dbToGain(-offsetDb), offsetDb }
    : { original: dbToGain(offsetDb), mastered: 1, offsetDb };
}
