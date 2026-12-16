import { apiRequest } from "@/adapters/api/client";
import { previewBase, withTimeout, type PreviewTarget } from "./previewApi";

/** Asking for the signed URL may upload the master to storage first (a
 *  master without a durable copy), so it gets more time than a 30 s slice.
 *  Past this the studio falls back to the streamed download (S8). */
export const DELIVERY_TIMEOUT_MS = 60_000;

/** A signed, short-lived URL that downloads the full master as a file. */
export interface DeliveryUrl {
  url: string;
  filename: string;
  /** Seconds the URL stays valid. */
  expires_in: number;
  size_bytes: number;
}

/**
 * Signed URL of the full WAV master of a preset
 * (`GET /session/{id}/download-url/wav` or `GET /projects/{id}/download-url/wav`,
 * preview-30s S10, S14). The browser then
 * downloads straight from storage with its own progress, instead of the
 * studio waiting on a 57 MB stream. Rejects with `PreviewTimeoutError`
 * after `DELIVERY_TIMEOUT_MS`, or with the `ApiError` of the answer
 * (503: no direct download right now, use the streamed one).
 */
export async function fetchDownloadUrl(
  target: PreviewTarget,
  presetId: string,
  signal?: AbortSignal,
): Promise<DeliveryUrl> {
  const query = new URLSearchParams({ preset_id: presetId });
  return withTimeout(DELIVERY_TIMEOUT_MS, signal, async (timed) => {
    const res = await apiRequest(
      `${previewBase(target)}/download-url/wav?${query.toString()}`,
      { signal: timed },
    );
    return (await res.json()) as DeliveryUrl;
  });
}

/**
 * Starts a browser download from `href` with a link click. A cross-origin
 * signed URL is saved under the name the storage answers with; `filename`
 * names a same-origin blob URL.
 */
export function startBrowserDownload(href: string, filename: string): void {
  const link = document.createElement("a");
  link.href = href;
  link.download = filename;
  link.rel = "noopener";
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}
