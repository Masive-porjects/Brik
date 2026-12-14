/**
 * Bloque 5B (Lighthouse SEO): robots.txt and sitemap.xml were sent to /login
 * by the auth middleware, so crawlers could read neither.
 */
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/supabase/middleware", () => ({ updateSession: vi.fn() }));

import { config } from "./middleware";

const runsOn = (path: string) => config.matcher.some((m) => new RegExp(`^${m}$`).test(path));

describe("auth middleware matcher", () => {
  it("leaves robots.txt and sitemap.xml to crawlers", () => {
    expect(runsOn("/robots.txt")).toBe(false);
    expect(runsOn("/sitemap.xml")).toBe(false);
  });

  it("leaves the PWA manifest to a signed-out phone (mobile shell S7)", () => {
    expect(runsOn("/manifest.webmanifest")).toBe(false);
    // Only that exact file: a lookalike page is still guarded.
    expect(runsOn("/manifest.webmanifest/x")).toBe(true);
  });

  it("still guards the studio pages", () => {
    expect(runsOn("/mezclas")).toBe(true);
    expect(runsOn("/upload")).toBe(true);
    expect(runsOn("/")).toBe(true);
  });
});
