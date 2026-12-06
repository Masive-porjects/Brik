/**
 * One automatic retry for reads that hit the DSP container while it starts.
 *
 * Right after a cold start, Cloudflare Containers can answer a single request
 * with 500 "Container suddenly disconnected, try again" (or 503 while the
 * instance provisions). A GET is idempotent, so it is retried ONCE after
 * ~1 s. Writes (POST, PUT, PATCH, DELETE) are never retried here: repeating
 * them could duplicate a job or an upload.
 */

export const COLD_START_RETRY_DELAY_MS = 1000;

const RETRYABLE_STATUSES = new Set([500, 503]);

function methodOf(input: RequestInfo | URL, init: RequestInit): string {
  const fromRequest = typeof Request !== "undefined" && input instanceof Request ? input.method : undefined;
  return (init.method ?? fromRequest ?? "GET").toUpperCase();
}

export async function fetchWithColdStartRetry(
  input: RequestInfo | URL,
  init: RequestInit = {},
): Promise<Response> {
  const response = await fetch(input, init);
  if (methodOf(input, init) !== "GET" || !RETRYABLE_STATUSES.has(response.status)) {
    return response;
  }
  await new Promise((resolve) => setTimeout(resolve, COLD_START_RETRY_DELAY_MS));
  return fetch(input, init);
}
