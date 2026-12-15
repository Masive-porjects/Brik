import { ApiError } from "@/adapters/api/client";
import { isTransientGatewayError } from "@/adapters/api/retry";

/**
 * Why a preview request failed, in terms the user can act on (preview-30s S8).
 * - `timeout`: no answer in time (our own deadline, or a gateway timeout).
 * - `network`: offline, blocked, or a gateway that is not answering.
 * - `analyzing`: the backend is still analyzing the track (409); retry soon.
 * - `sessionLost`: the session is gone (404/410); the song must be uploaded again.
 * - `generic`: anything else.
 */
export type PreviewErrorKind = "timeout" | "network" | "analyzing" | "sessionLost" | "generic";

/** What the user can do about a failure. */
export type PreviewErrorAction = "retry" | "anotherWindow";

/** Where the failure happened: the warm-up of the presets, or a 30 s slice. */
export type PreviewErrorSource = "warm" | "window";

/** Wait before the warm-up is retried on its own while the track is analyzed. */
export const ANALYZING_RETRY_MS = 5_000;

const TIMEOUT_NAMES = new Set(["PreviewTimeoutError", "TimeoutError", "AbortError"]);

export function classifyPreviewError(err: unknown): PreviewErrorKind {
  if (err instanceof ApiError) {
    if (err.status === 409) return "analyzing";
    if (err.status === 404 || err.status === 410) return "sessionLost";
    if (err.status === 408 || err.status === 504) return "timeout";
    return isTransientGatewayError(err) ? "network" : "generic";
  }
  // By name: a DOMException is not an Error subclass in every runtime.
  const name = typeof err === "object" && err !== null && "name" in err ? String(err.name) : "";
  if (TIMEOUT_NAMES.has(name)) return "timeout";
  // A browser reports an unreachable or CORS-blocked request as a TypeError.
  if (err instanceof TypeError) return "network";
  return "generic";
}

/**
 * The actions offered for a failure: retrying is always offered unless the
 * session is gone, and a failed slice can also move to another 30 s window
 * when the track has one.
 */
export function previewErrorActions(
  kind: PreviewErrorKind,
  source: PreviewErrorSource,
  canMoveWindow: boolean,
): PreviewErrorAction[] {
  if (kind === "sessionLost") return [];
  if (source === "window" && kind !== "analyzing" && canMoveWindow) return ["retry", "anotherWindow"];
  return ["retry"];
}

/**
 * The next 30 s window to try after a failed slice: the following one, or
 * back to the start once the end of the track is reached.
 */
export function nextWindowStart(current: number, maxStart: number, step: number): number {
  if (maxStart <= 0) return 0;
  const next = current + step;
  if (next <= maxStart) return next;
  return current >= maxStart ? 0 : maxStart;
}
