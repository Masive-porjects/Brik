/**
 * Authorized media loading.
 *
 * `<audio src>`, WaveSurfer and download links cannot carry an
 * `Authorization` header, and the backend serves a session's media only to
 * its owner. For a signed-in user, backend media URLs are fetched through
 * {@link authorizedFetch} (the shared {@link authHeaders} builder) and exposed
 * to the DOM as local `blob:` object URLs. The token never enters a URL.
 * Callers must release each object URL with {@link revokeObjectUrl}.
 *
 * Object URLs are identity-scoped: a fetch that completes after the signed-in
 * user changed is discarded instead of handed to the DOM (see
 * {@link currentMediaIdentityEpoch}).
 */
import { ApiError, authHeaders, authorizedFetch } from "./client";
import { currentMediaIdentityEpoch } from "./mediaSession";

export { revokeObjectUrl } from "./mediaSession";

export async function fetchAuthorizedObjectUrl(
  url: string,
  init: RequestInit = {},
): Promise<string> {
  const epoch = currentMediaIdentityEpoch();
  const res = await authorizedFetch(url, init);
  if (!res.ok) {
    throw new ApiError(`Media fetch failed: ${res.status}`, res.status, false);
  }
  const blob = await res.blob();
  if (epoch !== currentMediaIdentityEpoch()) {
    // The identity changed while this request was in flight: these bytes belong
    // to the previous user. Never mint an object URL for them.
    throw new ApiError(
      "Media fetch superseded by an identity change",
      401,
      false,
    );
  }
  return URL.createObjectURL(blob);
}

/**
 * The URL a media element should load.
 *
 * Signed in: an object URL fetched with the bearer header. Anonymous (no
 * token): the bare URL, unchanged, so guest sessions keep loading exactly as
 * before (streaming, range requests) without an extra download.
 */
export async function resolveMediaUrl(
  url: string,
  init: RequestInit = {},
): Promise<string> {
  const headers = await authHeaders();
  if (!headers.Authorization) return url;
  return fetchAuthorizedObjectUrl(url, init);
}
