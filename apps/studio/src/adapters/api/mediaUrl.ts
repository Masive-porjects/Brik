import { API_BASE } from "./config";

/**
 * True when the URL points at the backend API and therefore needs the bearer
 * header. Local `blob:`/`data:` URLs and third-party URLs (e.g. presigned
 * storage links) are passed through untouched: the token must never reach a
 * host other than the API.
 */
export function needsAuthorizedFetch(url: string): boolean {
  // Compare parsed origin + path segment, never a raw string prefix: a
  // prefix check would also match a hostile "https://api.example.com.evil".
  const base = typeof window !== "undefined" ? window.location.href : "http://localhost/";
  try {
    const api = new URL(API_BASE, base);
    const target = new URL(url, base);
    const apiPath = api.pathname.replace(/\/+$/, "");
    return (
      target.origin === api.origin &&
      (target.pathname === apiPath || target.pathname.startsWith(`${apiPath}/`))
    );
  } catch {
    return false;
  }
}
