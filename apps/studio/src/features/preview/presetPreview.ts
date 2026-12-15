import type { SessionData } from "@/lib/api";

/** Where a preset stands in the 30 s preview grid (preview-30s S5). */
export type PreviewStatus = "idle" | "queued" | "processing" | "ready" | "error";

export type PresetMasters = NonNullable<SessionData["preset_masters"]>;

/**
 * The status of one preset: the session entry decides once it exists;
 * before that, a preset the studio asked to warm is `queued`.
 */
export function presetPreviewStatus(
  masters: PresetMasters | undefined,
  presetId: string,
  requested: ReadonlySet<string>,
): PreviewStatus {
  const status = masters?.[presetId]?.status;
  if (status === "completed") return "ready";
  if (status === "error") return "error";
  if (status === "processing") return "processing";
  return requested.has(presetId) ? "queued" : "idle";
}

/** Favorites first, each group keeping the given order. */
export function orderByFavorites(ids: readonly string[], favorites: readonly string[]): string[] {
  const favored = new Set(favorites);
  return [...ids.filter((id) => favored.has(id)), ...ids.filter((id) => !favored.has(id))];
}

/**
 * Loudness-matched preset comparison (S3): every preset is turned DOWN to the
 * quietest one, so a louder preset never sounds better just for being louder.
 * Only attenuates, so nothing can clip. A preset without a usable
 * measurement plays at full volume (no guess).
 */
export function matchedPresetGains(
  lufsById: Record<string, number | null | undefined>,
): Record<string, number> {
  const usable = Object.values(lufsById).filter(
    (value): value is number => typeof value === "number" && Number.isFinite(value),
  );
  const quietest = usable.length ? Math.min(...usable) : null;
  const gains: Record<string, number> = {};
  for (const [id, lufs] of Object.entries(lufsById)) {
    gains[id] =
      quietest === null || typeof lufs !== "number" || !Number.isFinite(lufs)
        ? 1
        : 10 ** ((quietest - lufs) / 20);
  }
  return gains;
}
