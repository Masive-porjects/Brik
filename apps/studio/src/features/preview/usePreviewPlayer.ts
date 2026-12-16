"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { safeCloseAudioContext } from "@/lib/audioContext";
import {
  fetchPreview,
  PREVIEW_SECONDS,
  previewTargetKey,
  type PreviewAudio,
  type PreviewTarget,
} from "./previewApi";
import { classifyPreviewError, type PreviewErrorKind } from "./previewErrors";
import { ORIGINAL_KEY } from "./previewGains";

/** Time constant of every gain move (AGENTS.md anti-zipper rule). */
const FADE_SECONDS = 0.02;
const TICK_MS = 250;

export interface PreviewPlayerOptions {
  /** Demo session or project the slices belong to; null loads nothing. */
  target: PreviewTarget | null;
  /** Start of the 30 s window, in seconds. */
  windowStart: number;
  /** Sources to keep decoded: `ORIGINAL_KEY` and preset ids. */
  keys: readonly string[];
  /** The source the user hears; every other source plays muted. */
  audible: string | null;
  /** Loudness-matched volume of each source (0..1). */
  gains: Record<string, number>;
  /** Injected in tests; the browser AudioContext otherwise. */
  createContext?: () => AudioContext;
  /** Loads a preset's window. Default: the slice of its full-track master. */
  fetchPresetWindow?: (presetId: string, start: number, signal: AbortSignal) => Promise<PreviewAudio>;
}

interface Voice {
  source: AudioBufferSourceNode;
  gain: GainNode;
}

function browserContext(): AudioContext {
  const Ctor =
    window.AudioContext ??
    (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  return new Ctor();
}

/**
 * Web Audio A/B of the 30 s window (preview-30s S3). Every decoded source
 * plays in sync through its own gain; switching the audible source only
 * crossfades the gains with `setTargetAtTime`, so the position is kept.
 */
export function usePreviewPlayer({
  target,
  windowStart,
  keys,
  audible,
  gains,
  createContext = browserContext,
  fetchPresetWindow,
}: PreviewPlayerOptions) {
  const windowId = `${previewTargetKey(target)}@${windowStart}`;
  const keysId = keys.join("|");
  const keyList = useMemo(() => (keysId ? keysId.split("|") : []), [keysId]);
  const gainsId = JSON.stringify(gains);

  const ctxRef = useRef<AudioContext | null>(null);
  const buffers = useRef(new Map<string, AudioBuffer>());
  const bufferWindow = useRef<string | null>(null);
  const inflight = useRef(new Map<string, AbortController>());
  const voices = useRef(new Map<string, Voice>());
  const clock = useRef({ running: false, startedAt: 0, base: 0 });
  const mix = useRef({ audible, gains });

  const [loaded, setLoaded] = useState({ windowId: "", keys: [] as string[] });
  const [served, setServed] = useState<{ windowId: string; start: number; duration: number } | null>(null);
  const [failure, setFailure] = useState<{ windowId: string; message: string; kind: PreviewErrorKind } | null>(null);
  const [playingWindow, setPlayingWindow] = useState<string | null>(null);
  const [tick, setTick] = useState({ windowId: "", position: 0 });
  const [attempt, setAttempt] = useState(0);

  const playing = playingWindow === windowId;
  const error = failure?.windowId === windowId ? failure.message : null;
  const errorKind = failure?.windowId === windowId ? failure.kind : null;
  const duration = served?.windowId === windowId ? served.duration : PREVIEW_SECONDS;
  const servedStart = served?.windowId === windowId ? served.start : windowStart;
  const position = tick.windowId === windowId ? tick.position : 0;
  const loading =
    Boolean(target) &&
    !error &&
    keyList.some((key) => loaded.windowId !== windowId || !loaded.keys.includes(key));

  useEffect(() => {
    mix.current = { audible, gains };
  });

  const targetFor = useCallback((key: string) => {
    const { audible: heard, gains: volumes } = mix.current;
    return key === heard ? (volumes[key] ?? 1) : 0;
  }, []);

  const currentPosition = useCallback(() => {
    const ctx = ctxRef.current;
    const { running, startedAt, base } = clock.current;
    return running && ctx ? base + (ctx.currentTime - startedAt) : base;
  }, []);

  const stopVoice = useCallback((key: string) => {
    const voice = voices.current.get(key);
    if (!voice) return;
    try {
      voice.source.stop();
    } catch {
      // Already ended.
    }
    voice.source.disconnect();
    voice.gain.disconnect();
    voices.current.delete(key);
  }, []);

  const stopAll = useCallback(() => {
    for (const key of [...voices.current.keys()]) stopVoice(key);
  }, [stopVoice]);

  const startVoice = useCallback(
    (key: string, offset: number) => {
      const ctx = ctxRef.current;
      const buffer = buffers.current.get(key);
      if (!ctx || !buffer || voices.current.has(key)) return;
      const source = ctx.createBufferSource();
      source.buffer = buffer;
      const gain = ctx.createGain();
      // A voice joins from silence and fades to its level: no click.
      gain.gain.setValueAtTime(0, ctx.currentTime);
      gain.gain.setTargetAtTime(targetFor(key), ctx.currentTime, FADE_SECONDS);
      source.connect(gain);
      gain.connect(ctx.destination);
      source.start(0, Math.min(offset, buffer.duration));
      voices.current.set(key, { source, gain });
    },
    [targetFor],
  );

  // Load (fetch + decode) every source of the window; a new window starts over.
  useEffect(() => {
    if (!target) return;
    if (bufferWindow.current !== windowId) {
      for (const controller of inflight.current.values()) controller.abort();
      inflight.current.clear();
      stopAll();
      buffers.current.clear();
      bufferWindow.current = windowId;
      clock.current = { running: false, startedAt: 0, base: 0 };
    }
    for (const key of [...buffers.current.keys(), ...inflight.current.keys()]) {
      if (keyList.includes(key)) continue;
      inflight.current.get(key)?.abort();
      inflight.current.delete(key);
      buffers.current.delete(key);
      stopVoice(key);
    }
    if (!ctxRef.current) ctxRef.current = createContext();
    const ctx = ctxRef.current;
    for (const key of keyList) {
      if (buffers.current.has(key) || inflight.current.has(key)) continue;
      const controller = new AbortController();
      inflight.current.set(key, controller);
      const isOriginal = key === ORIGINAL_KEY;
      const request =
        !isOriginal && fetchPresetWindow
          ? fetchPresetWindow(key, windowStart, controller.signal)
          : fetchPreview(target, isOriginal ? "original" : "mastered", isOriginal ? null : key, windowStart, controller.signal);
      request
        .then(async (slice) => {
          const buffer = await ctx.decodeAudioData(slice.audio);
          if (controller.signal.aborted) return;
          inflight.current.delete(key);
          buffers.current.set(key, buffer);
          if (isOriginal) setServed({ windowId, start: slice.start, duration: slice.duration });
          setLoaded((current) => ({
            windowId,
            keys: current.windowId === windowId ? [...current.keys, key] : [key],
          }));
          // A source that arrives during playback joins at the current position.
          if (clock.current.running) startVoice(key, currentPosition());
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted) return;
          inflight.current.delete(key);
          setFailure({
            windowId,
            message: err instanceof Error ? err.message : String(err),
            kind: classifyPreviewError(err),
          });
        });
    }
  }, [target, windowStart, windowId, keyList, attempt, createContext, fetchPresetWindow, startVoice, stopVoice, stopAll, currentPosition]);

  // Crossfade: only the gains move, every voice keeps its position.
  useEffect(() => {
    const ctx = ctxRef.current;
    if (!ctx) return;
    for (const [key, voice] of voices.current) {
      voice.gain.gain.setTargetAtTime(targetFor(key), ctx.currentTime, FADE_SECONDS);
    }
  }, [audible, gainsId, playing, targetFor]);

  const stopAt = useCallback(
    (base: number) => {
      clock.current = { running: false, startedAt: 0, base };
      stopAll();
      setPlayingWindow(null);
      setTick({ windowId, position: base });
    },
    [stopAll, windowId],
  );

  useEffect(() => {
    if (!playing) return;
    const timer = setInterval(() => {
      const now = currentPosition();
      if (now >= duration) stopAt(0);
      else setTick({ windowId, position: now });
    }, TICK_MS);
    return () => clearInterval(timer);
  }, [playing, duration, windowId, currentPosition, stopAt]);

  useEffect(() => {
    const pending = inflight.current;
    const decoded = buffers.current;
    return () => {
      for (const controller of pending.values()) controller.abort();
      pending.clear();
      stopAll();
      decoded.clear();
      bufferWindow.current = null;
      clock.current = { running: false, startedAt: 0, base: 0 };
      const ctx = ctxRef.current;
      ctxRef.current = null;
      void safeCloseAudioContext(ctx);
    };
  }, [stopAll]);

  const toggle = useCallback(() => {
    const ctx = ctxRef.current;
    if (!ctx) return;
    if (clock.current.running) {
      stopAt(currentPosition());
      return;
    }
    void ctx.resume();
    const base = clock.current.base >= duration ? 0 : clock.current.base;
    clock.current = { running: true, startedAt: ctx.currentTime, base };
    for (const key of buffers.current.keys()) startVoice(key, base);
    setPlayingWindow(windowId);
  }, [duration, windowId, currentPosition, startVoice, stopAt]);

  const retry = useCallback(() => {
    setFailure(null);
    setAttempt((n) => n + 1);
  }, []);

  const loadedKeys = loaded.windowId === windowId ? loaded.keys : [];

  return { playing, loading, loadedKeys, error, errorKind, position, duration, servedStart, toggle, retry };
}
