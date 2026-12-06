import type { SupabaseClient, User } from "@supabase/supabase-js";

import { isEmailTakenByOtherUser } from "./profileAccess";

export interface ProfileCollision {
  /** Provider the rejected sign-in came through (e.g. "spotify", "email"). */
  collisionProvider: string;
}

/**
 * Creates or refreshes the user's row in public.profiles after a successful
 * sign-in (OAuth callback or email link). Shared by /auth/callback and
 * /auth/confirm so both keep the same rules.
 *
 * Returns a collision when the email already belongs to another user: the
 * orphan profile row is removed and the session is closed, and the caller
 * must send the user back to /login. Returns null otherwise.
 */
export async function provisionProfile(
  supabase: SupabaseClient,
  user: User,
): Promise<ProfileCollision | null> {
  const displayName =
    user.user_metadata?.full_name ||
    user.user_metadata?.name ||
    user.email?.split("@")[0] ||
    "Producer";
  const avatarUrl = user.user_metadata?.avatar_url || user.user_metadata?.picture || null;

  const resolvedEmail =
    user.email ||
    (user.user_metadata?.email as string | undefined) ||
    (user.identities?.find((id) => id.identity_data?.email)?.identity_data?.email as
      | string
      | undefined) ||
    null;

  const provider =
    (user.app_metadata?.provider as string | undefined) ||
    user.identities?.[0]?.provider ||
    "spotify";

  // Validate account duplication: if the email is already assigned to a
  // different user, reject the login immediately. Asked through a SECURITY
  // DEFINER boolean (Bloque 3B S3): the login never reads other profiles.
  if (resolvedEmail) {
    const hasCollision = await isEmailTakenByOtherUser(supabase, resolvedEmail);

    if (hasCollision) {
      console.warn(
        `[AUTH] Account collision detected for ${resolvedEmail} via ${provider}. Rejecting.`,
      );

      // Clean up orphan profile row if any exists
      try {
        await supabase.from("profiles").delete().eq("id", user.id);
      } catch {
        // Ignore delete error
      }

      // Invalidate the session
      await supabase.auth.signOut();

      return { collisionProvider: provider };
    }
  }

  try {
    // Check if profile already exists to preserve existing role (e.g. admin)
    const { data: existingProfile } = await supabase
      .from("profiles")
      .select("id, role")
      .eq("id", user.id)
      .single();

    if (existingProfile) {
      await supabase
        .from("profiles")
        .update({
          email: resolvedEmail,
          display_name: displayName,
          avatar_url: avatarUrl,
        })
        .eq("id", user.id);
    } else {
      await supabase.from("profiles").insert({
        id: user.id,
        email: resolvedEmail,
        display_name: displayName,
        avatar_url: avatarUrl,
        role: "user",
      });
    }
  } catch {
    // Non-blocking if table is being created
  }

  return null;
}
