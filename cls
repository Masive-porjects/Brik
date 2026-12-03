"use client";

import { useEffect, useState } from "react";
import { fetchAuthorizedObjectUrl, revokeObjectUrl } from "./authMedia";
import { API_BASE } from "./config";

export interface AuthorizedMediaUrl {
  src: string | null;
  loading: boolean;
  error: Error | null;
}

/**
 * True when the URL points at the backend API and therefore needs the bearer
 * header. Local `blob:`/`data:` URLs and third-party URLs (e.g. presigned
 * storage links) are passed through untouched.
 */
export function needsAuthorizedFetch(url: string): boolean {
  // Compare parsed origin + path segment, never a raw string prefix: a
  // prefix check would also match a hostile "https://api.example.com.evil".
  const base = typeof window !== "undefined" ? window.location.href : "http://localhost/";
  try {
    const api = new URL(API_BASE, base);
    const target = new URL(url, base);
    const apiPath = api.pathname.replace(/\/+$/, "");
    return (
      target.origin === api.origin &&
      (target.pathname === apiPath || target.pathname.startsWith(`${apiPath}/`))
    );
  } catch {
    return false;
  }
}

/**
 * Resolves a backend media URL into a local `blob:` object URL fetched with
 * the shared bearer headers, so `<audio>`/players never receive the bare
 * backend URL. Revokes the previous object URL on change/unmount and ignores
 * stale responses.
 */
export function useAuthorizedMediaUrl(url: string | null): AuthorizedMediaUrl {
  const passThrough = url !== null && !needsAuthorizedFetch(url);
  const [state, setState] = useState<AuthorizedMediaUrl>({
    src: null,
    loading: false,
    error: null,
  });

  useEffect(() => {
    if (url === null || passThrough) {
      setState({ src: null, loading: false, error: null });
      return;
    }
    let cancelled = false;
    let objectUrl: string | null = null;
    const controller = new AbortController();
    setState({ src: null, loading: true, error: null });
    fetchAuthorizedObjectUrl(url, { signal: controller.signal })
      .then((created) => {
        if (cancelled) {
          revokeObjectUrl(created);
          return;
        }
        objectUrl = created;
        setState({ src: created, loading: false, error: null });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setState({
          src: null,
          loading: false,
          error: err instanceof Error ? err : new Error(String(err)),
        });
      });
    return () => {
      cancelled = true;
      controller.abort();
      revokeObjectUrl(objectUrl);
    };
  }, [url, passThrough]);

  if (passThrough) return { src: url, loading: false, error: null };
  return state;
}
