"use client";

import { useEffect, useSyncExternalStore } from "react";
import { fetchBrikFeatures, type BrikFeatures } from "./api";

/** Waits between the attempts of one read (so 1 + 3 tries). */
export const FEATURE_RETRY_MS = [1000, 2000, 4000] as const;
/** While the flags cannot be read, try again this often in the background. */
export const FEATURE_BACKGROUND_RETRY_MS = 30_000;

export interface BrikFeatureState extends BrikFeatures {
  /** The flags were read, or every retry failed. */
  loaded: boolean;
  /** Every retry failed: Brik IA is unknown, the studio stays manual. */
  failed: boolean;
}

const OFF: BrikFeatures = { brik_ai_recommend: false, brik_ai_llm: false };
const INITIAL: BrikFeatureState = { ...OFF, loaded: false, failed: false };

// One read shared by every component of the page. A failure is never kept:
// the next attempt (background retry or a new mount) reads again.
let state: BrikFeatureState = INITIAL;
let reading: Promise<void> | null = null;
let backgroundTimer: ReturnType<typeof setTimeout> | null = null;
const listeners = new Set<() => void>();

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

function publish(next: BrikFeatureState): void {
  state = next;
  for (const listener of listeners) listener();
}

async function readWithRetries(): Promise<void> {
  for (let attempt = 0; ; attempt++) {
    try {
      const features = await fetchBrikFeatures();
      publish({ ...features, loaded: true, failed: false });
      return;
    } catch {
      if (attempt >= FEATURE_RETRY_MS.length) break;
      await wait(FEATURE_RETRY_MS[attempt]);
    }
  }
  publish({ ...OFF, loaded: true, failed: true });
  scheduleBackgroundRetry();
}

function scheduleBackgroundRetry(): void {
  if (backgroundTimer) return;
  backgroundTimer = setTimeout(() => {
    backgroundTimer = null;
    if (listeners.size === 0) return; // nobody is looking: the next mount reads
    fetchBrikFeatures()
      .then((features) => publish({ ...features, loaded: true, failed: false }))
      .catch(() => scheduleBackgroundRetry());
  }, FEATURE_BACKGROUND_RETRY_MS);
}

function ensureRead(): void {
  if (state.loaded && !state.failed) return;
  if (reading) return;
  reading = readWithRetries().finally(() => {
    reading = null;
  });
}

/** Test seam: forget the flags read so far. */
export function resetBrikFeaturesCache(): void {
  state = INITIAL;
  reading = null;
  if (backgroundTimer) clearTimeout(backgroundTimer);
  backgroundTimer = null;
  listeners.clear();
}

/**
 * The Brik IA flags of the backend this studio talks to (`BRIK_AI_RECOMMEND`,
 * `BRIK_AI_LLM`). Off until they arrive, so a hidden feature never flashes
 * on. A failed read is retried; after the retries `failed` is set and the
 * read keeps being retried in the background, so Brik IA comes back without
 * a reload.
 */
export function useBrikFeatures(): BrikFeatureState {
  const current = useSyncExternalStore(subscribe, getState, getServerState);
  useEffect(() => {
    ensureRead();
  }, []);
  return current;
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const getState = (): BrikFeatureState => state;
const getServerState = (): BrikFeatureState => INITIAL;
