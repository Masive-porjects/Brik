"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { MasteringParameters, SessionData } from "@/lib/api";
import {
  orderByFavorites,
  presetPreviewStatus,
  type PresetMasters,
  type PreviewStatus,
} from "./presetPreview";
import { warmPreviews, type PreviewTarget } from "./previewApi";
import { classifyPreviewError, type PreviewErrorKind } from "./previewErrors";

/** Where the favorite presets are kept between visits. */
export const FAVORITES_KEY = "brik.preview.favorites";

/** Stop following the warm-up after this long (a reset stops it server-side
 *  and its presets would otherwise look queued forever). */
const MAX_FOLLOW_MS = 20 * 60_000;

export interface UsePresetPreviewOptions {
  /** Demo session or project the previews belong to; null disables the hook. */
  target: PreviewTarget | null;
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
  target,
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
  const [errorKind, setErrorKind] = useState<PreviewErrorKind | null>(null);
  const [windowStart, setWindowStartState] = useState(0);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [previousId, setPreviousId] = useState<string | null>(null);
  /** Presets asked to render again: their old "error" entry reads as queued
   *  until the session reports the new render. */
  const [retried, setRetried] = useState<ReadonlySet<string>>(new Set());
  const followUntil = useRef(0);
  /** The latest session entries, read by `warm` without re-creating it on every poll. */
  const mastersNow = useRef(presetMasters);
  useEffect(() => {
    mastersNow.current = presetMasters;
  }, [presetMasters]);

  const statuses = useMemo(() => {
    const out: Record<string, PreviewStatus> = {};
    for (const id of presetIds) {
      const status = presetPreviewStatus(presetMasters, id, requested);
      if (status === "idle" && readyIds.has(id)) out[id] = "ready";
      else if (status === "error" && retried.has(id)) out[id] = "queued";
      else out[id] = status;
    }
    return out;
  }, [presetIds, presetMasters, requested, readyIds, retried]);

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
          if (cancelled) return;
          const masters = { ...(session.preset_masters ?? {}) };
          setPresetMasters(masters);
          // A retried preset left its old error once the session moved on.
          setRetried((current) => new Set([...current].filter((id) => masters[id]?.status === "error")));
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

  /**
   * Warms every preset (favorites first), or only `onlyIds` (a failed
   * preset retried on its own). A partial warm keeps the rest of the grid.
   */
  const warm = useCallback(
    async (onlyIds?: readonly string[]) => {
      if (!enabled || !target) return;
      setError(null);
      setErrorKind(null);
      setWarming(true);
      const ids = onlyIds ? presetIds.filter((id) => onlyIds.includes(id)) : orderByFavorites(presetIds, favorites);
      const items = ids.map((id) => ({ preset_id: id, params: buildParams(id) }));
      try {
        const answer = await warmPreviews(target, items);
        const keep = <T,>(current: ReadonlySet<T>) => (onlyIds ? [...current] : []);
        setRequested((current) => new Set([...keep(current), ...answer.queued]));
        setReadyIds((current) => new Set([...keep(current), ...answer.ready]));
        // Only a failed entry asked again is stale; a fresh failure shows at once.
        const staleErrors = answer.queued.filter((id) => mastersNow.current[id]?.status === "error");
        setRetried((current) => new Set([...keep(current), ...staleErrors]));
        if (answer.queued.length > 0) {
          followUntil.current = Date.now() + MAX_FOLLOW_MS;
          setFollowing(true);
        } else if (!onlyIds) {
          setFollowing(false);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
        setErrorKind(classifyPreviewError(err));
      } finally {
        setWarming(false);
      }
    },
    [enabled, target, presetIds, favorites, buildParams],
  );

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
    errorKind,
    windowStart,
    setWindowStart,
    activeId,
    previousId,
    select,
    restorePrevious,
  };
}
