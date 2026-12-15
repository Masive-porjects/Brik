import type { IntentProfile } from "@midimastering/agent";
import { getKnownUserId } from "./knownUser";
import { LICENSE_KEY_STORAGE_KEY } from "./licenseStorage";

export type { IntentProfile };

import { API_BASE } from "./config";
import { fetchWithColdStartRetry } from "./coldStartRetry";
import { createClient } from "@/lib/supabase/client";
import { purgeUserScopedState } from "@/lib/purgeUserState";

/** Thrown when an API call fails. Carries the HTTP status code. */
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    /**
     * False when the response carried no machine-readable `detail`: CORS
     * rejection, offline, DNS failure, or a proxy error page instead of JSON.
     * Callers use it to show a transport-level message instead of a generic one.
     */
    public hasDetail: boolean = true,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** Measured metrics of the final master (nulls: cache-hit path measures best-effort). */
export interface MasterResultMetrics {
  integrated_lufs: number | null;
  true_peak_db: number | null;
  crest_factor_db: number | null;
  limiter_ceiling_db: number | null;
  duration_seconds: number | null;
  sample_rate: number | null;
  output_bit_depth: number | null;
}

/** Single out-of-tolerance metric found by the Layer 2 gate. */
export interface ValidationIssue {
  metric: "lufs" | "crest" | "true_peak";
  measured: number;
  expected: string;
  message_es: string;
}

/** Post-master validation verdict (null when nothing to validate). */
export interface ValidationReport {
  status: "ok" | "warning";
  issues: ValidationIssue[];
  retry_recommended: boolean;
  retry_applied?: boolean;
  suggested_preset_id?: string | null;
  note?: string | null;
}

/** Delivery compliance report (Compliance Phase 1) — what the engine
 *  actually did to the delivered file. Nullable metrics stay null when
 *  they were never measured (pure passthrough, pre-built cache hits). */
export interface MasteringReport {
  input_sr: number | null; // SR del archivo subido
  output_sr: number | null; // SR entregado (después de SRC)
  output_bit_depth: number | null;
  lufs_i: number | null; // loudness integrada medida del entregado
  true_peak_dbtp: number | null;
  lra: number | null;
  crest_factor_db: number | null;
  target_lufs: number | null; // target REAL usado (null = no se aplicó loudness)
  warnings: string[]; // en español neutro latinoamericano
  /** Set only when the master landed clearly under target_lufs (Bloque 5B, IA5). */
  loudness_shortfall?: LoudnessShortfall | null;
  /** Set only when the stereo guard trimmed the side (master-quality-pass S1). */
  stereo_guard?: StereoGuardReport | null;
  /** Set only when the master was matched to a reference (master-quality-pass S4). */
  reference_match?: ReferenceMatchReport | null;
}

export interface StereoGuardReport {
  input_correlation: number | null;
  correlation_before_guard: number | null;
  output_correlation: number | null;
  side_trim_db: number | null;
  reverb_side_trim_db: number | null;
}

export interface ReferenceMatchReport {
  /** Gain per band centre (Hz, as a string key) the match applied, in dB. */
  band_gains_db: Record<string, number>;
  reference_lufs: number | null;
  reference_correlation: number | null;
  tonal_stages_replaced: string[];
}

export interface LoudnessShortfall {
  target_lufs: number;
  reached_lufs: number;
  gain_needed_db: number | null;
  gain_applied_db: number | null;
  /** gain_capped: the +6 dB loudness cap held it to keep the dynamics. */
  reason: "gain_capped" | "limiter";
}

/**
 * Lifecycle of the Mix Engine output of a session (backend contract, T2).
 * ``completed`` is the ONLY value that makes ``mix_path`` masterable, so it
 * is also the client-side meaning of ``hasMix`` (see ``hasCompletedMix``).
 * Optional here so sessions saved before the field existed keep typing.
 */
export type MixStatus = "none" | "processing" | "completed" | "failed";

/** Which audio file a mastering run consumes: the uploaded original or the
 *  delivered Mix Engine output (``POST /process?source=``). */
export type MasterSource = "original" | "mix";

export interface SessionData {
  /** Demo (guest) sessions only; empty for a signed-in user's project. */
  session_id: string;
  /** Set when the state belongs to a signed-in user's project (Bloque 3B). */
  project_id?: string | null;
  /** The project's original this state works on. */
  asset_id?: string | null;
  status: "uploaded" | "analyzing" | "processing" | "completed" | "error";
  progress: number;
  original_path: string | null;
  original_filename: string | null;
  /** The uploaded reference's own filename (master-quality-pass S4). */
  reference_filename?: string | null;
  mastered_path: string | null;
  analysis: AnalysisResult | null;
  parameters: MasteringParameters;
  master_result?: MasterResultMetrics | null;
  validation?: ValidationReport | null;
  mastering_report?: MasteringReport | null;
  /* ── Mix Engine ── the mix is NOT the master: it lives on its own
     pointer/analysis pair so the mastering pipeline is never affected. */
  mix_path?: string | null;
  mix_analysis?: MixResult | null;
  /* Live state of the mix, owned by the backend (T2): ``processing`` while
     the pipeline runs, ``completed`` when the WAV was delivered, ``failed``
     on error (the last DELIVERED mix_path survives). Kept out of
     ``mix_analysis`` because that one is the snapshot of the last SUCCESSFUL
     mix. Absent = "none" (session predates the field). */
  mix_status?: MixStatus;
  preset_masters?: Record<
    string,
    {
      preset_id: string;
      output_path?: string | null;
      status?: string;
      progress?: number;
      master_result?: MasterResultMetrics | null;
    }
  >;
  error: string | null;
}

export interface AnalysisResult {
  integrated_lufs: number;
  /** Sample peak of the mono sum: reads lower than the real true peak. The
   *  backend's DSP decisions read it; to show a peak use {@link shownTruePeak}. */
  true_peak_db: number;
  /** Real true peak (dBTP: oversampled, every channel); null for silence and
   *  absent on analyses stored before it existed. */
  true_peak_dbtp?: number | null;
  dynamic_range_db: number;
  spectral_centroid: number;
  tempo_bpm: number;
  duration_seconds: number;
  sample_rate: number;
  channels: number;
  detected_genre: string;
  genre_confidence: number;
  /** "user" when `detected_genre` is the genre the user picked. */
  genre_source?: "detected" | "user";
  /** The detector's own guess while the user's genre is in charge. */
  auto_genre?: string | null;
  auto_genre_confidence?: number | null;
  crest_factor_db?: number;
  is_already_mastered?: boolean;
  mastering_confidence?: number;
}

/** The peak a user reads: the real true peak, else the stored one (older analyses). */
export function shownTruePeak(
  analysis: Pick<AnalysisResult, "true_peak_db" | "true_peak_dbtp"> | null | undefined,
): number | undefined {
  if (!analysis) return undefined;
  return analysis.true_peak_dbtp ?? analysis.true_peak_db;
}

/** Module-based mastering controls (replaces old fixed presets). */
export interface MasteringParameters {
  clarity_wet: number;
  clarity_brightness_db: number;
  compression_ratio: number;
  limiter_ceiling_db: number;
  transient_boost_db: number;
  saturation_drive_db: number;
  saturation_warmth_db: number;
  stereo_width: number;
  haas_delay_ms: number;
  output_bit_depth: number;
  target_lufs_db?: number;
  /* ── Delivery / Compliance (Phase 1) ── defaults mirror the backend
     (models/audio.py) so an untouched form stays byte-identical neutral. */
  processing_mode: "master" | "transparent";
  platform_target?: "spotify" | "apple_music" | "youtube" | "tidal" | "custom";
  output_sr: "same_as_input" | "44100" | "48000" | "96000";
  strict_mode: boolean;
  /** Master against the uploaded reference (master-quality-pass S4): the
   *  backend matches its tone and loudness. Omitted = today's chain. */
  reference_match_enabled?: boolean;
}

export const DEFAULT_PARAMS: MasteringParameters = {
  clarity_wet: 0.15,
  clarity_brightness_db: 1.0,
  compression_ratio: 2.0,
  limiter_ceiling_db: -1.0,
  transient_boost_db: 0.0,
  saturation_drive_db: 0.0,
  saturation_warmth_db: 0.0,
  stereo_width: 1.0,
  haas_delay_ms: 0.0,
  output_bit_depth: 24,
  processing_mode: "master",
  output_sr: "same_as_input",
  strict_mode: false,
};

export async function uploadAudio(
  file: File,
  onProgress?: (pct: number) => void,
): Promise<SessionData> {
  const accessToken = await getVerifiedAccessToken();
  if (!accessToken) {
    // Fail closed: getSession could not verify an identity. Never send an
    // anonymous upload or a token read from browser storage.
    throw new ApiError(
      "No se pudo verificar tu sesión. Inicia sesión nuevamente para continuar.",
      401,
    );
  }

  const formData = new FormData();
  formData.append("file", file);

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();

    // Real upload progress (bytes sent vs total file size).
    xhr.upload.onprogress = (e: ProgressEvent) => {
      if (e.lengthComputable && onProgress) {
        onProgress(Math.round((e.loaded / e.total) * 100));
      }
    };

    xhr.open("POST", `${API_BASE}/upload`, true);
    xhr.withCredentials = true;

    if (accessToken) {
      xhr.setRequestHeader("Authorization", `Bearer ${accessToken}`);
    }

    xhr.onload = () => {
      if (xhr.status === 401) {
        void handleUnauthorized();
        reject(new ApiError("Sesión expirada o inválida", 401, true));
        return;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.(100);
        const payload = xhr.response as SessionData | null;
        if (!payload || typeof payload !== "object" || !payload.session_id) {
          // 2xx with no parseable session: never let a null reach the caller.
          reject(new ApiError("Audio engine returned an empty response", xhr.status, false));
          return;
        }
        resolve(payload);
      } else {
        // `responseType = "json"` makes `responseText` throw (InvalidStateError),
        // so the already-parsed body is the only reliable source for the
        // backend's `detail`. It is null when the server sent non-JSON, e.g. a
        // proxy error page or a CORS-rejected response.
        const body = xhr.response as { detail?: unknown } | null;
        const raw = body && typeof body === "object" ? body.detail : undefined;
        let detail: string | null = null;
        if (typeof raw === "string" && raw.trim().length > 0) {
          detail = raw;
        } else if (raw != null) {
          detail = JSON.stringify(raw);
        }
        reject(
          new ApiError(
            detail ?? "Audio engine request failed",
            xhr.status,
            detail !== null,
          ),
        );
      }
    };

    // Transport-level failure: CORS rejection, DNS, offline, connection reset.
    xhr.onerror = () => reject(new ApiError("Audio engine unreachable", 0, false));
    xhr.responseType = "json";
    xhr.send(formData);
  });
}

/**
 * Who a session read acts for. `authenticated` (the default) uses the strict
 * path and never degrades to anonymous. `anonymous-demo` must be requested
 * explicitly by a caller that is in the guest flow; a token failure never
 * selects it.
 */
export type SessionIdentity = "authenticated" | "anonymous-demo";

/** One GET /session/{id} request with the identity the caller selected. */
function sessionStatusRequest(
  sessionId: string,
  identity: SessionIdentity,
): Promise<Response> {
  const url = `${API_BASE}/session/${sessionId}`;
  if (identity === "anonymous-demo") {
    // License-only by explicit choice: no token lookup happens here.
    return fetchWithColdStartRetry(url, { headers: { ...licenseHeaders() } });
  }
  return strictAuthFetch(url, { headers: { ...licenseHeaders() } });
}

export async function getSession(
  sessionId: string,
  identity: SessionIdentity = "authenticated",
): Promise<SessionData> {
  const res = await sessionStatusRequest(sessionId, identity);
  if (!res.ok) throw new ApiError("Session not found", res.status);
  return res.json();
}

export interface ProcessingProgress {
  progress: number; // 0.0 - 1.0 from the backend
  status: string;
  /** Motivo del fallo cuando `status === "error"` ("Analysis failed: ..."). */
  error: string | null;
}

export async function getProcessingProgress(
  sessionId: string,
  identity: SessionIdentity = "authenticated",
): Promise<ProcessingProgress> {
  const res = await sessionStatusRequest(sessionId, identity);
  if (!res.ok) throw new ApiError(`Progress fetch failed: ${res.status}`, res.status);
  const data = (await res.json()) as SessionData;
  return {
    progress: data.progress ?? 0,
    status: data.status ?? "",
    error: data.error ?? null,
  };
}

/** Upload the reference to master against (`POST /session/{id}/reference-file`).
 *  Resolves to the reference's own filename as the backend stored it. */
export async function uploadReferenceFile(sessionId: string, file: File): Promise<string> {
  const form = new FormData();
  form.append("file", file);
  const res = await apiRequest(`${API_BASE}/session/${sessionId}/reference-file`, {
    method: "POST",
    body: form,
  });
  const body = (await res.json()) as { reference_filename: string };
  return body.reference_filename;
}

export async function processAudio(
  sessionId: string,
  parameters: MasteringParameters,
  signal?: AbortSignal,
  presetId?: string,
  source?: MasterSource,
): Promise<SessionData> {
  const url = new URL(`${API_BASE}/session/${sessionId}/process`);
  if (presetId) {
    url.searchParams.set("preset_id", presetId);
  }
  // Explicit source (T2): the client decides WHICH file the run consumes
  // instead of relying on the backend's smart default. Omitting it keeps the
  // historic smart resolution (mix only when it is completed and on disk).
  if (source) {
    url.searchParams.set("source", source);
  }
  const res = await authorizedFetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(parameters),
    signal,
  });
  if (!res.ok) {
    const detail = await res
      .json()
      .catch(() => ({ detail: undefined }))
      .then((b) => (b as { detail?: unknown }).detail);
    // Surfacing strategy for transient/infrastructure failures on /process:
    // the backend raw detail for a 502 (gateway/timeout) or 404 (in-memory
    // session lost to a restart) is not actionable — the fix is to re-upload
    // the file. Detect those and show a clear retry prompt instead of a raw
    // backend string, so the app never dies silently mid-master.
    const retryUpload = (reason: string) =>
      new Error(
        `${reason} El servidor no pudo completar el procesamiento. Vuelve a subir el archivo para empezar de nuevo.`,
      );
    switch (res.status) {
      case 502:
        throw retryUpload("El servidor de audio no respondió (502).");
      case 404:
        throw retryUpload("La sesión expiró (404).");
      default:
        // Surface the backend's detail (e.g. strict_mode 422 rejection) the
        // same way uploadAudio does — never swallow the message.
        throw new Error(
          (detail as string | undefined) || "Processing failed",
        );
    }
  }
  return res.json();
}

export async function resetSession(
  sessionId: string,
  signal?: AbortSignal,
): Promise<SessionData> {
  const res = await authorizedFetch(`${API_BASE}/session/${sessionId}/reset`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    signal,
  });
  if (!res.ok) throw new Error("Reset failed");
  return res.json();
}

export function getAudioUrl(
  sessionId: string,
  type: "original" | "mastered",
  presetId?: string,
): string {
  let url = `${API_BASE}/session/${sessionId}/audio/${type}`;
  if (type === "mastered" && presetId) {
    url += `?preset_id=${encodeURIComponent(presetId)}`;
  }
  return url;
}

export function getDownloadUrl(
  sessionId: string,
  format: "wav" | "mp3",
  presetId?: string,
): string {
  let url = `${API_BASE}/session/${sessionId}/download/${format}`;
  if (presetId) {
    url += `?preset_id=${encodeURIComponent(presetId)}`;
  }
  return url;
}

/* ── Crudo Reference (Layer 3 fair A/B) ─────────────── */

/** Result of the on-demand neutral (Crudo) reference render. */
export interface ReferenceResult {
  reference_path: string;
  target_lufs: number;
  source_preset_id: string;
}

/**
 * Render the neutral reference loudness-matched to the preset master:
 * natural chain character + the preset's target_lufs/limiter ceiling.
 * Cached server-side per session+preset.
 */
export async function renderReference(
  sessionId: string,
  presetId: string,
): Promise<ReferenceResult> {
  const res = await authorizedFetch(
    `${API_BASE}/session/${sessionId}/reference/${encodeURIComponent(presetId)}`,
    { method: "POST" },
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Reference render failed" }));
    throw new Error(err.detail || "Reference render failed");
  }
  return res.json();
}

export function getReferenceAudioUrl(sessionId: string, presetId: string): string {
  return `${API_BASE}/session/${sessionId}/audio/reference/${encodeURIComponent(presetId)}`;
}

/* ── License ──────────────────────────────────────────── */

export function getStoredLicenseKey(): string | null {
  if (typeof window === "undefined") return null;
  // sessionStorage se borra al cerrar la pestaña — así cada sesión pide la clave
  return sessionStorage.getItem(LICENSE_KEY_STORAGE_KEY);
}

export function licenseHeaders(): Record<string, string> {
  const key = getStoredLicenseKey();
  return key ? { "X-License-Key": key } : {};
}

/**
 * Headers for the authenticated `/projects/*` endpoints.
 *
 * Extends {@link licenseHeaders} with the Supabase bearer token the backend
 * requires (`api/auth.py` `get_user_context`); in production the token is what
 * resolves the caller to a user, and without it every `/projects/*` call is a
 * 401. `getSession()` reads the stored session and works outside React.
 *
 * With no known user (guest, local dev without Supabase) it never throws: a
 * missing or unreadable session yields only the license headers, so the call
 * still reaches the backend anonymously and the dev fallback applies.
 *
 * With a known signed-in user ({@link getKnownUserId}) it never degrades to
 * anonymous: a `getSession()` that throws, reports an error, or comes back
 * empty is refused with `ApiError(401)` before any request is sent. Sending
 * the user's own calls without the bearer would turn them into 404s and
 * prompt a re-upload that orphans the original session (Bloque 2 U6).
 */
export async function authHeaders(): Promise<Record<string, string>> {
  return buildIdentityHeaders(getKnownUserId() !== null);
}

/**
 * Shared body of {@link authHeaders} and {@link identityHeaders}.
 * `strict`: a session that cannot be read, or is missing, is an error instead
 * of an anonymous call.
 */
async function buildIdentityHeaders(strict: boolean): Promise<Record<string, string>> {
  const headers: Record<string, string> = { ...licenseHeaders() };
  let token: string | undefined;
  try {
    const result = await createClient().auth.getSession();
    // A missing or malformed result is a failed read, like an error.
    if (!result || result.error) throw new Error("session read failed");
    token = result.data?.session?.access_token;
  } catch {
    if (strict) throw new ApiError(IDENTITY_UNVERIFIED, 401);
    return headers;
  }
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  } else if (strict && getKnownUserId() !== null) {
    // A known user whose stored session is gone: identity lost, not a guest.
    throw new ApiError(IDENTITY_UNVERIFIED, 401);
  }
  return headers;
}

/**
 * Headers for calls that need an identity (SongStarter).
 *
 * Unlike {@link authHeaders}, a failure to READ the session is never treated
 * as "signed out": `getSession()` throwing or reporting an error means the
 * identity is unknown, so the call is refused with `ApiError(401)` instead of
 * going out anonymously (which would, e.g., create an anonymous demo session
 * for a signed-in user). A session that verifiably does not exist still yields
 * the license-only headers of an anonymous call, unless the browser knows a
 * user is signed in: then the missing session is refused as well.
 */
export async function identityHeaders(): Promise<Record<string, string>> {
  return buildIdentityHeaders(true);
}

const IDENTITY_UNVERIFIED = "Session could not be verified";

/**
 * Intenta refrescar la sesión de Supabase después de un 401.
 *
 * Si el refresh tiene éxito (devuelve una sesión con access_token), se actualiza
 * el almacenamiento local y se devuelve `true` para que el caller reintente la
 * petición con el token nuevo. Si falla o no hay sesión, se devuelve `false`
 * y el caller decide si cerrar sesión.
 */
export async function tryRefreshSession(): Promise<boolean> {
  try {
    const {
      data: { session },
    } = await createClient().auth.refreshSession();
    if (session?.access_token) {
      return true;
    }
    return false;
  } catch {
    return false;
  }
}

/** Refresh the Supabase session and return its current access token, if any. */
async function refreshAccessToken(): Promise<string | null> {
  try {
    const {
      data: { session },
    } = await createClient().auth.refreshSession();
    return session?.access_token || null;
  } catch {
    return null;
  }
}

/** End an unrecoverable authenticated flow using the app's login recovery. */
async function signOutAndRedirectToLogin(): Promise<void> {
  try {
    await createClient().auth.signOut();
  } catch {
    // Continue to login even when Supabase cannot clear the local session.
  }
  try {
    await purgeUserScopedState();
  } catch {
    // Continue to login even if a browser sink is unavailable.
  }
  if (typeof window !== "undefined") {
    window.location.href = "/login";
  }
}

/**
 * Fetch for endpoints that require a verified Studio identity.
 *
 * Unlike {@link authHeaders}, this path never falls back to license-only
 * headers. It refreshes once when no current token exists, and once after an
 * endpoint 401; an unrecoverable session is signed out and sent to login.
 */
export async function strictAuthFetch(
  input: RequestInfo | URL,
  init: RequestInit = {},
): Promise<Response> {
  // Refresh budget for the WHOLE operation: one refresh in total, whether it
  // happens before the first request (no usable token) or after a 401. Once
  // spent, a second 401 is final, so no refresh loop is possible.
  let refreshBudget = 1;
  const refreshWithinBudget = async (): Promise<string | null> => {
    if (refreshBudget <= 0) return null;
    refreshBudget -= 1;
    return refreshAccessToken();
  };

  let accessToken: string | null = null;
  try {
    const {
      data: { session },
    } = await createClient().auth.getSession();
    accessToken = session?.access_token || null;
  } catch {
    // A failed session lookup must be recovered before making this request.
  }

  if (!accessToken) {
    accessToken = await refreshWithinBudget();
    if (!accessToken) {
      await signOutAndRedirectToLogin();
      throw new ApiError(
        "Tu sesión expiró o no está disponible. Inicia sesión nuevamente para continuar.",
        401,
      );
    }
  }

  const withToken = (token: string): RequestInit => ({
    ...init,
    headers: {
      ...(init.headers as Record<string, string> | undefined),
      Authorization: `Bearer ${token}`,
    },
  });

  let response = await fetchWithColdStartRetry(input, withToken(accessToken));
  if (response.status === 401) {
    const refreshedToken = await refreshWithinBudget();
    if (refreshedToken) {
      response = await fetchWithColdStartRetry(input, withToken(refreshedToken));
    }
  }

  if (response.status === 401) {
    await signOutAndRedirectToLogin();
    throw new ApiError(
      "Tu sesión expiró o no pudo recuperarse. Inicia sesión nuevamente para continuar.",
      401,
    );
  }

  return response;
}

/**
 * Return the access token from the current Supabase session only.
 *
 * `getSession()` is the single identity source: a token left in browser
 * storage by a previous user is never read. When no identity can be verified,
 * the existing recovery runs and the caller aborts without sending the
 * request. No refresh is attempted here, so no retry loop is introduced.
 */
async function getVerifiedAccessToken(): Promise<string | null> {
  try {
    const {
      data: { session },
    } = await createClient().auth.getSession();
    if (session?.access_token) {
      return session.access_token;
    }
  } catch {
    // No browser client or getSession failed: no verified identity exists.
  }

  await signOutAndRedirectToLogin();
  return null;
}

/**
 * Limpia la sesión de Supabase y redirige al login cuando el backend devuelve 401.
 *
 * Intenta primero `refreshSession()` para renovar el token silenciosamente.
 * Solo si el refresh falla, hace signOut y redirige a /login.
 * Nunca lanza.
 */
export async function handleUnauthorized(): Promise<void> {
  // Intentar refresh antes de dar de baja la sesión.
  const refreshed = await tryRefreshSession();
  if (refreshed) {
    console.log("[handleUnauthorized] Sesión refrescada exitosamente. No se redirige.");
    return;
  }

  // Refresh falló: cerrar sesión y redirigir.
  await signOutAndRedirectToLogin();
}

/**
 * Low-level authorized fetch for every session-, job- and media-scoped
 * backend call (the backend answers those only to the session's owner).
 *
 * - Merges {@link authHeaders} into `init.headers`: `Authorization: Bearer
 *   <token>` when the user is signed in, license headers only when anonymous.
 * - A 401 on a request that carried a bearer refreshes once and retries; a
 *   persistent 401 runs {@link handleUnauthorized} and throws `ApiError(401)`.
 * - An anonymous request never triggers the refresh/login path: its response,
 *   401 included, is returned as-is, exactly as a plain `fetch` would.
 * - Other non-OK responses (e.g. 404 for a missing or foreign session) are
 *   returned so callers keep their own error parsing.
 */
export async function authorizedFetch(
  input: RequestInfo | URL,
  init: RequestInit = {},
): Promise<Response> {
  return fetchWithAuthHeaders(input, init, false);
}

/**
 * Shared body of {@link authorizedFetch} and {@link apiRequest}: one header
 * builder ({@link authHeaders}) and one refresh-and-retry path.
 * `refreshAnonymous` keeps apiRequest's historic behaviour of also trying a
 * refresh after a 401 on a request sent without a bearer.
 */
async function fetchWithAuthHeaders(
  input: RequestInfo | URL,
  init: RequestInit,
  refreshAnonymous: boolean,
): Promise<Response> {
  const buildInit = async (): Promise<{ init: RequestInit; hasBearer: boolean }> => {
    const auth = await authHeaders();
    return {
      init: {
        ...init,
        headers: {
          ...(init.headers as Record<string, string> | undefined),
          ...auth,
        },
      } as RequestInit,
      hasBearer: Boolean(auth.Authorization),
    };
  };

  const first = await buildInit();
  let res = await fetchWithColdStartRetry(input, first.init);
  if (res.status !== 401 || (!first.hasBearer && !refreshAnonymous)) return res;

  // En 401, intentar refresh + retry una sola vez antes de rendirse.
  if (await tryRefreshSession()) {
    res = await fetchWithColdStartRetry(input, (await buildInit()).init);
  }

  if (res.status === 401) {
    // Refresh falló (o reintento volvió 401): cerrar sesión y redirigir.
    void handleUnauthorized();
    throw new ApiError("Sesión expirada o inválida", 401, true);
  }

  return res;
}

/**
 * Wrapper centralizado de fetch para llamadas al backend.
 *
 * - Adjunta automáticamente `Authorization: Bearer <token>` vía `authHeaders()`
 *   a cada petición contra `API_BASE`.
 * - Intercepta respuestas 401: limpia la sesión de Supabase y redirige a `/login`
 *   en lugar de dejar que la app siga intentando con un token caducado.
 * - Lanza `ApiError` para respuestas no-OK (excepto 401, que se gestiona aparte).
 *
 * Úsalo en lugar de `fetch` directo para todas las llamadas al backend.
 */
/** A readable message from a FastAPI `detail`: string, string or `msg` list, or JSON. */
function detailMessage(raw: unknown): string | null {
  if (typeof raw === "string" && raw.trim().length > 0) return raw;
  if (Array.isArray(raw)) {
    const messages = raw
      .map((item) =>
        item && typeof item === "object" && typeof (item as { msg?: unknown }).msg === "string"
          ? (item as { msg: string }).msg
          : null,
      )
      .filter((msg): msg is string => Boolean(msg));
    if (messages.length > 0) return messages.join("; ");
  }
  return raw != null ? JSON.stringify(raw) : null;
}

/** Single GET/POST helper: auth headers, then the backend's `detail` on failure. */
export async function apiRequest(
  input: RequestInfo | URL,
  init: RequestInit = {},
): Promise<Response> {
  const res = await fetchWithAuthHeaders(input, init, true);

  if (!res.ok) {
    // Preserve the backend's `detail` so a rejected request (422 duration cap,
    // 409 session state, 403 licence…) reaches the user as the message the API
    // wrote, never a bare "Request failed with status N". A non-JSON body (a
    // proxy error page, a CORS rejection) leaves `hasDetail` false so callers
    // can show a transport-level message instead.
    const body = await res.json().catch(() => null);
    const detail = detailMessage((body as { detail?: unknown } | null)?.detail);
    throw new ApiError(
      detail ?? `Request failed with status ${res.status}`,
      res.status,
      detail !== null,
    );
  }

  return res;
}

export interface LicenseStatus {
  licensed: boolean;
  message: string;
}

/** A license status read slower than this is unknown, never "unlicensed". */
export const LICENSE_CHECK_TIMEOUT_MS = 8_000;
/** Activation gives up after this, so the Activate button never stays stuck. */
export const LICENSE_ACTIVATE_TIMEOUT_MS = 15_000;

export interface LicenseRequestOptions {
  /** Aborts the request (for example when the component unmounts). */
  signal?: AbortSignal;
  timeoutMs?: number;
}

function abortedError(): DOMException {
  return new DOMException("Aborted", "AbortError");
}

/**
 * Runs `request` with a signal that aborts after `timeoutMs` or when `outer`
 * aborts. The race guarantees the call settles in bounded time even if the
 * transport ignores the signal. A timeout surfaces as
 * `ApiError(status 0, hasDetail false)`; an outer abort as an `AbortError`.
 */
async function withLicenseTimeout<T>(
  label: string,
  timeoutMs: number,
  outer: AbortSignal | undefined,
  request: (signal: AbortSignal) => Promise<T>,
): Promise<T> {
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const forwardAbort = () => controller.abort();
  if (outer?.aborted) controller.abort();
  else outer?.addEventListener("abort", forwardAbort, { once: true });

  const aborted = new Promise<never>((_, reject) => {
    const fail = () => reject(abortedError());
    if (controller.signal.aborted) fail();
    else controller.signal.addEventListener("abort", fail, { once: true });
  });

  try {
    return await Promise.race([request(controller.signal), aborted]);
  } catch (err) {
    if (timedOut) throw new ApiError(`${label} timed out`, 0, false);
    throw err;
  } finally {
    clearTimeout(timer);
    outer?.removeEventListener("abort", forwardAbort);
  }
}

/**
 * Reads whether this backend requires a license. Only a 200 answer is a
 * verdict: a non-OK status, a network failure or a timeout rejects, so the
 * caller treats the license as unknown and retries instead of locking the
 * studio. The backend guards (`require_license`) stay the real enforcement.
 */
export async function checkLicense(
  options: LicenseRequestOptions = {},
): Promise<LicenseStatus> {
  return withLicenseTimeout(
    "License check",
    options.timeoutMs ?? LICENSE_CHECK_TIMEOUT_MS,
    options.signal,
    async (signal) => {
      const res = await fetchWithColdStartRetry(`${API_BASE}/license/status`, { signal });
      if (!res.ok) {
        throw new ApiError(`License check failed with status ${res.status}`, res.status, false);
      }
      return (await res.json()) as LicenseStatus;
    },
  );
}

export async function activateLicense(
  key: string,
  options: LicenseRequestOptions = {},
): Promise<{ success: boolean; message: string }> {
  return withLicenseTimeout(
    "License activation",
    options.timeoutMs ?? LICENSE_ACTIVATE_TIMEOUT_MS,
    options.signal,
    async (signal) => {
      const res = await fetchWithColdStartRetry(`${API_BASE}/license/activate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key }),
        signal,
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Activación fallida" }));
        throw new Error(err.detail || "Activación fallida");
      }
      return res.json();
    },
  );
}

/* ── Stem Splitter ───────────────────────────────────── */

export interface StemSplitResult {
  session_id: string;
  status: string;
  stems: Record<string, string>;
  sample_rate: number;
  duration_seconds: number;
  /** Six-stem separation only: guitar, piano, rest (Bloque 6 Q1). */
  instruments?: string[];
}

export async function splitStems(
  sessionId: string,
  /** Omitted: the backend's model (flag DEMUCS_6S, Bloque 6 Q1). */
  model?: string,
): Promise<StemSplitResult> {
  const query = model ? `?model=${encodeURIComponent(model)}` : "";
  const res = await authorizedFetch(
    `${API_BASE}/session/${sessionId}/split${query}`,
    { method: "POST" },
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Stem split failed" }));
    throw new Error(err.detail || "Stem split failed");
  }
  return res.json();
}

export async function listStems(sessionId: string): Promise<StemSplitResult> {
  const res = await authorizedFetch(`${API_BASE}/session/${sessionId}/stems`);
  if (!res.ok) throw new Error("Failed to list stems");
  return res.json();
}

export function getStemUrl(sessionId: string, stemName: string): string {
  return `${API_BASE}/session/${sessionId}/stem/${stemName}`;
}

export async function downloadStem(
  sessionId: string,
  stemName: string,
): Promise<Blob> {
  const res = await authorizedFetch(
    `${API_BASE}/session/${sessionId}/stem/${stemName}`,
  );
  if (!res.ok) throw new Error("Failed to download stem");
  return res.blob();
}

export interface StemManifestEntry {
  exists: boolean;
  download_url: string | null;
  format: string;
  size_bytes: number;
  /** Six-stem instruments (guitar, piano, rest) name the canonical stem
   *  they are part of: "other" (Bloque 6 Q1). */
  part_of?: string;
}

export interface StemsManifest {
  session_id: string;
  status: string;
  stems: Record<string, StemManifestEntry>;
}

export async function fetchStemsManifest(
  sessionId: string,
): Promise<StemsManifest> {
  const res = await authorizedFetch(`${API_BASE}/session/${sessionId}/stems-manifest`);
  if (!res.ok) throw new Error("Failed to fetch stems manifest");
  return res.json();
}

/* ── Mix Engine ─────────────────────────────────────── */

/**
 * JSON payload served in the ``X-Mix-Result`` header by
 * POST /session/{id}/mix (and mirrored on the session as
 * ``mix_analysis``). Every field is optional on purpose: the backend
 * includes or omits each report depending on which DSP steps ran, so
 * parsing never breaks when a key is missing.
 */
export interface MixResult {
  analysis?: Record<string, unknown>;
  /** Real per-stem presence measured by the backend (per-stem RMS ≥
   *  −50 dBFS on the source stems). Optional/backward-compatible: older
   *  mixes without the key simply show no stem chips. */
  stem_presence?: Record<string, boolean>;
  tempo_bpm?: number | null;
  genre?: string | null;
  genre_confidence?: number | null;
  sample_rate?: number | null;
  duration_seconds?: number | null;
  pan_report?: unknown;
  dimension_report?: unknown;
  compressor_report?: unknown;
  emphasis_report?: unknown;
  qc_report?: unknown;
  versions?: Record<string, unknown> | null;
  /** T4 — stem auto-balance report (backend, only when auto_balance=true).
   *  Shape: { genre, genre_confidence, status, stem_lufs,
   *  groove_level_lufs, vocal_target_lufs, d, gains, applied }. */
  balance_report?: unknown;
  /** T5 — manual stem faders report (backend, only when a trim ≠ 0 is
   *  sent). Shape: { gains: {*_db}, applied }. */
  trim_report?: unknown;
  /** P5 — character stage report (backend, only when character ran).
   *  Shape: { profile, seed, ... }. */
  character_report?: unknown;
}

/**
 * Run the Mix Engine (8-step DSP build) for a session and return the
 * mixed WAV as a blob objectURL plus the analysis JSON parsed from the
 * ``X-Mix-Result`` response header. The optional JSON body toggles the
 * spatial dimension stage (Paso 04: tempo delay + reverb per stem):
 * ``dimensionEnabled`` defaults to ``true`` (current behaviour);
 * ``false`` routes the stems exactly like Paso 03 — the backend omits
 * ``dimension_report`` from the payload. The same body accepts the stem
 * balance options (T5/T6): ``autoBalance`` sends ``auto_balance: true``
 * (the engine measures and corrects the voice toward the genre target,
 * reporting ``balance_report``) and ``stemTrims`` sends the manual
 * faders as ``stem_trims`` (only keys ≠ 0; all-zero/absent keeps the
 * previous payload exactly — no ``trim_report``).
 */
export async function mixTracks(
  sessionId: string,
  options?: {
    signal?: AbortSignal;
    dimensionEnabled?: boolean;
    autoBalance?: boolean;
    stemTrims?: Record<string, number>;
    character?: string | null;
  },
): Promise<{ audioUrl: string; audioBlob: Blob; result: MixResult | null }> {
  const body: Record<string, unknown> = {
    dimension_enabled: options?.dimensionEnabled ?? true,
  };
  if (options?.autoBalance) body.auto_balance = true;
  const stemTrims = Object.fromEntries(
    Object.entries(options?.stemTrims ?? {}).filter(([, db]) => db !== 0),
  );
  if (Object.keys(stemTrims).length > 0) body.stem_trims = stemTrims;
  if (options?.character) body.character = options.character;
  const res = await authorizedFetch(`${API_BASE}/session/${sessionId}/mix`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    ...(options?.signal ? { signal: options.signal } : {}),
  });
  if (!res.ok) {
    const err = await res
      .json()
      .catch(() => ({ detail: "Mix failed" }));
    throw new Error(
      (err as { detail?: string }).detail || "Mix failed",
    );
  }
  const audioBlob = await res.blob();
  let result: MixResult | null = null;
  // HTTP headers are case-insensitive; read both spellings defensively.
  const raw =
    res.headers.get("X-Mix-Result") ?? res.headers.get("x-mix-result");
  if (raw) {
    try {
      result = JSON.parse(raw) as MixResult;
    } catch {
      result = null; // header malformed → analysis unavailable, audio still works
    }
  }
  return { audioUrl: URL.createObjectURL(audioBlob), audioBlob, result };
}

/** Stable URL of the persisted mix WAV (survives session reload). */
export function getMixAudioUrl(sessionId: string): string {
  return `${API_BASE}/session/${sessionId}/audio/mix`;
}

/* ── Async mix jobs ────────────────────────────────────────── */

/** Job state of a submitted mix. Same vocabulary as the mastering jobs in
 *  this file on purpose: one polling client and one UI state machine for
 *  every job kind, instead of two incompatible job systems. */
export type MixJobStatus = "processing" | "completed" | "error";

export interface MixJobAccepted {
  job_id: string;
  session_id: string;
  status: MixJobStatus;
  poll_url: string;
}

export interface MixJobState {
  job_id: string;
  kind: string;
  status: MixJobStatus;
  /** 0..100 as reported by the backend. 0 until the mix is really in R2. */
  progress: number;
  stage: string | null;
  session_id: string | null;
  /** Present once completed: presigned download URL and analysis. */
  result?: {
    download_url?: string;
    content_type?: string;
    analysis?: MixResult | null;
    mix_status?: string;
  };
  error?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

/**
 * Queue the Mix Engine for a session and return immediately.
 *
 * The blocking `mixTracks` holds the HTTP connection for the whole DSP chain,
 * which is what an edge proxy answers with 502/504 once the mix outlasts the
 * proxy timeout. This returns in milliseconds with a job id to poll.
 *
 * The options mirror the blocking endpoint exactly, so the same mix can be
 * requested either way.
 */
/** Options of a mix run, as the mix panel sets them. */
export interface MixJobOptions {
  dimensionEnabled?: boolean;
  autoBalance?: boolean;
  stemTrims?: Record<string, number>;
  character?: string | null;
}

/** The mix job request body (snake_case, backend `MixJobOptions`). */
export function mixJobBody(options?: MixJobOptions): Record<string, unknown> {
  const body: Record<string, unknown> = {
    dimension_enabled: options?.dimensionEnabled ?? true,
  };
  if (options?.autoBalance) body.auto_balance = true;
  const stemTrims = Object.fromEntries(
    Object.entries(options?.stemTrims ?? {}).filter(([, db]) => db !== 0),
  );
  if (Object.keys(stemTrims).length > 0) body.stem_trims = stemTrims;
  if (options?.character) body.character = options.character;
  return body;
}

export async function submitMixJob(
  sessionId: string,
  options?: MixJobOptions,
  signal?: AbortSignal,
): Promise<MixJobAccepted> {
  const body = mixJobBody(options);

  const res = await authorizedFetch(`${API_BASE}/jobs/mix/${sessionId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    ...(signal ? { signal } : {}),
  });
  if (!res.ok) {
    const err = await res
      .json()
      .catch(() => ({ detail: "Mix job could not be submitted" }));
    throw new ApiError(
      (err as { detail?: string }).detail || "Mix job could not be submitted",
      res.status,
    );
  }
  return res.json();
}

/** Read the current state of a submitted mix job. */
export async function getMixJobState(
  jobId: string,
  signal?: AbortSignal,
): Promise<MixJobState> {
  const res = await authorizedFetch(`${API_BASE}/jobs/mix/${encodeURIComponent(jobId)}`, {
    ...(signal ? { signal } : {}),
  });
  if (!res.ok) {
    const err = await res
      .json()
      .catch(() => ({ detail: "Mix job status check failed" }));
    throw new ApiError(
      (err as { detail?: string }).detail || "Mix job status check failed",
      res.status,
    );
  }
  return res.json();
}

/* ── Agentic producer jobs (Productor IA) ─────────────────── */

/** Job state of a submitted agent run. Same vocabulary as the mix and
 *  mastering jobs in this file on purpose: one polling client and one UI
 *  state machine for every job kind. */
export type AgentJobStatus = "processing" | "completed" | "error";

export interface AgentJobAccepted {
  job_id: string;
  session_id: string;
  status: AgentJobStatus;
  /** Backend-relative path to poll. Kept for parity with the mix job. */
  poll_url: string;
}

/** One tool the loop really executed, in order.
 *
 *  Recorded at dispatch time by the backend, never reconstructed from the
 *  state the run left behind: "it separated stems" is a fact only because the
 *  tool ran, not because a stem exists. */
export interface AgentToolExecution {
  tool: string;
  ok: boolean;
  detail: string;
  /** Raw tool payload. Includes the file paths the tool used, which the
   *  curated `mix_metrics` / `master_metrics` deliberately drop. */
  payload: Record<string, unknown>;
  error: string | null;
}

/** Bus metrics of the last render (backend: `agentic_loop.bus_metrics`).
 *
 *  The same field list the `analyze_mix_bus` tool returns, so the UI cannot
 *  read a metric the agent never measured. Null when the run never rendered. */
export interface AgentMixMetrics {
  qc_report: Record<string, unknown>;
  balance_report: Record<string, unknown> | null;
  trim_report: Record<string, unknown> | null;
  stem_presence: Record<string, boolean> | null;
  stem_lufs: Record<string, number> | null;
  tempo_bpm: number | null;
  genre: string | null;
  /** How many mix/analyze iterations the loop needed. */
  iteration: number;
}

/** Measured numbers of the delivered master.
 *
 *  The ephemeral `master_path` / `source_path` are stripped by the backend, so
 *  only measurements travel here. They remain in `tools_executed[].payload`,
 *  which is raw evidence. */
export interface AgentMasterMetrics {
  source?: "mix" | "original";
  target_lufs_db?: number | null;
  output_bit_depth?: number | null;
  integrated_lufs?: number | null;
  true_peak_db?: number | null;
  crest_factor_db?: number | null;
  lra?: number | null;
  duration_seconds?: number | null;
  /** Wall-clock seconds the mastering chain took. */
  seconds?: number;
  [key: string]: unknown;
}

/** One thing the run did, explained for the producer (backend:
 *  `services.narrative.build_narrative`).
 *
 *  Structured on purpose: `code` is a stable key the studio maps to a sentence
 *  through `useTranslation()`, and `params` carries only numbers. The backend
 *  holds no translation table, so the same run reads in Spanish or English. */
export interface AgentNarrativeItem {
  code: string;
  severity: "info" | "success" | "warning" | "error";
  params: Record<string, number | string | null>;
}

/** Where one agent output can be fetched from.
 *
 *  `durable: false` means R2 was unconfigured when the job ran: `url` is null
 *  and `local_path` points at the backend filesystem, which does not survive a
 *  redeploy. Render the note, do not hide it. */
export interface AgentAudioAsset {
  url: string | null;
  local_path: string | null;
  durable: boolean;
  note: string | null;
}

/** One band that sits away from the genre target (mirrors backend `Deficiency`). */
export interface Deficiency {
  band_hz: number;
  delta_db: number;
  direction: "lacks" | "excess";
}

/** A processing path Brik proposes (mirrors backend `Route`). */
export interface Route {
  id: "mix_then_master" | "master_only";
  label_es: string;
  description_es: string;
  recommended: boolean;
}

/** Brik's routing verdict for one track (mirrors backend `AudioVerdict`). */
export interface AudioVerdict {
  needs_mix: boolean;
  confidence: number;
  recommended_path: "mix_then_master" | "master_only";
  reasoning_key:
    | "raw_mix_detected"
    | "finished_mix_detected"
    | "already_mastered"
    | "unmeasurable";
  deficiencies: Deficiency[];
  routes: Route[];
}

/** Decision the user (or Brik in auto mode) picked (mirrors backend `DecisionRecord`). */
export interface DecisionRecord {
  requested: "auto" | "mix_then_master" | "master_only";
  applied: "mix_then_master" | "master_only";
}

/** Before/after measurement of one completed agent job (backend `ChangeReport`).
 *
 *  Both sides are measured with the SAME meters: the band levels are
 *  full-scale referenced, and loudness comes from the standard named in
 *  `loudness_standard`. Band deltas are `after - before`, so a positive number
 *  is energy the master added.
 *
 *  `status` is never assumed: `ready` is the only value that carries numbers. */
export type AgentChangeReportStatus =
  | "ready"
  | "no_before"
  | "no_after"
  | "error";

export interface AgentChangeReport {
  status: AgentChangeReportStatus;
  /** Human reason when `status` is not `ready`. */
  message: string | null;
  /** Band centers (Hz), index-aligned with the three lists below. */
  before_bands_hz: number[];
  before_band_levels_dbfs: number[];
  after_band_levels_dbfs: number[];
  /** `after - before` per band, in dB. */
  band_deltas_db: number[];
  biggest_increase_band_hz: number | null;
  biggest_decrease_band_hz: number | null;
  before_integrated_lufs: number | null;
  after_integrated_lufs: number | null;
  lufs_delta_db: number | null;
  before_true_peak_db: number | null;
  after_true_peak_db: number | null;
  true_peak_delta_db: number | null;
  loudness_standard: string;
}

/** Where the job's change report can be fetched from.
 *
 *  `report` always travels inline, so the UI never depends on R2. `durable`
 *  false means the JSON asset did not survive the run: render the note instead
 *  of hiding it. */
export interface AgentChangeReportBlock {
  report: AgentChangeReport;
  url: string | null;
  durable: boolean;
  note: string | null;
}

/** Payload of a completed agent job: what the agent decided, did, measured
 *  and left behind. Every field comes from recorded evidence. */
export interface AgentRunResult {
  session_id: string;
  /** The model's own diagnosis, in its own words. Null when the run never got
   *  past the first turn. */
  diagnosis: string | null;
  /** The run explained step by step, in the producer's language. Optional
   *  because jobs stored before this field existed are still readable. */
  narrative?: AgentNarrativeItem[];
  iterations: number;
  /** The 9 semantic axes the mapper turned into DSP knobs. */
  intent: IntentProfile;
  analysis: AnalysisResult | null;
  /** The verdict (analysis phase only). Null for legacy runs. */
  verdict: AudioVerdict | null;
  /** The decision that was applied (after user choice or auto). */
  decision: DecisionRecord | null;
  /** Null when the run never rendered a mix. */
  mix_metrics: AgentMixMetrics | null;
  /** Null when the run never mastered. */
  master_metrics: AgentMasterMetrics | null;
  tools_executed: AgentToolExecution[];
  /** Becomes available as soon as Demucs completes, before mix/master finish. */
  stem_names?: StemName[];
  audio: {
    mix: AgentAudioAsset | null;
    master: AgentAudioAsset | null;
  };
  /** Before/after deltas of this run. Optional because jobs stored before this
   *  field existed are still readable. */
  change_report?: AgentChangeReportBlock | null;
}

export interface AgentJobState {
  job_id: string;
  kind: string;
  status: AgentJobStatus;
  /** 0..100 as reported by the backend. The loop exposes no phase callback
   *  yet, so this stays 0 until the job finishes: show an indeterminate
   *  spinner, not a progress bar. */
  progress: number;
  stage: string | null;
  session_id: string | null;
  /** Present once completed. The audio URLs inside are re-signed per read. */
  result?: Partial<AgentRunResult> & { stem_names?: StemName[] };
  error?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

/**
 * Queue the Productor IA ANALYSIS JOB for a session and return immediately.
 *
 * This runs ONLY phase 1 (diagnosis + verdict) — no Demucs, no mix, no master.
 * Returns in ~3s vs minutes for the full job. The result contains the verdict
 * so the UI can show Brik's recommendation and let the user choose a route.
 */
export async function submitAgentAnalyzeJob(
  sessionId: string,
  prompt?: string,
  signal?: AbortSignal,
): Promise<AgentJobAccepted> {
  const body: Record<string, unknown> = {};
  const clean = prompt?.trim();
  if (clean) body.prompt = clean;

  const res = await authorizedFetch(
    `${API_BASE}/jobs/agent/${encodeURIComponent(sessionId)}/analyze`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      ...(signal ? { signal } : {}),
    },
  );
  if (!res.ok) {
    const err = await res
      .json()
      .catch(() => ({ detail: "Agent analyze job could not be submitted" }));
    throw new ApiError(
      (err as { detail?: string }).detail ||
        "Agent analyze job could not be submitted",
      res.status,
    );
  }
  return res.json();
}

/**
 * Queue the Productor IA for a session and return immediately.
 *
 * There is no blocking counterpart: a full run is Demucs plus the mix chain
 * plus N LLM turns, which an edge proxy answers with 502/504 once it outlasts
 * the proxy timeout. This returns in milliseconds with a job id to poll.
 *
 * `prompt` is the user's own words ("make the vocal sit forward"). It rides on
 * the loop's first turn, so both the diagnosis and the mix see it. Omitted or
 * blank keeps the loop's default directive.
 *
 * `decision` tells the backend which route to take: "auto" (default, Brik
 * follows the verdict), "mix_then_master" (force full chain), or
 * "master_only" (skip separation, master the original directly).
 *
 * A deployment with no usable LLM credential answers 503 here, at submit time,
 * instead of starting a job that dies minutes later.
 */
export async function submitAgentJob(
  sessionId: string,
  prompt?: string,
  decision?: "auto" | "mix_then_master" | "master_only",
  signal?: AbortSignal,
): Promise<AgentJobAccepted> {
  const body: Record<string, unknown> = {};
  const clean = prompt?.trim();
  if (clean) body.prompt = clean;
  if (decision) body.decision = decision;

  const res = await authorizedFetch(
    `${API_BASE}/jobs/agent/${encodeURIComponent(sessionId)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      ...(signal ? { signal } : {}),
    },
  );
  if (!res.ok) {
    const err = await res
      .json()
      .catch(() => ({ detail: "Agent job could not be submitted" }));
    throw new ApiError(
      (err as { detail?: string }).detail || "Agent job could not be submitted",
      res.status,
    );
  }
  return res.json();
}

/**
 * Read the current state of a submitted agent job.
 *
 * Poll this for the player instead of caching a URL from an earlier response:
 * the backend re-mints each audio URL on every read, so a stored one 403s once
 * it expires.
 *
 * A job whose worker died mid-run reports `error` with an interruption
 * message, so a dead worker never leaves the UI polling forever.
 */
export async function getAgentJobStatus(
  jobId: string,
  signal?: AbortSignal,
): Promise<AgentJobState> {
  const res = await authorizedFetch(`${API_BASE}/jobs/agent/${encodeURIComponent(jobId)}`, {
    ...(signal ? { signal } : {}),
  });
  if (!res.ok) {
    const err = await res
      .json()
      .catch(() => ({ detail: "Agent job status check failed" }));
    throw new ApiError(
      (err as { detail?: string }).detail || "Agent job status check failed",
      res.status,
    );
  }
  return res.json();
}

/**
 * Stream agent job snapshots as SSE. Partial result data can contain completed
 * stems while the mix/master phases are still running. The durable status
 * endpoint remains the fallback if this stream closes before a terminal event.
 */
export async function* streamAgentJobEvents(
  jobId: string,
  signal?: AbortSignal,
): AsyncGenerator<AgentJobState> {
  // El backend manda un keep-alive cada 15 s. Si no llega NADA en 35 s, la
  // conexión está muerta: cerramos el generador en silencio para que el
  // llamador retome el polling durable en lugar de quedarse colgado.
  const CONNECT_TIMEOUT_MS = 15_000;
  const IDLE_TIMEOUT_MS = 35_000;

  const connectController = new AbortController();
  const connectTimer = setTimeout(
    () => connectController.abort(),
    CONNECT_TIMEOUT_MS,
  );
  const forwardAbort = () => connectController.abort();
  signal?.addEventListener("abort", forwardAbort, { once: true });
  // `AbortSignal` no dispara para un abort ocurrido antes del listener.
  if (signal?.aborted) connectController.abort();

  let res: Response;
  try {
    res = await authorizedFetch(
      `${API_BASE}/jobs/agent/${encodeURIComponent(jobId)}/events`,
      { signal: connectController.signal },
    );
  } catch (err) {
    signal?.removeEventListener("abort", forwardAbort);
    // Una cancelación del usuario se propaga como AbortError; un timeout de
    // conexión se reporta como error normal para que el caller haga polling.
    if (signal?.aborted) throw err;
    throw new ApiError("Agent job event stream connect timeout", 0);
  }
  // La conexión ya está abierta; el abort del usuario sigue reenviándose a
  // `connectController` para cortar el stream durante la lectura.
  clearTimeout(connectTimer);
  if (!res.ok) {
    signal?.removeEventListener("abort", forwardAbort);
    const err = await res
      .json()
      .catch(() => ({ detail: "Agent job event stream failed" }));
    throw new ApiError(
      (err as { detail?: string }).detail || "Agent job event stream failed",
      res.status,
    );
  }
  if (!res.body) {
    signal?.removeEventListener("abort", forwardAbort);
    throw new ApiError("Agent job event stream has no response body", res.status);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const decodeFrame = (frame: string): AgentJobState | null => {
    const data = frame
      .split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).replace(/^ /, ""));
    return data.length > 0 ? (JSON.parse(data.join("\n")) as AgentJobState) : null;
  };

  const readWithIdleTimeout = async (): Promise<
    ReadableStreamReadResult<Uint8Array> | "idle"
  > => {
    const pending = reader.read();
    // Si el timeout gana la carrera, el read pendiente se abandona al
    // cancelar el reader en el `finally`; evita una unhandled rejection.
    pending.catch(() => undefined);
    let timer: ReturnType<typeof setTimeout> | null = null;
    const idle = new Promise<"idle">((resolve) => {
      timer = setTimeout(() => resolve("idle"), IDLE_TIMEOUT_MS);
    });
    try {
      return await Promise.race([pending, idle]);
    } finally {
      if (timer) clearTimeout(timer);
    }
  };

  try {
    while (true) {
      const chunk = await readWithIdleTimeout();
      // Conexión inactiva: salida limpia, sin AbortError. El caller sigue con
      // `getAgentJobStatus` y el job llega igual a su estado terminal.
      if (chunk === "idle") return;
      if (chunk.value) buffer += decoder.decode(chunk.value, { stream: !chunk.done });
      if (chunk.done) buffer += decoder.decode();

      while (true) {
        const boundary = /\r?\n\r?\n/.exec(buffer);
        if (!boundary || boundary.index === undefined) break;
        const frame = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        const state = decodeFrame(frame);
        if (state) {
          yield state;
          if (state.status === "completed" || state.status === "error") return;
        }
      }

      if (chunk.done) {
        if (buffer.trim()) {
          const state = decodeFrame(buffer);
          if (state) yield state;
        }
        return;
      }
    }
  } finally {
    signal?.removeEventListener("abort", forwardAbort);
    clearTimeout(connectTimer);
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

/**
 * Chat with Brik — lightweight conversational endpoint.
 *
 * Sends a message to the chat router and returns:
 * - `reply`: Brik's text response
 * - `escalation`: optional object indicating a job should be launched
 * - `intent_updates`: optional IntentProfile if the user requested parameter changes
 *
 * This endpoint does NOT start a job itself. If `escalation` is present, the
 * caller must fire the appropriate job (`submitAgentJob` or `submitProjectMasterJob`)
 * based on `escalation.job_kind` and `escalation.payload`.
 */
export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  ts: number;
}

export interface ChatEscalation {
  action: "answer_in_chat" | "escalate_to_job";
  reason: string;
  job_kind?: "agent" | "master";
  job_payload?: Record<string, unknown>;
  updates_intent?: boolean;
  intent_delta?: Record<string, number> | null;
}

export interface ChatResponse {
  reply: string;
  escalation?: ChatEscalation;
  intent_updates?: IntentProfile;
}

export async function chatWithBrik(
  sessionId: string,
  message: string,
  history?: ChatMessage[],
  signal?: AbortSignal,
): Promise<ChatResponse> {
  const res = await authorizedFetch(`${API_BASE}/agent/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, message, history }),
    ...(signal ? { signal } : {}),
  });
  if (!res.ok) {
    const err = await res
      .json()
      .catch(() => ({ detail: "Chat request failed" }));
    throw new ApiError(
      (err as { detail?: string }).detail || "Chat request failed",
      res.status,
    );
  }
  return res.json();
}

/* ── SongStarter ──────────────────────────────────── */

export interface BeatParams {
  bpm: number;
  scale: string;
  root_note: string;
  swing_amount?: number;
}

export interface BeatResponse {
  beat_id: string;
  bpm: number;
  scale: string;
  root_note: string;
  swing_amount: number;
  duration: number;
  output_path: string;
  stems: Record<string, string>;
}

export interface SavedBeat {
  id: string;
  name?: string;
  bpm: number;
  scale: string;
  root_note: string;
  swing_amount: number;
  duration: number;
  created_at: string;
}

export async function createSession(): Promise<{ session_id: string }> {
  const res = await fetchWithColdStartRetry(`${API_BASE}/session/new`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(await identityHeaders()) },
    body: JSON.stringify({}),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Failed to create session" }));
    throw new Error(err.detail || "Failed to create session");
  }
  return res.json();
}

export async function generateBeat(
  sessionId: string,
  params: BeatParams,
): Promise<BeatResponse> {
  const res = await fetchWithColdStartRetry(
    `${API_BASE}/session/${sessionId}/beat/generate`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(await identityHeaders()) },
      body: JSON.stringify(params),
    },
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Beat generation failed" }));
    throw new Error(err.detail || "Beat generation failed");
  }
  return res.json();
}

export async function saveBeat(
  sessionId: string,
  beatId: string,
  name?: string,
  params?: BeatParams,
): Promise<{ message: string; beat_id: string }> {
  const body: Record<string, unknown> = { session_id: sessionId, beat_id: beatId };
  if (name) body.name = name;
  if (params) {
    body.bpm = params.bpm;
    body.scale = params.scale;
    body.root_note = params.root_note;
    body.swing_amount = params.swing_amount ?? 0.3;
  }
  const res = await fetchWithColdStartRetry(`${API_BASE}/beat/save`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(await identityHeaders()) },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Save failed" }));
    throw new Error(err.detail || "Save failed");
  }
  return res.json();
}

export async function listBeats(): Promise<SavedBeat[]> {
  const res = await fetchWithColdStartRetry(`${API_BASE}/beats`, {
    headers: { ...(await identityHeaders()) },
  });
  if (!res.ok) throw new Error("Failed to list beats");
  return res.json();
}

export async function getBeat(beatId: string): Promise<SavedBeat> {
  const res = await fetchWithColdStartRetry(`${API_BASE}/beat/${beatId}`, {
    headers: { ...(await identityHeaders()) },
  });
  if (!res.ok) throw new Error("Beat not found");
  return res.json();
}

export async function deleteBeat(beatId: string): Promise<{ message: string }> {
  const res = await fetchWithColdStartRetry(`${API_BASE}/beat/${beatId}`, {
    method: "DELETE",
    headers: { ...(await identityHeaders()) },
  });
  if (!res.ok) throw new Error("Failed to delete beat");
  return res.json();
}

/**
 * Obtiene el audio de un beat generado (outputs) como un Blob, autenticado.
 * Los elementos <audio> no pueden enviar Authorization, así que el caller
 * debería envolver el resultado en `URL.createObjectURL` (o usar la caché de
 * blobs de `blobCache`) y revocar la URL cuando ya no se necesite.
 */
export async function fetchBeatAudioBlob(
  sessionId: string,
  beatId: string,
  stem?: string,
): Promise<Blob> {
  let url = `${API_BASE}/session/${sessionId}/beat/${beatId}/audio`;
  if (stem) url += `?stem=${encodeURIComponent(stem)}`;
  const res = await fetchWithColdStartRetry(url, {
    headers: { ...(await identityHeaders()) },
  });
  if (!res.ok) throw new Error("Failed to fetch beat audio");
  return res.blob();
}

/**
 * Obtiene el audio de un beat guardado (projects) como un Blob, autenticado.
 */
/**
 * Signed R2 URL of a saved beat's mix ("Mis beats"). The URL goes straight
 * into an <audio> src: it carries its own authorization, so no header (and
 * never the bearer) is sent to the storage host. Saved beats keep only the mix.
 */
export async function getSavedBeatAudioUrl(
  beatId: string,
): Promise<{ url: string; expires_in: number }> {
  const res = await fetchWithColdStartRetry(`${API_BASE}/beat/${beatId}/audio`, {
    headers: { ...(await identityHeaders()) },
  });
  if (!res.ok) throw new Error("Failed to fetch saved beat audio");
  return res.json();
}

export async function downloadMastered(
  sessionId: string,
  format: "wav" | "mp3",
  presetId?: string,
): Promise<Blob> {
  let url = `${API_BASE}/session/${sessionId}/download/${format}`;
  if (presetId) {
    url += `?preset_id=${encodeURIComponent(presetId)}`;
  }
  const res = await authorizedFetch(url);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Descarga fallida" }));
    throw new Error(err.detail || "Descarga fallida");
  }
  return res.blob();
}

/* ── Project Document & State (WU3) ───────────────────────────────── */

/**
 * The four Demucs stems, in the engine's order. Mirrors the backend
 * `StemName` literal (`models/project_document.py`).
 */
export type StemName = "drums" | "bass" | "other" | "vocals";

/** Identity/presentation of one stem (no audio, no gain). Mirrors backend `StemNode`. */
export interface StemNode {
  display_name: string;
  /** 0..3, mirrors the engine order. */
  order: number;
  group_id?: string | null;
  color_token?: string | null;
  hidden: boolean;
}

/** A UI grouping of stems. Mirrors backend `Group`. */
export interface Group {
  id: string;
  display_name: string;
  order: number;
  color_token?: string | null;
}

/**
 * A pending intent change proposed by the Intelligence. Never audible on its
 * own: it becomes sound only when applied to `project_states` by the user.
 * Mirrors backend `Proposal`.
 */
export interface Proposal {
  /** UUID. */
  id: string;
  kind: "fader" | "toggle" | "master";
  payload: Record<string, unknown>;
  status: "pending" | "accepted" | "rejected";
  created_at: string;
  rationale?: string | null;
  decided_at?: string | null;
}

/** The musical intent of the mix. Mirrors backend `MixIntent`. */
export interface MixIntent {
  genre?: string | null;
  character?: string | null;
  proposals: Proposal[];
}

/** Delivery intent for the master job. Mirrors backend `MasterIntent`. */
export interface MasterIntent {
  preset_id:
    | "universal"
    | "fuego"
    | "claridad"
    | "cinta"
    | "natural"
    | "espacial"
    | "cinematico"
    | "empuje"
    | null;
  /** 7-value payload set (NOT the 5-value `MasteringParameters.platform_target`). */
  platform_target:
    | "spotify"
    | "apple_music"
    | "youtube"
    | "tidal"
    | "club"
    | "cd"
    | "custom"
    | null;
  format: "wav" | "mp3";
  /** 16..32. */
  output_bit_depth: number;
  master_name?: string | null;
  parameters?: Record<string, unknown> | null;
}

/**
 * V1 project document: intention + structure of one project. Mirrors the
 * backend `ProjectDocument` and the JSON Schema in
 * `docs/reference/specs/project_document_v1_spec.md` §3, field for field.
 */
export interface ProjectDocumentV1 {
  schema_version: 1;
  structure: {
    stems: Record<StemName, StemNode>;
    groups: Group[];
  };
  mix_intent: MixIntent;
  master_intent: MasterIntent;
  updated_by: "user" | "intelligence" | "system";
  updated_at: string | null;
}

/** GET/PUT /projects/{id}/document response, normalized to camelCase. */
export interface ProjectDocumentResponse {
  projectId: string;
  version: number;
  document: ProjectDocumentV1;
  updatedAt: string | null;
}

/** PUT /projects/{id}/document payload. `expected_version` is snake_case
 *  because the backend `DocumentPut` model has `extra="forbid"`. */
export interface PutDocumentPayload {
  document: ProjectDocumentV1;
  expected_version: number;
}

/** A single snapshot of the live mix for undo/redo. */
export interface MixSnapshot {
  faders: Record<string, number>;
  toggles: Record<string, unknown>;
  timestamp: number;
}

/** PATCH /projects/{id}/state request body (snake_case, backend contract). */
export interface MixStatePayload {
  state: {
    faders: Record<string, number>;
    toggles: Record<string, unknown>;
  };
  undo_stack: MixSnapshot[];
}

/** GET/PATCH /projects/{id}/state response, normalized to camelCase. */
export interface MixStateResponse {
  projectId: string;
  state: {
    faders: Record<string, number>;
    toggles: Record<string, unknown>;
  };
  undoStack: MixSnapshot[];
  updatedAt: string | null;
}

/** POST /projects/{id}/jobs/{mix,master} response, normalized to camelCase. */
export interface ProjectJobAccepted {
  jobId: string;
  pollUrl: string;
}

/** Raw wire shape of a project document row (snake_case from the backend). */
interface RawProjectDocumentResponse {
  project_id: string;
  version: number;
  document: ProjectDocumentV1;
  updated_at: string | null;
}

/** Raw wire shape of the mix state (snake_case from the backend). */
interface RawMixStateResponse {
  project_id: string;
  state: MixStateResponse["state"];
  undo_stack: MixSnapshot[];
  updated_at: string | null;
}

/** Raw wire shape of a project job submit (snake_case from the backend). */
interface RawProjectJobResponse {
  job_id: string;
  poll_url: string;
}

/** Normalizes a raw project document row to camelCase (B2). */
function toProjectDocumentResponse(
  raw: RawProjectDocumentResponse,
): ProjectDocumentResponse {
  return {
    projectId: raw.project_id,
    version: raw.version,
    document: raw.document,
    updatedAt: raw.updated_at,
  };
}

/** Normalizes a raw mix state row to camelCase (B2). */
function toMixStateResponse(raw: RawMixStateResponse): MixStateResponse {
  return {
    projectId: raw.project_id,
    state: raw.state,
    undoStack: raw.undo_stack ?? [],
    updatedAt: raw.updated_at,
  };
}

/** Fetches the V1 project document (bootstrap if none). */
export async function getProjectDocument(
  projectId: string
): Promise<ProjectDocumentResponse> {
  const res = await apiRequest(`${API_BASE}/projects/${projectId}/document`);
  return toProjectDocumentResponse(await res.json());
}

/** Writes the V1 project document with OCC. */
export async function putProjectDocument(
  projectId: string,
  payload: PutDocumentPayload
): Promise<ProjectDocumentResponse> {
  const res = await apiRequest(`${API_BASE}/projects/${projectId}/document`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return toProjectDocumentResponse(await res.json());
}

/** Deletes the project document (resets to bootstrap). */
export async function deleteProjectDocument(projectId: string): Promise<void> {
  await apiRequest(`${API_BASE}/projects/${projectId}/document`, {
    method: "DELETE",
  });
  // 204 No Content: no hay body que leer.
  return undefined;
}

/** Fetches the live mix state. */
export async function getProjectMixState(
  projectId: string
): Promise<MixStateResponse> {
  const res = await apiRequest(`${API_BASE}/projects/${projectId}/state`);
  return toMixStateResponse(await res.json());
}

/** Updates the live mix state (debounced by caller). The request body stays
 *  snake_case (`{ state, undo_stack }`) because the backend requires it. */
export async function patchProjectMixState(
  projectId: string,
  payload: MixStatePayload
): Promise<MixStateResponse> {
  const res = await apiRequest(`${API_BASE}/projects/${projectId}/state`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return toMixStateResponse(await res.json());
}

/** Submits a mix job for a project (returns job id + poll URL). */
export async function submitProjectMixJob(
  projectId: string,
  signal?: AbortSignal
): Promise<ProjectJobAccepted> {
  const res = await apiRequest(`${API_BASE}/projects/${projectId}/jobs/mix`, {
    method: "POST",
    signal,
  });
  const raw = (await res.json()) as RawProjectJobResponse;
  return { jobId: raw.job_id, pollUrl: raw.poll_url };
}

/** Submits a mastering job for a project (returns job id + poll URL). */
export async function submitProjectMasterJob(
  projectId: string,
  signal?: AbortSignal
): Promise<ProjectJobAccepted> {
  const res = await apiRequest(`${API_BASE}/projects/${projectId}/jobs/master`, {
    method: "POST",
    signal,
  });
  const raw = (await res.json()) as RawProjectJobResponse;
  return { jobId: raw.job_id, pollUrl: raw.poll_url };
}

/* ── Project assets (subida directa a R2) ─────────────────────────────── */

/** Tipos de asset aceptados por el backend (literal `AssetKind`). */
export type AssetKind = "original" | "stem" | "master";

/** Una fila de `projects`, normalizada a camelCase. Espeja `ProjectOut`. */
export interface ProjectOut {
  id: string;
  userId: string;
  name: string;
  bpm: number | null;
  musicalKey: string | null;
  createdAt: string | null;
  updatedAt: string | null;
}

/** Cuerpo de `POST /projects/{id}/assets/presign` (snake_case en el cable). */
export interface PresignAssetInput {
  kind: AssetKind;
  stemName?: string;
  originalFilename?: string;
  contentType?: string;
}

/** Respuesta de `POST /projects/{id}/assets/presign`, normalizada. */
export interface PresignedAsset {
  assetId: string;
  projectId: string;
  putUrl: string;
  contentType: string;
  expiresIn: number;
}

/** Cuerpo de `PATCH /projects/{id}/assets/{asset_id}` (snake_case). */
export interface AssetCompleteInput {
  durationSeconds?: number;
  sampleRate?: number;
  channels?: number;
  format?: string;
  sizeBytes?: number;
  mediaHash?: string;
}

/** Una fila de `audio_assets`, normalizada. Espeja `AssetOut`. */
export interface ProjectAsset {
  id: string;
  projectId: string;
  userId: string;
  kind: string;
  stemName: string | null;
  mediaHash: string | null;
  originalFilename: string | null;
  durationSeconds: number | null;
  sampleRate: number | null;
  channels: number | null;
  format: string | null;
  sizeBytes: number | null;
  createdAt: string | null;
}

/** Respuesta de `GET /projects/{id}/assets/{asset_id}/download`, camelCase. */
export interface AssetDownload {
  projectId: string;
  assetId: string;
  originalFilename: string | null;
  downloadUrl: string;
  expiresIn: number;
}

/** Forma cruda (snake_case) de un proyecto. */
interface RawProjectOut {
  id: string;
  user_id: string;
  name: string;
  bpm: number | null;
  musical_key: string | null;
  created_at: string | null;
  updated_at: string | null;
}

/** Forma cruda (snake_case) de la respuesta de presign. */
interface RawPresignedAsset {
  asset_id: string;
  project_id: string;
  put_url: string;
  content_type: string;
  expires_in: number;
}

/** Forma cruda (snake_case) de un asset. */
interface RawProjectAsset {
  id: string;
  project_id: string;
  user_id: string;
  kind: string;
  stem_name: string | null;
  media_hash: string | null;
  original_filename: string | null;
  duration_seconds: number | null;
  sample_rate: number | null;
  channels: number | null;
  format: string | null;
  size_bytes: number | null;
  created_at: string | null;
}

/** Forma cruda (snake_case) de la respuesta de descarga. */
interface RawAssetDownload {
  project_id: string;
  asset_id: string;
  original_filename: string | null;
  download_url: string;
  expires_in: number;
}

function toProjectOut(raw: RawProjectOut): ProjectOut {
  return {
    id: raw.id,
    userId: raw.user_id,
    name: raw.name,
    bpm: raw.bpm,
    musicalKey: raw.musical_key,
    createdAt: raw.created_at,
    updatedAt: raw.updated_at,
  };
}

function toPresignedAsset(raw: RawPresignedAsset): PresignedAsset {
  return {
    assetId: raw.asset_id,
    projectId: raw.project_id,
    putUrl: raw.put_url,
    contentType: raw.content_type,
    expiresIn: raw.expires_in,
  };
}

function toProjectAsset(raw: RawProjectAsset): ProjectAsset {
  return {
    id: raw.id,
    projectId: raw.project_id,
    userId: raw.user_id,
    kind: raw.kind,
    stemName: raw.stem_name,
    mediaHash: raw.media_hash,
    originalFilename: raw.original_filename,
    durationSeconds: raw.duration_seconds,
    sampleRate: raw.sample_rate,
    channels: raw.channels,
    format: raw.format,
    sizeBytes: raw.size_bytes,
    createdAt: raw.created_at,
  };
}

function toAssetDownload(raw: RawAssetDownload): AssetDownload {
  return {
    projectId: raw.project_id,
    assetId: raw.asset_id,
    originalFilename: raw.original_filename,
    downloadUrl: raw.download_url,
    expiresIn: raw.expires_in,
  };
}

/** Crea un proyecto del llamador. */
export async function createProject(
  name: string,
  opts?: { bpm?: number; musicalKey?: string }
): Promise<ProjectOut> {
  const body: Record<string, unknown> = { name };
  if (opts?.bpm !== undefined) body.bpm = opts.bpm;
  if (opts?.musicalKey !== undefined) body.musical_key = opts.musicalKey;
  const res = await apiRequest(`${API_BASE}/projects`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return toProjectOut(await res.json());
}

/** Lista los proyectos del llamador, más recientes primero. */
export async function listProjects(): Promise<ProjectOut[]> {
  const res = await apiRequest(`${API_BASE}/projects`);
  const raw = (await res.json()) as RawProjectOut[];
  return raw.map(toProjectOut);
}

/** Registra el asset y devuelve la URL firmada de subida a R2. */
export async function presignAsset(
  projectId: string,
  input: PresignAssetInput
): Promise<PresignedAsset> {
  const body: Record<string, unknown> = { kind: input.kind };
  if (input.stemName !== undefined) body.stem_name = input.stemName;
  if (input.originalFilename !== undefined) {
    body.original_filename = input.originalFilename;
  }
  if (input.contentType !== undefined) body.content_type = input.contentType;
  const res = await apiRequest(`${API_BASE}/projects/${projectId}/assets/presign`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return toPresignedAsset(await res.json());
}

/** Registra los metadatos del asset después del PUT directo a R2. */
export async function completeAsset(
  projectId: string,
  assetId: string,
  input: AssetCompleteInput
): Promise<ProjectAsset> {
  const body: Record<string, unknown> = {};
  if (input.durationSeconds !== undefined) body.duration_seconds = input.durationSeconds;
  if (input.sampleRate !== undefined) body.sample_rate = input.sampleRate;
  if (input.channels !== undefined) body.channels = input.channels;
  if (input.format !== undefined) body.format = input.format;
  if (input.sizeBytes !== undefined) body.size_bytes = input.sizeBytes;
  if (input.mediaHash !== undefined) body.media_hash = input.mediaHash;
  const res = await apiRequest(`${API_BASE}/projects/${projectId}/assets/${assetId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return toProjectAsset(await res.json());
}

/** Lista los archivos de un proyecto (original, stems, masters). */
export async function listAssets(projectId: string): Promise<ProjectAsset[]> {
  const res = await apiRequest(`${API_BASE}/projects/${projectId}/assets`);
  const raw = (await res.json()) as RawProjectAsset[];
  return raw.map(toProjectAsset);
}

/** One version of a project in the library: an original, a mix or a chosen master. */
export interface LibraryVersion {
  id: string;
  role: "original" | "mix" | "master";
  /** For a chosen master: its preset and the audio it was rendered from. */
  presetId: string | null;
  source: "original" | "mix" | null;
  originalFilename: string | null;
  createdAt: string | null;
}

/** A project in the user's library with its versions and its autosaved draft. */
export interface LibraryEntry {
  project: ProjectOut;
  versions: LibraryVersion[];
  draft: { updatedAt: string | null; presetId: string | null } | null;
  /** The latest Brik IA proposal of the project (Bloque 5), or null. */
  brik: LibraryBrik | null;
}

/** A Brik IA proposal as the library lists it. */
export interface LibraryBrik {
  decision: "pending" | "approved" | "adjusted" | "discarded";
  presetId: string;
  presetName: string;
  targetLufs: number;
  createdAt: string;
  resultLufs: number | null;
}

interface RawLibraryEntry {
  project: RawProjectOut;
  assets: Array<{
    id: string;
    role: string | null;
    preset_id: string | null;
    source: string | null;
    original_filename: string | null;
    created_at: string | null;
  }>;
  draft: { updated_at: string | null; preset_id: string | null } | null;
  brik?: {
    decision: LibraryBrik["decision"];
    preset_id: string;
    preset_name: string;
    target_lufs_db: number;
    created_at: string;
    result_lufs: number | null;
  } | null;
}

const LIBRARY_ROLES = new Set(["original", "mix", "master"]);

/** `GET /projects/library`: every live project with its versions, newest first. */
export async function listLibrary(): Promise<LibraryEntry[]> {
  const res = await apiRequest(`${API_BASE}/projects/library`);
  const raw = (await res.json()) as RawLibraryEntry[];
  return raw.map((entry) => ({
    project: toProjectOut(entry.project),
    versions: entry.assets
      .filter((asset) => asset.role !== null && LIBRARY_ROLES.has(asset.role))
      .map((asset) => ({
        id: asset.id,
        role: asset.role as LibraryVersion["role"],
        presetId: asset.preset_id,
        source: asset.source === "original" || asset.source === "mix" ? asset.source : null,
        originalFilename: asset.original_filename,
        createdAt: asset.created_at,
      })),
    draft: entry.draft ? { updatedAt: entry.draft.updated_at, presetId: entry.draft.preset_id } : null,
    brik: entry.brik
      ? {
          decision: entry.brik.decision,
          presetId: entry.brik.preset_id,
          presetName: entry.brik.preset_name,
          targetLufs: entry.brik.target_lufs_db,
          createdAt: entry.brik.created_at,
          resultLufs: entry.brik.result_lufs ?? null,
        }
      : null,
  }));
}

/** Pide una URL firmada de descarga para reproducir un asset desde la librería. */
export async function getAssetDownloadUrl(
  projectId: string,
  assetId: string
): Promise<AssetDownload> {
  const res = await apiRequest(
    `${API_BASE}/projects/${projectId}/assets/${assetId}/download`
  );
  return toAssetDownload(await res.json());
}
