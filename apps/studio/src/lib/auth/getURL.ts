/**
 * Resolves the application base URL used to build auth redirect targets
 * (OAuth callbacks, email confirmation and password-reset links).
 *
 * In the browser it is ALWAYS the current origin: the link must come back to
 * the exact host the user is on. `NEXT_PUBLIC_VERCEL_URL` names the immutable
 * deployment host, which differs from the branch alias a tester opens, and
 * `NEXT_PUBLIC_SITE_URL` would send a preview user to production.
 *
 * On the server (no window) the resolution order is:
 * 1. `NEXT_PUBLIC_SITE_URL` — canonical domain, e.g. https://www.brikmusic.online
 * 2. `NEXT_PUBLIC_VERCEL_URL` — Vercel deployment host (no scheme)
 * 3. `http://localhost:3000/` — local development fallback
 *
 * Empty variables count as unset. The result always carries a scheme and a
 * trailing slash, so callers can concatenate paths: `${getURL()}auth/confirm`.
 */
export const getURL = () => {
  let url =
    typeof window !== "undefined"
      ? window.location.origin
      : process.env.NEXT_PUBLIC_SITE_URL || process.env.NEXT_PUBLIC_VERCEL_URL || "http://localhost:3000/";

  // Vercel exposes bare hosts (no scheme); production domains must be https.
  url = url.includes("http") ? url : `https://${url}`;
  // Guarantee a trailing slash so path concatenation never produces "domainauth".
  url = url.endsWith("/") ? url : `${url}/`;
  return url;
};
