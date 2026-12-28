/**
 * Per-client request limits, checked before anything reaches the container.
 *
 * There is one DSP instance with one processing slot, so a single client in a
 * loop could keep everybody else waiting. Two budgets: a wide one for any
 * request (polling, audio range reads) and a narrow one for the routes that
 * upload or start DSP/LLM work.
 *
 * Cloudflare counts per location and approximately: this stops abuse, it is
 * not an exact quota.
 */

/** Structural type of the Cloudflare rate limiting binding. */
export interface RateLimiter {
  limit(options: { key: string }): Promise<{ success: boolean }>;
}

export interface RateLimitEnv {
  RATE_LIMIT_GENERAL?: RateLimiter;
  RATE_LIMIT_HEAVY?: RateLimiter;
}

const RETRY_AFTER_SECONDS = 60;

const HEAVY_ROUTE = new RegExp(
  "^/api/(?:" +
    [
      "upload",
      "master",
      "mix/[^/]+",
      "agent/.+",
      "album/(?:negotiate|process)",
      "jobs/.+",
      "session/[^/]+/(?:process|mix|split|prerender|preview/(?:render|warm)|reference-file|compare-reference|beat/generate)",
      "projects/[^/]+/(?:agent/chat|album/(?:negotiate|process)|dsp/(?:process|reference-file)|jobs/.+|preview/(?:render|warm)|separate|split|session)",
    ].join("|") +
    ")/?$",
);

/** True for the requests that upload audio or start DSP/LLM work. */
export function isHeavyRequest(method: string, pathname: string): boolean {
  return method === "POST" && HEAVY_ROUTE.test(pathname);
}

function tooManyRequests(request: Request): Response {
  const headers = new Headers({
    "content-type": "application/json",
    "retry-after": String(RETRY_AFTER_SECONDS),
  });
  // The container's CORS middleware never sees this response. Without the
  // header the browser would hide the 429 behind a generic network error. The
  // body is a constant, so any origin may read it.
  if (request.headers.has("origin")) {
    headers.set("access-control-allow-origin", "*");
  }
  return new Response(
    JSON.stringify({
      detail: "Demasiadas solicitudes. Espera un minuto y prueba de nuevo.",
    }),
    { status: 429, headers },
  );
}

async function allows(limiter: RateLimiter | undefined, key: string): Promise<boolean> {
  if (!limiter) return true;
  try {
    return (await limiter.limit({ key })).success;
  } catch (error) {
    // Fail open: a limiter outage must not take the API down.
    console.error("rate limiter unavailable:", error);
    return true;
  }
}

/** The 429 to send, or null when the request may continue. */
export async function enforceRateLimit(
  request: Request,
  env: RateLimitEnv,
): Promise<Response | null> {
  // A blocked preflight would surface as a CORS failure, not as a limit.
  if (request.method === "OPTIONS") return null;

  // Set by Cloudflare on every request; clients cannot forge it.
  const key = request.headers.get("cf-connecting-ip");
  if (!key) return null;

  if (!(await allows(env.RATE_LIMIT_GENERAL, key))) return tooManyRequests(request);
  if (
    isHeavyRequest(request.method, new URL(request.url).pathname) &&
    !(await allows(env.RATE_LIMIT_HEAVY, key))
  ) {
    return tooManyRequests(request);
  }
  return null;
}
