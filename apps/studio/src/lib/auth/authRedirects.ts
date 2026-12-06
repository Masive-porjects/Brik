import { getURL } from "./getURL";

/**
 * Error code the auth routes put in `/login?error=` when an email or OAuth
 * link can no longer be used (expired, already used, or a PKCE link opened in
 * another browser). The login screen shows a friendly message for it instead
 * of Supabase's technical text.
 */
export const LINK_INVALID_ERROR = "link_invalid";

export const PASSWORD_RESET_PATH = "/reset-password";

/**
 * Only same-site relative paths: never protocol-relative or absolute URLs,
 * and no backslash (browsers read `/\host` as `//host`).
 */
export function safeNextPath(raw: string | null | undefined): string {
  return raw && raw.startsWith("/") && !raw.startsWith("//") && !raw.includes("\\") ? raw : "/";
}

/**
 * Where a signup confirmation email sends the user. The email template
 * appends `&token_hash=...&type=email` to it (docs/runbooks/AUTH_EMAIL_TEMPLATES.md), so the URL
 * must already carry a query string.
 */
export function emailConfirmRedirect(next: string): string {
  return `${getURL()}auth/confirm?next=${encodeURIComponent(safeNextPath(next))}`;
}

/** Where a password-reset email sends the user (template appends `&token_hash=...&type=recovery`). */
export function passwordResetRedirect(): string {
  return `${getURL()}auth/confirm?next=${encodeURIComponent(PASSWORD_RESET_PATH)}`;
}

/**
 * Base URL for the redirect that follows a successful sign-in on the server.
 * Behind Vercel the public host arrives in x-forwarded-host.
 */
export function signedInRedirectBase(request: Request, origin: string): string {
  const forwardedHost = request.headers.get("x-forwarded-host");
  if (process.env.NODE_ENV === "development" || !forwardedHost) return origin;
  return `https://${forwardedHost}`;
}

const STALE_LINK_MARKERS = [
  LINK_INVALID_ERROR,
  "otp_expired",
  "flow_state_not_found",
  "flow_state_expired",
  "bad_code_verifier",
  "code verifier",
  "invalid or has expired",
];

/** True when an auth error means "this link is no longer usable here". */
export function isStaleLinkError(value: string | null | undefined): boolean {
  if (!value) return false;
  const lower = value.toLowerCase();
  return STALE_LINK_MARKERS.some((marker) => lower.includes(marker));
}
