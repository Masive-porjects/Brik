"use client";

import { useEffect, useState } from "react";

/**
 * Which OAuth providers the Supabase project has turned on, read from its
 * public Auth settings (`GET /auth/v1/settings`, the anon key the browser
 * already holds). Beta feedback 2026-12-08: develop had Google off and the
 * button still showed, then failed.
 *
 * `isOffered(provider)` is false only when Supabase reports the provider as
 * disabled. While loading, or if the settings cannot be read, every provider
 * stays offered: a failed lookup must not hide a working sign-in.
 */
export function useEnabledOAuthProviders(): (provider: string) => boolean {
  const [external, setExternal] = useState<Record<string, boolean> | null>(null);

  useEffect(() => {
    const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
    const key = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
    if (!url || !key) return;
    let cancelled = false;
    fetch(`${url.replace(/\/$/, "")}/auth/v1/settings`, { headers: { apikey: key } })
      .then((res) => (res.ok ? res.json() : null))
      .then((body: { external?: Record<string, boolean> } | null) => {
        if (!cancelled && body?.external && typeof body.external === "object") {
          setExternal(body.external);
        }
      })
      .catch(() => {
        // Unknown stays "offered".
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (provider: string) => external?.[provider] !== false;
}
