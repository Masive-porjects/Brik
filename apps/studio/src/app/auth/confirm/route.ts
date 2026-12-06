import type { EmailOtpType } from "@supabase/supabase-js";
import { NextResponse } from "next/server";
import { createClient } from "@/lib/supabase/server";
import { provisionProfile } from "@/features/auth/services/provisionProfile";
import {
  LINK_INVALID_ERROR,
  PASSWORD_RESET_PATH,
  safeNextPath,
  signedInRedirectBase,
} from "@/lib/auth/authRedirects";

/** Email link types this route accepts (Supabase email templates). */
const EMAIL_LINK_TYPES: ReadonlySet<string> = new Set<EmailOtpType>([
  "email",
  "signup",
  "recovery",
  "invite",
  "magiclink",
  "email_change",
]);

/**
 * Verifies an email link (signup confirmation, password recovery, ...) with
 * `token_hash` + `verifyOtp`. Unlike the PKCE code exchange it needs nothing
 * stored by the browser that started the flow, so the link works when it is
 * opened in another browser or device. The session cookie is set on success.
 *
 * Link shape (templates: docs/runbooks/AUTH_EMAIL_TEMPLATES.md):
 *   {{ .RedirectTo }}&token_hash={{ .TokenHash }}&type=email|recovery
 * where RedirectTo is `<origin>/auth/confirm?next=<path>`.
 */
export async function GET(request: Request) {
  const { searchParams, origin } = new URL(request.url);
  const tokenHash = searchParams.get("token_hash");
  const type = searchParams.get("type");
  const linkInvalid = () => NextResponse.redirect(`${origin}/login?error=${LINK_INVALID_ERROR}`);

  if (!tokenHash || !type || !EMAIL_LINK_TYPES.has(type)) {
    return linkInvalid();
  }

  const supabase = await createClient();
  const { data, error } = await supabase.auth.verifyOtp({
    token_hash: tokenHash,
    type: type as EmailOtpType,
  });
  if (error) {
    return linkInvalid();
  }

  const user = data?.user;
  if (user) {
    const collision = await provisionProfile(supabase, user);
    if (collision) {
      return NextResponse.redirect(
        `${origin}/login?error=account_exists_with_different_provider&provider=${encodeURIComponent(
          collision.collisionProvider,
        )}`,
      );
    }
  }

  const next = type === "recovery" ? PASSWORD_RESET_PATH : safeNextPath(searchParams.get("next"));
  return NextResponse.redirect(`${signedInRedirectBase(request, origin)}${next}`);
}
