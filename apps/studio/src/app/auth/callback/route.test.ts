// @vitest-environment node
/**
 * The OAuth / PKCE callback must never put Supabase's technical error text on
 * screen: a link that expired or was opened in another browser becomes the
 * friendly `link_invalid` code.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

const exchangeCodeForSession = vi.fn();
const provisionProfile = vi.fn();

vi.mock("@/lib/supabase/server", () => ({
  createClient: async () => ({ auth: { exchangeCodeForSession } }),
}));
vi.mock("@/features/auth/services/provisionProfile", () => ({
  provisionProfile: (...args: unknown[]) => provisionProfile(...args),
}));

import { GET } from "./route";

const ORIGIN = "https://preview-waveiamusic-3974.vercel.app";

function callback(query: string): Promise<Response> {
  return GET(new Request(`${ORIGIN}/auth/callback?${query}`));
}

beforeEach(() => {
  exchangeCodeForSession.mockReset();
  provisionProfile.mockReset();
  provisionProfile.mockResolvedValue(null);
});

describe("GET /auth/callback", () => {
  it("turns a missing PKCE verifier into link_invalid", async () => {
    exchangeCodeForSession.mockResolvedValue({
      data: {},
      error: { message: "PKCE code verifier not found in storage. This can happen if ..." },
    });

    const res = await callback("code=abc");

    expect(res.headers.get("location")).toBe(`${ORIGIN}/login?error=link_invalid`);
  });

  it("turns an expired email link reported by Supabase into link_invalid", async () => {
    const res = await callback(
      "error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid+or+has+expired",
    );

    expect(res.headers.get("location")).toBe(`${ORIGIN}/login?error=link_invalid`);
    expect(exchangeCodeForSession).not.toHaveBeenCalled();
  });

  it("keeps the provider verification error for OAuth (previous behavior)", async () => {
    const res = await callback("error=server_error&error_description=provider_email_needs_verification");

    expect(res.headers.get("location")).toBe(
      `${ORIGIN}/login?error=provider_email_needs_verification`,
    );
  });

  it("signs in, provisions the profile and goes to next (previous behavior)", async () => {
    const user = { id: "u-1", email: "a@waveia.test", user_metadata: {}, app_metadata: {} };
    exchangeCodeForSession.mockResolvedValue({ data: { user }, error: null });

    const res = await callback("code=abc&next=%2Fprojects");

    expect(provisionProfile).toHaveBeenCalledWith(expect.anything(), user);
    expect(res.headers.get("location")).toBe(`${ORIGIN}/projects`);
  });

  it("rejects an email already taken by another provider (previous behavior)", async () => {
    exchangeCodeForSession.mockResolvedValue({ data: { user: { id: "u-1" } }, error: null });
    provisionProfile.mockResolvedValue({ collisionProvider: "spotify" });

    const res = await callback("code=abc");

    expect(res.headers.get("location")).toBe(
      `${ORIGIN}/login?error=account_exists_with_different_provider&provider=spotify`,
    );
  });
});
