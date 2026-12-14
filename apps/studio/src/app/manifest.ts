import type { MetadataRoute } from "next";

/**
 * Dark `--bg-base` token (globals.css). A manifest cannot read CSS variables;
 * manifest.test.ts keeps this value in step with the token.
 */
const BG_BASE = "#0b0b0c";

/**
 * Installable PWA (mobile shell S7). Deliberately no service worker: API,
 * audio and auth responses are never cached.
 */
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "BrikMaster Studio",
    short_name: "BrikMaster",
    description: "Masteriza y mezcla tu música con IA.",
    start_url: "/",
    scope: "/",
    display: "standalone",
    background_color: BG_BASE,
    theme_color: BG_BASE,
    icons: [
      { src: "/icon.png", sizes: "1024x1024", type: "image/png", purpose: "any" },
      { src: "/apple-icon.png", sizes: "1024x1024", type: "image/png", purpose: "any" },
    ],
  };
}
