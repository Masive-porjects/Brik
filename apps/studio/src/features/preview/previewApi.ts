import { apiRequest } from "@/adapters/api/client";
import { API_BASE } from "@/adapters/api/config";
import type { MasteringParameters, MasterSource } from "@/lib/api";

/** Longest window the backend serves, in seconds. */
export const PREVIEW_SECONDS = 30;

export interface PreviewAudio {
  /** WAV bytes of the window. */
  audio: ArrayBuffer;
  /** Window actually served (the backend pulls a late window back inside
   *  the track and serves a short track whole), in seconds. */
  start: number;
  duration: number;
}

/**
 * Exact slice of the original or of a preset's full-track master
 * (`GET /session/{id}/preview/{kind}`).
 */
export async function fetchPreview(
  sessionId: string,
  kind: "original" | "mastered",
  presetId: string | null,
  start: number,
  signal?: AbortSignal,
): Promise<PreviewAudio> {
  const query = new URLSearchParams({ start: String(start), duration: String(PREVIEW_SECONDS) });
  if (kind === "mastered" && presetId) query.set("preset_id", presetId);
  const res = await apiRequest(
    `${API_BASE}/session/${encodeURIComponent(sessionId)}/preview/${kind}?${query.toString()}`,
    { signal },
  );
  return {
    audio: await res.arrayBuffer(),
    start: Number(res.headers.get("X-Preview-Start") ?? start),
    duration: Number(res.headers.get("X-Preview-Duration") ?? PREVIEW_SECONDS),
  };
}

export interface WarmItem {
  preset_id: string;
  params: MasteringParameters;
}

export interface WarmAnswer {
  /** Presets that will render, in order. */
  queued: string[];
  /** Presets whose full-track master already exists. */
  ready: string[];
}

/** Render the full-track masters behind the previews, in this order. */
export async function warmPreviews(
  sessionId: string,
  items: WarmItem[],
  source?: MasterSource,
): Promise<WarmAnswer> {
  const res = await apiRequest(
    `${API_BASE}/session/${encodeURIComponent(sessionId)}/preview/warm`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(source ? { items, source } : { items }),
    },
  );
  return (await res.json()) as WarmAnswer;
}
