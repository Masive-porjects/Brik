"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getMediaUrl, type MasterSource, type MediaKind } from "./projects";

/** Which media of a project to play (an asset, or the open session's render). */
export interface SignedMediaRequest {
  projectId: string;
  kind?: MediaKind;
  presetId?: string;
  source?: MasterSource;
  assetId?: string;
  stem?: string;
}

export interface SignedMediaUrl {
  /** The signed storage URL to hand to the element as is, or null. */
  src: string | null;
  loading: boolean;
  error: Error | null;
  /** Wire to the element's `onError`: an expired URL fails there (403). */
  onError: () => void;
  /** Wire to the element's `ref`, so a new signature keeps the position. */
  audioRef: (el: HTMLMediaElement | null) => void;
}

/** Seconds before expiry at which the URL is signed again. */
export const RESIGN_MARGIN_SECONDS = 60;
/** Re-signs in a row after element errors before giving up. */
export const MAX_RESIGNS = 2;
/** Wait before a re-sign after an element error, so a failing URL never hammers the API. */
export const RESIGN_BACKOFF_MS = 500;
/** Floor for the proactive re-sign, so a short TTL never loops. */
const MIN_REFRESH_SECONDS = 10;

type Resolved = { forKey: string; src: string | null; loading: boolean; error: Error | null };
type Fields = [string, string, string, string, string, string];

/**
 * A project's media as a short-lived signed URL (Bloque 3B S2), signed again
 * on its own: {@link RESIGN_MARGIN_SECONDS} before it expires, and when the
 * element fails (an expired URL answers 403), at most {@link MAX_RESIGNS}
 * times in a row and {@link RESIGN_BACKOFF_MS} apart. When the API refuses the
 * media (404/409: e.g. stems not separated yet) that is final: no retry. Each new
 * signature resumes at the position the element had, playing if it was.
 *
 * The URL is played directly: the browser fetches it from storage with no
 * bearer, and no `blob:` copy is made. Guests keep the blob players.
 */
export function useSignedMediaUrl(req: SignedMediaRequest | null): SignedMediaUrl {
  const key = req
    ? JSON.stringify([
        req.projectId,
        req.kind ?? "",
        req.presetId ?? "",
        req.source ?? "",
        req.assetId ?? "",
        req.stem ?? "",
      ])
    : null;
  const [resolved, setResolved] = useState<Resolved | null>(null);
  const elementRef = useRef<HTMLMediaElement | null>(null);
  const failuresRef = useRef(0);
  const resignRef = useRef<(() => void) | null>(null);
  const giveUpRef = useRef<(() => void) | null>(null);
  // Set once the media is known not to exist (404/409) or the re-signs ran
  // out: a final state that no element error may reopen.
  const finalRef = useRef(false);

  useEffect(() => {
    if (key === null) return;
    const [projectId, kind, presetId, source, assetId, stem] = JSON.parse(key) as Fields;
    let active = true;
    let generation = 0;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const clearTimer = () => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
    };

    const sign = (keepPosition: boolean) => {
      const mine = ++generation;
      clearTimer();
      const el = elementRef.current;
      const resume = keepPosition && el ? { time: el.currentTime, playing: !el.paused } : null;
      getMediaUrl(projectId, {
        kind: (kind || undefined) as MediaKind | undefined,
        presetId: presetId || undefined,
        source: (source || undefined) as MasterSource | undefined,
        assetId: assetId || undefined,
        stem: stem || undefined,
      })
        .then(({ url, expires_in }) => {
          if (!active || mine !== generation) return;
          if (resume && el) {
            el.addEventListener(
              "loadedmetadata",
              () => {
                el.currentTime = resume.time;
                if (resume.playing) void el.play().catch(() => undefined);
              },
              { once: true },
            );
          }
          setResolved({ forKey: key, src: url, loading: false, error: null });
          const refreshIn = Math.max(expires_in - RESIGN_MARGIN_SECONDS, MIN_REFRESH_SECONDS);
          timer = setTimeout(() => sign(true), refreshIn * 1000);
        })
        .catch((err: unknown) => {
          if (!active || mine !== generation) return;
          const error = err instanceof Error ? err : new Error(String(err));
          // The API answers for the media itself: 404/409 (not there yet) and
          // any other refusal are final. Only an element error re-signs.
          finalRef.current = true;
          setResolved({ forKey: key, src: null, loading: false, error });
        });
    };

    failuresRef.current = 0;
    finalRef.current = false;
    resignRef.current = () => {
      clearTimer();
      timer = setTimeout(() => sign(true), RESIGN_BACKOFF_MS);
    };
    giveUpRef.current = () => {
      generation++;
      clearTimer();
      finalRef.current = true;
      setResolved({ forKey: key, src: null, loading: false, error: new Error("media_unavailable") });
    };
    sign(false);
    return () => {
      active = false;
      clearTimer();
      resignRef.current = null;
      giveUpRef.current = null;
    };
  }, [key]);

  const onError = useCallback(() => {
    if (finalRef.current) return;
    failuresRef.current += 1;
    if (failuresRef.current > MAX_RESIGNS) giveUpRef.current?.();
    else resignRef.current?.();
  }, []);

  const onLoaded = useCallback(() => {
    failuresRef.current = 0;
  }, []);

  const audioRef = useCallback(
    (el: HTMLMediaElement | null) => {
      elementRef.current?.removeEventListener("loadeddata", onLoaded);
      elementRef.current = el;
      el?.addEventListener("loadeddata", onLoaded);
    },
    [onLoaded],
  );

  const current = key !== null && resolved?.forKey === key ? resolved : null;
  return {
    src: current?.src ?? null,
    loading: key !== null && current === null,
    error: current?.error ?? null,
    onError,
    audioRef,
  };
}
