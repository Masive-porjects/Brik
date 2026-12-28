import path from "node:path";
import type { NextConfig } from "next";

// The demo architecture (docs/archive/railway/DEMO_DEPLOYMENT_PLAN.md) FORBIDS proxying
// the mastering backend through Next.js: the browser talks to the FastAPI backend
// directly via the absolute NEXT_PUBLIC_API_URL read in
// src/adapters/api/config.ts. There are deliberately NO rewrites here.
/**
 * Headers for every page. The CSP covers framing, plugins and <base> only:
 * Next.js and the layout emit inline scripts, so a useful script-src needs a
 * nonce per request, set in the middleware. That is not wired yet.
 * The microphone stays available to the site itself for voice dictation.
 */
const securityHeaders = [
  {
    key: "Content-Security-Policy",
    value: "frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
  },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  {
    key: "Permissions-Policy",
    value: "camera=(), geolocation=(), microphone=(self)",
  },
];

const nextConfig: NextConfig = {
  poweredByHeader: false,
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
  // Deploy under a subpath (NEXT_PUBLIC_BASE_PATH=/waveai) or at root ("").
  basePath: process.env.NEXT_PUBLIC_BASE_PATH ?? "",
  // Imagen Docker (apps/studio/Dockerfile): standalone recorta el runtime a lo
  // que el tracing detecta. En monorepo el tracing debe partir de la raíz o
  // pierde los node_modules del workspace. `next start` sigue funcionando.
  output: "standalone",
  outputFileTracingRoot: path.resolve(__dirname, "../.."),
};

export default nextConfig;
