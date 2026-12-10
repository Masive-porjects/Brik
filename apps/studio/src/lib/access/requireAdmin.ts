import { isAdminOnServer } from "@/features/auth/services/profileAccess";
import { createClient } from "@/lib/supabase/server";

/** The body the backend answers to a non-admin, so clients read one shape. */
const ADMIN_REQUIRED = { detail: { code: "admin_required" } } as const;

function adminRequired(): Response {
  return Response.json(ADMIN_REQUIRED, { status: 403 });
}

/**
 * Server-side admin gate for Next.js route handlers (role gating S2).
 *
 * Reads the Supabase session from the request cookies and asks the database
 * (`public.is_admin()`, true for admin). Nothing the client
 * sends is trusted. Returns `null` when the caller is an authenticated admin;
 * otherwise the 403 `admin_required` response to return as is. Any failure
 * (no Supabase config, unreadable session, RPC error) also closes the route.
 */
export async function requireAdmin(): Promise<Response | null> {
  try {
    const supabase = await createClient();
    const {
      data: { user },
    } = await supabase.auth.getUser();
    if (!user) return adminRequired();
    return (await isAdminOnServer(supabase)) ? null : adminRequired();
  } catch {
    return adminRequired();
  }
}
