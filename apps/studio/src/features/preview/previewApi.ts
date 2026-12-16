import { apiRequest } from "@/adapters/api/client";
import { API_BASE } from "@/adapters/api/config";
import type { StudioTarget } from "@/features/mastering/studioBackend";
import type { MasteringParameters, MasterSource } from "@/lib/api";

/**
 * Who the previews belong to (preview-30s S14): a guest's demo session, by
 * its id, or a signed-in user's project, by its id (the backend resolves the
 * project's session from the bearer; the client never learns its id).
 */
export type PreviewTarget = StudioTarget;

/** Base URL of the preview routes of `target`: `/session/{id}` or `/projects/{id}`. */
export function previewBase(target: PreviewTarget): string {
  return target.mode === "project"
    ? `${API_BASE}/projects/${encodeURIComponent(target.projectId)}`
    : `${API_BASE}/session/${encodeURIComponent(target.sessionId)}`;
}

/** A stable string for `target` (hook dependencies and cache keys); "" for none. */
export function previewTargetKey(target: PreviewTarget | null): string {
  if (!target) return "";
  return target.mode === "project" ? `project:${target.projectId}` : `session:${target.sessionId}`;
}

/** Longest window the backend serves, in seconds. */
export const PREVIEW_SECONDS = 30;

/** A slice or a warm-up request that takes longer than this is given up
 *  (preview-30s S8): the user gets a retry instead of a stuck spinner. */
export const PREVIEW_TIMEOUT_MS = 30_000;

/** Thrown when a preview request runs past `PREVIEW_TIMEOUT_MS`. */
export class PreviewTimeoutError extends Error {
  constructor() {
    super("The preview request took too long.");
    this.name = "PreviewTimeoutError";
  }
}

/**
 * Runs `request` with a signal that aborts after `ms` or when `outer` aborts.
 * A timeout rejects with `PreviewTimeoutError`; an outer abort keeps its own
 * rejection (callers ignore the aborts they made themselves).
 */
export async function withTimeout<T>(
  ms: number,
  outer: AbortSignal | undefined,
  request: (signal: AbortSignal) => Promise<T>,
): Promise<T> {
  const controller = new AbortController();
  let timedOut = false;
  const forward = () => controller.abort(outer?.reason);
  if (outer?.aborted) forward();
  else outer?.addEventListener("abort", forward, { once: true });
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, ms);
  try {
    return await request(controller.signal);
  } catch (err) {
    if (timedOut) throw new PreviewTimeoutError();
    throw err;
  } finally {
    clearTimeout(timer);
    outer?.removeEventListener("abort", forward);
  }
}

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
 * (`GET /session/{id}/preview/{kind}` or `GET /projects/{id}/preview/{kind}`).
 * Gives up after `PREVIEW_TIMEOUT_MS`.
 */
export async function fetchPreview(
  target: PreviewTarget,
  kind: "original" | "mastered",
  presetId: string | null,
  start: number,
  signal?: AbortSignal,
): Promise<PreviewAudio> {
  const query = new URLSearchParams({ start: String(start), duration: String(PREVIEW_SECONDS) });
  if (kind === "mastered" && presetId) query.set("preset_id", presetId);
  // The timeout covers the body too: a stalled download is as stuck as a stalled answer.
  return withTimeout(PREVIEW_TIMEOUT_MS, signal, async (timed) => {
    const res = await apiRequest(
      `${previewBase(target)}/preview/${kind}?${query.toString()}`,
      { signal: timed },
    );
    return {
      audio: await res.arrayBuffer(),
      start: Number(res.headers.get("X-Preview-Start") ?? start),
      duration: Number(res.headers.get("X-Preview-Duration") ?? PREVIEW_SECONDS),
    };
  });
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

/** Render the full-track masters behind the previews, in this order.
 *  Gives up after `PREVIEW_TIMEOUT_MS`. */
export async function warmPreviews(
  target: PreviewTarget,
  items: WarmItem[],
  source?: MasterSource,
  signal?: AbortSignal,
): Promise<WarmAnswer> {
  return withTimeout(PREVIEW_TIMEOUT_MS, signal, async (timed) => {
    const res = await apiRequest(`${previewBase(target)}/preview/warm`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(source ? { items, source } : { items }),
      signal: timed,
    });
    return (await res.json()) as WarmAnswer;
  });
}

/** Mastering a 30 s window takes longer than serving a slice: the backend
 *  renders the preset on the window first (and queues behind other renders). */
export const PREVIEW_RENDER_TIMEOUT_MS = 120_000;

export interface RenderedPreview extends PreviewAudio {
  /** Integrated LUFS of the mastered window (null when not reported). */
  lufs: number | null;
  /** Integrated LUFS of the same window of the original. */
  originalLufs: number | null;
}

function headerNumber(res: Response, name: string): number | null {
  const raw = res.headers.get(name);
  const value = raw === null ? Number.NaN : Number(raw);
  return Number.isFinite(value) ? value : null;
}

/**
 * Master ONLY the 30 s window with one preset and get it back
 * (`POST /session/{id}/preview/render` or `POST /projects/{id}/preview/render`).
 * Quick, and the session's masters never move; the full song is mastered by
 * "Generar track completo" and can sound slightly different from the window.
 */
export async function renderPreview(
  target: PreviewTarget,
  presetId: string,
  params: MasteringParameters,
  start: number,
  signal?: AbortSignal,
): Promise<RenderedPreview> {
  return withTimeout(PREVIEW_RENDER_TIMEOUT_MS, signal, async (timed) => {
    const res = await apiRequest(`${previewBase(target)}/preview/render`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset_id: presetId, params, start, duration: PREVIEW_SECONDS }),
      signal: timed,
    });
    return {
      audio: await res.arrayBuffer(),
      start: headerNumber(res, "X-Preview-Start") ?? start,
      duration: headerNumber(res, "X-Preview-Duration") ?? PREVIEW_SECONDS,
      lufs: headerNumber(res, "X-Preview-Lufs"),
      originalLufs: headerNumber(res, "X-Preview-Original-Lufs"),
    };
  });
}
