"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import type { AlbumPreviewState } from "./types";

/** Point the player at `url` from second `at` and start it; `onEnded` runs when the track finishes. */
function playFrom(audio: HTMLAudioElement, url: string, at: number, onEnded: () => void): Promise<void> {
  audio.onended = onEnded;
  audio.src = url;
  if (at > 0) audio.currentTime = at;
  return audio.play();
}

/**
 * The track a preview key belongs to: `"<track>:<medium>"` keys of one track
 * (its original, mix and master) share it, a bare key is its own track.
 */
const trackOf = (key: string): string => key.split(":")[0];

/**
 * In-app preview of the album's masters (S6): one HTMLAudioElement, so only
 * one track plays at a time. The URL is resolved on every play because the
 * signed playback URL is short-lived. Switching between media of the SAME
 * track (`"<track>:<medium>"` keys) keeps the position, so the comparison is
 * heard at the same moment (album-mix-master-steps S3).
 */
export function useAlbumPreview() {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  /** Bumped on every play/stop: a late URL of an older request is dropped. */
  const requestRef = useRef(0);
  const [state, setState] = useState<AlbumPreviewState>({
    playingKey: null,
    loadingKey: null,
    failedKey: null,
  });

  const stop = useCallback(() => {
    requestRef.current += 1;
    audioRef.current?.pause();
    setState({ playingKey: null, loadingKey: null, failedKey: null });
  }, []);

  const toggle = useCallback(
    async (key: string, resolveUrl: () => Promise<string>) => {
      if (state.playingKey === key) {
        stop();
        return;
      }
      // A/B: another medium of the playing track resumes where this one is.
      const at =
        state.playingKey !== null && trackOf(state.playingKey) === trackOf(key)
          ? (audioRef.current?.currentTime ?? 0)
          : 0;
      audioRef.current?.pause();
      const request = ++requestRef.current;
      setState({ playingKey: null, loadingKey: key, failedKey: null });
      try {
        const url = await resolveUrl();
        if (request !== requestRef.current) return;
        const audio = audioRef.current ?? new Audio();
        audioRef.current = audio;
        await playFrom(audio, url, at, () => {
          if (request === requestRef.current) setState((s) => ({ ...s, playingKey: null }));
        });
        if (request !== requestRef.current) return;
        setState({ playingKey: key, loadingKey: null, failedKey: null });
      } catch {
        if (request !== requestRef.current) return;
        setState({ playingKey: null, loadingKey: null, failedKey: key });
      }
    },
    [state.playingKey, stop],
  );

  useEffect(
    () => () => {
      requestRef.current += 1;
      audioRef.current?.pause();
      audioRef.current = null;
    },
    [],
  );

  return { ...state, toggle, stop };
}
