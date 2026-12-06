import { NextResponse } from "next/server";
import { createClient } from "@/lib/supabase/server";
import { provisionProfile } from "@/features/auth/services/provisionProfile";
import {
  LINK_INVALID_ERROR,
  isStaleLinkError,
  safeNextPath,
  signedInRedirectBase,
} from "@/lib/auth/authRedirects";

/**
 * OAuth (and legacy PKCE email link) callback: exchanges `code` for a session.
 * The exchange needs the PKCE verifier stored by the browser that started the
 * flow, so a link opened elsewhere fails; that failure is shown as the
 * friendly `link_invalid` message. Email links use /auth/confirm instead.
 */
export async function GET(request: Request) {
  const { searchParams, origin } = new URL(request.url);
  const code = searchParams.get("code");
  const next = safeNextPath(searchParams.get("next"));
  const oauthError = searchParams.get("error");
  const errorDescription = searchParams.get("error_description");
  const errorCode = searchParams.get("error_code");

  // If OAuth provider returned an explicit error (e.g. unverified email, access denied)
  if (oauthError || errorCode) {
    if (isStaleLinkError(errorCode) || isStaleLinkError(errorDescription)) {
      return NextResponse.redirect(`${origin}/login?error=${LINK_INVALID_ERROR}`);
    }
    const msg = errorDescription || errorCode || oauthError || "auth_callback_failed";
    return NextResponse.redirect(`${origin}/login?error=${encodeURIComponent(msg)}`);
  }

  if (code) {
    const supabase = await createClient();
    const { data: sessionData, error } = await supabase.auth.exchangeCodeForSession(code);
    if (error) {
      const reason = isStaleLinkError(error.message) || isStaleLinkError(error.code)
        ? LINK_INVALID_ERROR
        : "auth_callback_failed";
      return NextResponse.redirect(`${origin}/login?error=${reason}`);
    }

    const user = sessionData?.user;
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

    return NextResponse.redirect(`${signedInRedirectBase(request, origin)}${next}`);
  }

  // Fallback if no code and no specific error
  return NextResponse.redirect(`${origin}/login?error=auth_callback_failed`);
}
