"use client";

import { useAuthorizedMediaUrl } from "./useAuthorizedMediaUrl";
import { useSignedMediaUrl, type SignedMediaRequest } from "./useSignedMediaUrl";

/**
 * Where a player reads its audio: a backend media URL (guest demo session,
 * resolved to a `blob:` with the bearer) or a project media request (signed
 * storage URL that re-signs itself, Bloque 3B S2).
 */
export type MediaLocator = string | SignedMediaRequest;

export interface MediaSrc {
  src: string | null;
  loading: boolean;
  error: Error | null;
  /** Wire to the element's `onError` (re-signs a project URL; no-op for a blob). */
  onError: () => void;
  /** Wire to the element's `ref` (keeps the position across re-signs). */
  audioRef: (el: HTMLMediaElement | null) => void;
}

const noop = () => undefined;

export function useMediaSrc(locator: MediaLocator | null | undefined): MediaSrc {
  const url = typeof locator === "string" ? locator : null;
  const request = locator && typeof locator !== "string" ? locator : null;
  const authorized = useAuthorizedMediaUrl(url);
  const signed = useSignedMediaUrl(request);
  if (request) return signed;
  return { ...authorized, onError: noop, audioRef: noop };
}
