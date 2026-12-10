/**
 * Profile access without reading other users' profiles (Bloque 3B S3).
 *
 * The SELECT policy on `public.profiles` is going to be restricted to the
 * caller's own row (plus admins). Everything here therefore asks the database
 * through SECURITY DEFINER functions that return a boolean, and never derives
 * a role from `user_metadata`, which the user can edit.
 */

/** The slice of a Supabase client these helpers need. */
export interface RpcClient {
  rpc: (
    fn: string,
    args?: Record<string, unknown>
  ) => PromiseLike<{ data: unknown; error: { message: string } | null }>;
}

export type ProfileRole = "user" | "admin";

/** Role written by a client-side profile auto-provision: never more than a user. */
export const PROVISIONED_ROLE: ProfileRole = "user";

/**
 * The role the UI shows. The profile row is the source of truth; when it is
 * missing, `app_metadata.role` (writable only with the service role) is the
 * fallback. `user_metadata` is never consulted: any user can set it.
 */
export function deriveRole(profileRole: unknown, appMetadataRole: unknown): ProfileRole {
  const raw = (typeof profileRole === "string" && profileRole) || appMetadataRole;
  const normalized = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  if (normalized === "admin") return "admin";
  return "user";
}

export interface RoleAccess {
  /** Full access to the app: AI features and audio downloads. */
  isAdmin: boolean;
}

/** What a role unlocks in the UI. */
export function roleAccess(role: ProfileRole): RoleAccess {
  return {
    isAdmin: role === "admin",
  };
}

/**
 * Whether a profile other than the caller's already has `email`
 * (`public.email_taken_by_other_user`). An error is logged and reported as "no
 * collision", the same outcome the previous direct query had on failure.
 */
export async function isEmailTakenByOtherUser(
  client: RpcClient,
  email: string
): Promise<boolean> {
  const { data, error } = await client.rpc("email_taken_by_other_user", { p_email: email });
  if (error) {
    console.warn("[AUTH] Email collision check failed:", error.message);
    return false;
  }
  return data === true;
}

/** Server verdict of `public.is_admin()` for the caller; false on any error. */
export async function isAdminOnServer(client: RpcClient): Promise<boolean> {
  const { data, error } = await client.rpc("is_admin");
  return !error && data === true;
}
