// @vitest-environment node
/**
 * Auth redirects must come back to the origin the user is on. A Vercel
 * deployment host (NEXT_PUBLIC_VERCEL_URL) differs from the branch alias the
 * user opened, so using it in the browser sent the confirmation link to
 * another origin and the PKCE exchange failed there.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { getURL } from "./getURL";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("getURL in the browser", () => {
  it("uses the current origin even when the Vercel and site URLs are set", () => {
    vi.stubEnv("NEXT_PUBLIC_SITE_URL", "https://www.brikmusic.online");
    vi.stubEnv("NEXT_PUBLIC_VERCEL_URL", "wave-ia-studio-ebprtdp0j-waveiamusic-3974.vercel.app");
    vi.stubGlobal("window", {
      location: { origin: "https://wave-ia-studio-git-integration-r1-22-waveiamusic-3974.vercel.app" },
    });

    expect(getURL()).toBe(
      "https://wave-ia-studio-git-integration-r1-22-waveiamusic-3974.vercel.app/",
    );
  });
});

describe("getURL on the server", () => {
  it("uses NEXT_PUBLIC_SITE_URL first", () => {
    vi.stubEnv("NEXT_PUBLIC_SITE_URL", "https://www.brikmusic.online");
    vi.stubEnv("NEXT_PUBLIC_VERCEL_URL", "deploy-abc.vercel.app");

    expect(getURL()).toBe("https://www.brikmusic.online/");
  });

  it("falls back to the Vercel host with https when no site URL is set", () => {
    vi.stubEnv("NEXT_PUBLIC_SITE_URL", "");
    vi.stubEnv("NEXT_PUBLIC_VERCEL_URL", "deploy-abc.vercel.app");

    expect(getURL()).toBe("https://deploy-abc.vercel.app/");
  });

  it("falls back to localhost when nothing is set", () => {
    vi.stubEnv("NEXT_PUBLIC_SITE_URL", "");
    vi.stubEnv("NEXT_PUBLIC_VERCEL_URL", "");

    expect(getURL()).toBe("http://localhost:3000/");
  });
});
