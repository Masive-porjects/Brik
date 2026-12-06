// @vitest-environment node
/**
 * /auth/confirm verifies an email link with token_hash + verifyOtp. Unlike
 * the PKCE code exchange it needs nothing stored in the browser that started
 * the flow, so the link works from another browser or device.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

const verifyOtp = vi.fn();
const provisionProfile = vi.fn();

vi.mock("@/lib/supabase/server", () => ({
  createClient: async () => ({ auth: { verifyOtp } }),
}));
vi.mock("@/features/auth/services/provisionProfile", () => ({
  provisionProfile: (...args: unknown[]) => provisionProfile(...args),
}));

import { GET } from "./route";

const ORIGIN = "https://preview-waveiamusic-3974.vercel.app";
const USER = { id: "u-1", email: "new@waveia.test" };

function confirm(query: string): Promise<Response> {
  return GET(new Request(`${ORIGIN}/auth/confirm?${query}`));
}

beforeEach(() => {
  verifyOtp.mockReset();
  provisionProfile.mockReset();
  provisionProfile.mockResolvedValue(null);
});

describe("GET /auth/confirm", () => {
  it("verifies a signup link, provisions the profile and goes to next", async () => {
    verifyOtp.mockResolvedValue({ data: { user: USER }, error: null });

    const res = await confirm("token_hash=pkce_abc&type=email&next=%2Fprojects");

    expect(verifyOtp).toHaveBeenCalledWith({ token_hash: "pkce_abc", type: "email" });
    expect(provisionProfile).toHaveBeenCalledWith(expect.anything(), USER);
    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toBe(`${ORIGIN}/projects`);
  });

  it("sends a recovery link to /reset-password whatever next says", async () => {
    verifyOtp.mockResolvedValue({ data: { user: USER }, error: null });

    const res = await confirm("token_hash=h&type=recovery&next=%2Fprojects");

    expect(verifyOtp).toHaveBeenCalledWith({ token_hash: "h", type: "recovery" });
    expect(res.headers.get("location")).toBe(`${ORIGIN}/reset-password`);
  });

  it("never redirects off the site through next", async () => {
    verifyOtp.mockResolvedValue({ data: { user: USER }, error: null });

    const res = await confirm("token_hash=h&type=email&next=%2F%2Fevil.example.com");

    expect(res.headers.get("location")).toBe(`${ORIGIN}/`);
  });

  it("shows the friendly link error when the token is expired or used", async () => {
    verifyOtp.mockResolvedValue({
      data: { user: null },
      error: { message: "Email link is invalid or has expired", code: "otp_expired" },
    });

    const res = await confirm("token_hash=old&type=email");

    expect(res.headers.get("location")).toBe(`${ORIGIN}/login?error=link_invalid`);
    expect(provisionProfile).not.toHaveBeenCalled();
  });

  it.each(["type=email", "token_hash=h", "token_hash=h&type=sms"])(
    "rejects an incomplete or foreign link (%s) without calling Supabase",
    async (query) => {
      const res = await confirm(query);

      expect(verifyOtp).not.toHaveBeenCalled();
      expect(res.headers.get("location")).toBe(`${ORIGIN}/login?error=link_invalid`);
    },
  );

  it("rejects the login when the email already belongs to another account", async () => {
    verifyOtp.mockResolvedValue({ data: { user: USER }, error: null });
    provisionProfile.mockResolvedValue({ collisionProvider: "email" });

    const res = await confirm("token_hash=h&type=email");

    expect(res.headers.get("location")).toBe(
      `${ORIGIN}/login?error=account_exists_with_different_provider&provider=email`,
    );
  });
});
