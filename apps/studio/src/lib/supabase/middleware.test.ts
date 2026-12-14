// @vitest-environment node
/**
 * S8 (mobile shell): the install page is opened from a QR on a phone that is
 * usually signed out, so /instalar must not bounce to /login. The studio pages
 * stay guarded.
 */
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@supabase/ssr", () => ({
  createServerClient: () => ({
    auth: { getUser: async () => ({ data: { user: null } }) },
  }),
}));

import { updateSession } from "./middleware";

const signedOut = (path: string) => updateSession(new NextRequest(`http://localhost:3000${path}`));

describe("updateSession (signed out)", () => {
  beforeEach(() => {
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_URL", "http://supabase.test");
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_ANON_KEY", "anon");
  });
  afterEach(() => vi.unstubAllEnvs());

  it("lets a signed-out phone open the install page", async () => {
    const res = await signedOut("/instalar");
    expect(res.headers.get("location")).toBeNull();
  });

  it("keeps the landing public", async () => {
    const res = await signedOut("/");
    expect(res.headers.get("location")).toBeNull();
  });

  it("still sends a signed-out visitor of the studio to /login", async () => {
    const res = await signedOut("/upload");
    expect(new URL(res.headers.get("location") ?? "").pathname).toBe("/login");
  });

  it("does not open lookalike paths", async () => {
    const res = await signedOut("/instalar-x");
    expect(new URL(res.headers.get("location") ?? "").pathname).toBe("/login");
  });
});
