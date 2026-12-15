"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { MasteringParameters, SessionData } from "@/lib/api";
import {
  orderByFavorites,
  presetPreviewStatus,
  type PresetMasters,
  type PreviewStatus,
} from "./presetPreview";
import { warmPreviews } from "./previewApi";

/** Where the favorite presets are kept between visits. */
export const FAVORITES_KEY = "brik.preview.favorites";

/** Stop following the warm-up after this long (a reset stops it server-side
 *  and its presets would otherwise look queued forever). */
const MAX_FOLLOW_MS = 20 * 60_000;

export interface UsePresetPreviewOptions {
  /** Session the previews belong to; null disables the hook. */
  sessionId: string | null;
  /** The `preview_30s` flag (and any other reason to hide the preview). */
  enabled: boolean;
  /** Every preset of the grid, in display order. */
  presetIds: readonly string[];
  /** The parameters `/process` would get for a preset (`presetParamsFor`). */
  buildParams: (presetId: string) => MasteringParameters;
  /** Re-reads the session, for the per-preset render status. */
  readSession: () => Promise<SessionData>;
  /** How often the warm-up is followed. */
  pollMs?: number;
}

function loadFavorites(): string[] {
  try {
    const raw = localStorage.getItem(FAVORITES_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((id) => typeof id === "string") : [];
  } catch {
    return [];
  }
}

/**
 * State of the 30 s preset preview (preview-30s S2, S5, S7): favorites, the
 * warm-up of the full-track masters (favorites first) and its per-preset
 * status, the 30 s window, and the active and previous trial.
 */
export function usePresetPreview({
  sessionId,
  enabled,
  presetIds,
  buildParams,
  readSession,
  pollMs = 3000,
}: UsePresetPreviewOptions) {
  const [favorites, setFavorites] = useState<string[]>(loadFavorites);
  const [requested, setRequested] = useState<ReadonlySet<string>>(new Set());
  const [readyIds, setReadyIds] = useState<ReadonlySet<string>>(new Set());
  const [presetMasters, setPresetMasters] = useState<PresetMasters>({});
  const [following, setFollowing] = useState(false);
  const [warming, setWarming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [windowStart, setWindowStartState] = useState(0);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [previousId, setPreviousId] = useState<string | null>(null);
  const followUntil = useRef(0);

  const statuses = useMemo(() => {
    const out: Record<string, PreviewStatus> = {};
    for (const id of presetIds) {
      const status = presetPreviewStatus(presetMasters, id, requested);
      out[id] = status === "idle" && readyIds.has(id) ? "ready" : status;
    }
    return out;
  }, [presetIds, presetMasters, requested, readyIds]);

  const pending = Object.values(statuses).some(
    (status) => status === "queued" || status === "processing",
  );

  useEffect(() => {
    if (!following) return;
    if (!pending || Date.now() > followUntil.current) {
      setFollowing(false);
      return;
    }
    let cancelled = false;
    const timer = setTimeout(() => {
      readSession()
        .then((session) => {
          if (!cancelled) setPresetMasters({ ...(session.preset_masters ?? {}) });
        })
        .catch(() => {
          // A missed read is retried on the next tick; the grid keeps its state.
          if (!cancelled) setPresetMasters((current) => ({ ...current }));
        });
    }, pollMs);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [following, pending, presetMasters, pollMs, readSession]);

  const warm = useCallback(async () => {
    if (!enabled || !sessionId) return;
    setError(null);
    setWarming(true);
    const items = orderByFavorites(presetIds, favorites).map((id) => ({
      preset_id: id,
      params: buildParams(id),
    }));
    try {
      const answer = await warmPreviews(sessionId, items);
      setRequested(new Set(answer.queued));
      setReadyIds(new Set(answer.ready));
      followUntil.current = Date.now() + MAX_FOLLOW_MS;
      setFollowing(answer.queued.length > 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setWarming(false);
    }
  }, [enabled, sessionId, presetIds, favorites, buildParams]);

  const toggleFavorite = useCallback((presetId: string) => {
    setFavorites((current) => {
      const next = current.includes(presetId)
        ? current.filter((id) => id !== presetId)
        : [...current, presetId];
      try {
        localStorage.setItem(FAVORITES_KEY, JSON.stringify(next));
      } catch {
        // Private mode or a full quota: favorites last for this visit only.
      }
      return next;
    });
  }, []);

  const select = useCallback(
    (presetId: string | null) => {
      if (presetId === activeId) return;
      setPreviousId(activeId);
      setActiveId(presetId);
    },
    [activeId],
  );

  const restorePrevious = useCallback(() => {
    if (previousId === null) return;
    setPreviousId(activeId);
    setActiveId(previousId);
  }, [activeId, previousId]);

  const setWindowStart = useCallback((seconds: number) => {
    setWindowStartState(Number.isFinite(seconds) ? Math.max(0, seconds) : 0);
  }, []);

  return {
    favorites,
    toggleFavorite,
    statuses,
    presetMasters,
    warm,
    warming,
    error,
    windowStart,
    setWindowStart,
    activeId,
    previousId,
    select,
    restorePrevious,
  };
}
