"use client";

import { useEffect, useState } from "react";
import { resolveMediaUrl, revokeObjectUrl } from "./authMedia";
import {
  currentMediaIdentityEpoch,
  subscribeMediaIdentityEpoch,
} from "./mediaSession";
import { needsAuthorizedFetch } from "./mediaUrl";

export { needsAuthorizedFetch };

export interface AuthorizedMediaUrl {
  src: string | null;
  loading: boolean;
  error: Error | null;
}

/**
 * Resolves a backend media URL for `<audio>`/players. Signed in: a local
 * `blob:` object URL fetched with the bearer header, revoked on change and
 * unmount. Anonymous: the bare URL (see {@link resolveMediaUrl}). Stale
 * responses are ignored (and revoked).
 *
 * An identity switch invalidates a blob that was already published: the bytes
 * belong to the previous user. The hook subscribes to {@link
 * subscribeMediaIdentityEpoch} and resolves again instead of handing the stale
 * object URL to the DOM.
 *
 * BLOB OWNERSHIP: whoever creates an object URL is the only one that revokes
 * it. The `src` this hook returns belongs to the hook; it is revoked here when
 * the URL or the identity changes and on unmount. Consumers (players, the
 * global audio store) must NEVER revoke it, and the hook never revokes an
 * object URL it did not create (a `blob:` passed in is returned untouched).
 * While `src` is `null` (resolving), consumers must not build a player from it.
 */
export function useAuthorizedMediaUrl(url: string | null): AuthorizedMediaUrl {
  const passThrough = url !== null && !needsAuthorizedFetch(url);
  const [epoch, setEpoch] = useState(() => currentMediaIdentityEpoch());
  // Result of the last resolution, tagged with the URL and the identity epoch
  // it belongs to; anything else is still loading.
  const [resolved, setResolved] = useState<{
    forUrl: string;
    forEpoch: number;
    src: string | null;
    error: Error | null;
  } | null>(null);

  useEffect(() => {
    const sync = () => setEpoch(currentMediaIdentityEpoch());
    sync();
    return subscribeMediaIdentityEpoch(sync);
  }, []);

  useEffect(() => {
    if (url === null || passThrough) return;
    let cancelled = false;
    let objectUrl: string | null = null;
    const controller = new AbortController();
    resolveMediaUrl(url, { signal: controller.signal })
      .then((src) => {
        if (cancelled) {
          revokeObjectUrl(src);
          return;
        }
        objectUrl = src;
        setResolved({ forUrl: url, forEpoch: epoch, src, error: null });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setResolved({
          forUrl: url,
          forEpoch: epoch,
          src: null,
          error: err instanceof Error ? err : new Error(String(err)),
        });
      });
    return () => {
      cancelled = true;
      controller.abort();
      revokeObjectUrl(objectUrl);
      // Never expose an object URL that was just revoked (A -> B -> A).
      if (objectUrl) setResolved(null);
    };
  }, [url, passThrough, epoch]);

  if (url === null) return { src: null, loading: false, error: null };
  if (passThrough) return { src: url, loading: false, error: null };
  if (resolved?.forUrl !== url || resolved.forEpoch !== epoch) {
    return { src: null, loading: true, error: null };
  }
  return { src: resolved.src, loading: false, error: resolved.error };
}
