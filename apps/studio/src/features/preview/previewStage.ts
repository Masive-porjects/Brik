import type { PresetMasters, PreviewStatus } from "./presetPreview";

/**
 * The stage of the 30 s preview the user is waiting on (preview-30s S8), in
 * the order they happen:
 * - `requesting`: the warm-up request is on its way.
 * - `queued`: the presets wait for their turn to render.
 * - `rendering`: a preset's full-track master is rendering.
 * - `trial`: the 30 s slices are fetched and decoded.
 * - `ready`: at least one preset can be heard.
 * `idle` means nothing was asked yet.
 */
export type PreviewStage = "idle" | "requesting" | "queued" | "rendering" | "trial" | "ready";

/** The stages shown as steps, in order (`idle` is not a step). */
export const PREVIEW_STAGES: readonly Exclude<PreviewStage, "idle">[] = [
  "requesting",
  "queued",
  "rendering",
  "trial",
  "ready",
];

export interface PreviewStageInput {
  /** The warm-up request is in flight. */
  warming: boolean;
  /** Per-preset status, in display order. */
  statuses: Record<string, PreviewStatus>;
  /** Session entries, for the render progress (0..1). */
  presetMasters: PresetMasters;
  /** The player is fetching or decoding a 30 s slice. */
  trialLoading: boolean;
}

export interface PreviewStageView {
  stage: PreviewStage;
  /** The preset rendering now (`rendering` only). */
  presetId: string | null;
  /** Its render progress, 0..100 (`rendering` only). */
  percent: number | null;
  /** Presets ready to be heard. */
  ready: number;
  /** Presets asked for (every preset that is not idle). */
  total: number;
}

/**
 * Where the preview stands. The longest wait wins: a request in flight, then
 * a render, then a queue, then a slice loading; once nothing is pending the
 * preview is ready if any preset can be heard.
 */
export function previewStage({
  warming,
  statuses,
  presetMasters,
  trialLoading,
}: PreviewStageInput): PreviewStageView {
  const entries = Object.entries(statuses);
  const ready = entries.filter(([, status]) => status === "ready").length;
  const total = entries.filter(([, status]) => status !== "idle").length;
  const base = { presetId: null, percent: null, ready, total };

  if (warming) return { ...base, stage: "requesting" };
  const rendering = entries.find(([, status]) => status === "processing")?.[0];
  if (rendering !== undefined) {
    const progress = presetMasters[rendering]?.progress ?? 0;
    const percent = Math.round(Math.min(1, Math.max(0, Number(progress) || 0)) * 100);
    return { ...base, stage: "rendering", presetId: rendering, percent };
  }
  if (entries.some(([, status]) => status === "queued")) return { ...base, stage: "queued" };
  if (trialLoading) return { ...base, stage: "trial" };
  if (ready > 0) return { ...base, stage: "ready" };
  return { ...base, stage: "idle" };
}

/** An approximate wait is shown only while full-track masters are pending. */
export function showsWaitEstimate(stage: PreviewStage): boolean {
  return stage === "queued" || stage === "rendering";
}
