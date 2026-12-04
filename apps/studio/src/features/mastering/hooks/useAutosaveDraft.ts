"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import type { MasteringParameters } from "@/lib/api";

export type AutosaveStatus = "idle" | "saving" | "saved" | "error";

interface UseAutosaveDraftProps {
  /** What is being edited (the open project); null = nothing to save. */
  saveKey: string | null;
  /** Writes the knobs and preset where they are kept between visits. */
  save: (params: MasteringParameters, activePresetId: string | null) => Promise<void>;
  params: MasteringParameters;
  activePresetId: string | null;
  enabled?: boolean;
  debounceMs?: number;
}

export function useAutosaveDraft({
  saveKey: trackId,
  save,
  params,
  activePresetId,
  enabled = true,
  debounceMs = 800,
}: UseAutosaveDraftProps) {
  const [autosaveStatus, setAutosaveStatus] = useState<AutosaveStatus>("idle");
  const [lastSavedAt, setLastSavedAt] = useState<Date | null>(null);

  const timerRef = useRef<NodeJS.Timeout | null>(null);
  const idleTimerRef = useRef<NodeJS.Timeout | null>(null);
  const lastSerializedRef = useRef<string>("");
  const saveRef = useRef(save);
  useEffect(() => {
    saveRef.current = save;
  }, [save]);

  const forceSave = useCallback(async () => {
    if (!trackId || !enabled) return;
    try {
      setAutosaveStatus("saving");
      await saveRef.current(params, activePresetId);
      lastSerializedRef.current = JSON.stringify({ params, activePresetId });
      setAutosaveStatus("saved");
      setLastSavedAt(new Date());

      if (idleTimerRef.current) clearTimeout(idleTimerRef.current);
      idleTimerRef.current = setTimeout(() => {
        setAutosaveStatus("idle");
      }, 2500);
    } catch {
      setAutosaveStatus("error");
    }
  }, [trackId, enabled, params, activePresetId]);

  const currentTrackIdRef = useRef<string | null>(null);

  useEffect(() => {
    if (!trackId || !enabled) {
      currentTrackIdRef.current = null;
      lastSerializedRef.current = "";
      return;
    }

    const currentSerialized = JSON.stringify({ params, activePresetId });

    // When track changes, update baseline so we don't overwrite restored draft with defaults
    if (currentTrackIdRef.current !== trackId) {
      currentTrackIdRef.current = trackId;
      lastSerializedRef.current = currentSerialized;
      if (timerRef.current) clearTimeout(timerRef.current);
      setAutosaveStatus("idle");
      return;
    }

    // Initial baseline on track load
    if (!lastSerializedRef.current) {
      lastSerializedRef.current = currentSerialized;
      return;
    }

    // If identical to last saved, do nothing
    if (lastSerializedRef.current === currentSerialized) {
      return;
    }

    setAutosaveStatus("saving");

    if (timerRef.current) {
      clearTimeout(timerRef.current);
    }

    timerRef.current = setTimeout(async () => {
      try {
        await saveRef.current(params, activePresetId);
        lastSerializedRef.current = currentSerialized;
        setAutosaveStatus("saved");
        setLastSavedAt(new Date());

        if (idleTimerRef.current) clearTimeout(idleTimerRef.current);
        idleTimerRef.current = setTimeout(() => {
          setAutosaveStatus("idle");
        }, 2500);
      } catch (err) {
        console.error("Autosave draft failed:", err);
        setAutosaveStatus("error");
      }
    }, debounceMs);

    return () => {
      if (timerRef.current) {
        clearTimeout(timerRef.current);
      }
    };
  }, [trackId, enabled, params, activePresetId, debounceMs]);

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
      if (idleTimerRef.current) clearTimeout(idleTimerRef.current);
    };
  }, []);

  return {
    // Without an active track there is nothing to autosave, so the status is derived
    // here rather than reset from an effect one render later. Reactivation still
    // resets the stored status through the track-changed branch below.
    autosaveStatus: trackId && enabled ? autosaveStatus : "idle",
    lastSavedAt,
    forceSave,
  };
}
