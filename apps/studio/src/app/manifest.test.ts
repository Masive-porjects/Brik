/**
 * Mobile shell S7 ("PWA instalable"): the studio installs from the phone's
 * browser as a standalone app, with the brand's dark tokens and the existing
 * icons. No service worker: API, audio and auth are never cached.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import manifest from "./manifest";

const css = readFileSync(join(__dirname, "globals.css"), "utf8");
/** Value of a token in the default (dark) :root block. */
const darkToken = (name: string) => css.match(new RegExp(`${name}:\\s*(#[0-9a-fA-F]{3,8})`))?.[1];

describe("web app manifest", () => {
  const m = manifest();

  it("installs as a standalone app that opens the studio", () => {
    expect(m.name).toBe("BrikMaster Studio");
    expect(m.short_name).toBe("BrikMaster");
    expect(m.display).toBe("standalone");
    expect(m.start_url).toBe("/");
    expect(m.scope).toBe("/");
  });

  it("uses the dark design tokens for its colors", () => {
    expect(m.background_color).toBe(darkToken("--bg-base"));
    expect(m.theme_color).toBe(darkToken("--bg-base"));
  });

  it("points at the existing app icons", () => {
    expect(m.icons).toEqual([
      { src: "/icon.png", sizes: "1024x1024", type: "image/png", purpose: "any" },
      { src: "/apple-icon.png", sizes: "1024x1024", type: "image/png", purpose: "any" },
    ]);
  });

  it("ships no service worker", () => {
    expect(JSON.stringify(m)).not.toMatch(/service_?worker|serviceworker/i);
  });
});
