"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { AlertCircle, Check, FlaskConical, Loader2, Pause, Play, RotateCcw, Shuffle } from "lucide-react";

import { useTranslation } from "@/i18n";
import { DEFAULT_PARAMS, type MasteringParameters, type SessionData } from "@/lib/api";
import { PRESETS } from "@/presentation/components/ModulePanel";
import FullTrackActions from "./FullTrackActions";
import { PREVIEW_SECONDS, renderPreview, type PreviewAudio, type PreviewTarget } from "./previewApi";
import { ANALYZING_RETRY_MS, nextWindowStart, previewErrorActions } from "./previewErrors";
import { ORIGINAL_KEY, previewGains } from "./previewGains";
import { useFullTrackDownload } from "./useFullTrackDownload";
import { usePreviewPlayer } from "./usePreviewPlayer";

export interface PresetPreviewPanelProps {
  /** A guest's demo session or a signed-in user's project (S14). */
  target: PreviewTarget;
  /** Length of the whole track, in seconds. */
  durationSeconds: number;
  /** Integrated LUFS of the original, for the loudness match until the
   *  window's own measurement arrives. */
  originalLufs: number | null;
  /** The parameters `/process` would get for a preset (workflow `presetParamsFor`). */
  presetParamsFor: (presetParams: MasteringParameters) => MasteringParameters;
  /** Streams the session's master (the fallback of the full-track download). */
  studio: {
    read(): Promise<SessionData>;
    download(format: "wav" | "mp3", presetId?: string): Promise<Blob>;
  };
  /** Applies a preset as the session's full master (S10). Without it the
   *  full-track section is not shown. */
  onUseForFullTrack?: (presetId: string) => void | Promise<void>;
  /** Preset whose full master is the session's master right now. */
  fullTrackPresetId?: string | null;
  /** The session's full master is being applied or rendered. */
  fullTrackBusy?: boolean;
  /** Downloads are for admins only (role gating S3). */
  canDownload?: boolean;
}

/** The window is committed (and its audio refetched) once the slider rests. */
const WINDOW_COMMIT_MS = 300;
/** Automatic retries while the track is still analyzed (then the user keeps
 *  the Retry button). */
const MAX_ANALYZING_RETRIES = 6;

function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

function range(start: number, length: number, trackSeconds: number): string {
  return `${clock(start)} – ${clock(Math.min(start + length, trackSeconds))}`;
}

/** Chips reach 44 px on touch screens (narrow), the compact size from `sm` up. */
const chip =
  "min-h-11 sm:min-h-0 rounded-full border px-3 py-1.5 text-xs font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-primary)]";

function chipStyle(on: boolean) {
  return {
    borderColor: on ? "var(--accent-primary)" : "var(--border-subtle)",
    color: on ? "var(--accent-primary)" : "var(--text-primary)",
    background: on ? "var(--bg-base)" : "transparent",
  };
}

/**
 * 30 s trial of ONE preset at a time (owner decision 2026-12-16): the user
 * picks a preset from a list and only the chosen 30 s window is mastered with
 * it, then plays against the original window with loudness matching. The
 * trial never touches the full master: only "Generate full track" masters the
 * whole song, and an admin can then download it.
 */
export default function PresetPreviewPanel({
  target: givenTarget,
  durationSeconds,
  originalLufs,
  presetParamsFor,
  studio,
  onUseForFullTrack,
  fullTrackPresetId = null,
  fullTrackBusy = false,
  canDownload = false,
}: PresetPreviewPanelProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const selectId = useId();
  // One object per demo session or project, whatever the caller rebuilds:
  // the player keys its requests on it.
  const targetMode = givenTarget.mode;
  const targetId = givenTarget.mode === "project" ? givenTarget.projectId : givenTarget.sessionId;
  const target = useMemo<PreviewTarget>(
    () =>
      targetMode === "project"
        ? { mode: "project", projectId: targetId }
        : { mode: "demo", sessionId: targetId },
    [targetMode, targetId],
  );
  const downloadBlob = useCallback((presetId: string) => studio.download("wav", presetId), [studio]);
  const delivery = useFullTrackDownload({ target, downloadBlob });

  const [windowStart, setWindowStartState] = useState(0);
  const [draft, setDraft] = useState<number | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [previousId, setPreviousId] = useState<string | null>(null);
  const [matching, setMatching] = useState(true);
  const [hearOriginal, setHearOriginal] = useState(false);
  /** Loudness of each rendered window, keyed by `${start}:${presetId}`. */
  const [measured, setMeasured] = useState<Record<string, { lufs: number | null; original: number | null }>>({});

  const setWindowStart = useCallback((seconds: number) => {
    setWindowStartState(Number.isFinite(seconds) ? Math.max(0, seconds) : 0);
  }, []);

  useEffect(() => {
    if (draft === null) return;
    const timer = setTimeout(() => {
      setWindowStart(draft);
      setDraft(null);
    }, WINDOW_COMMIT_MS);
    return () => clearTimeout(timer);
  }, [draft, setWindowStart]);

  // The latest parameter builder, read by the stable window loader below.
  const paramsFor = useRef(presetParamsFor);
  useEffect(() => {
    paramsFor.current = presetParamsFor;
  }, [presetParamsFor]);

  const fetchPresetWindow = useCallback(
    async (presetId: string, start: number, signal: AbortSignal): Promise<PreviewAudio> => {
      const preset = PRESETS.find((p) => p.id === presetId);
      const params = paramsFor.current(preset?.params ?? DEFAULT_PARAMS);
      const rendered = await renderPreview(target, presetId, params, start, signal);
      setMeasured((current) => ({
        ...current,
        [`${start}:${presetId}`]: { lufs: rendered.lufs, original: rendered.originalLufs },
      }));
      return rendered;
    },
    [target],
  );

  const keys = activeId ? [ORIGINAL_KEY, activeId] : [ORIGINAL_KEY];
  const windowMeasure = activeId ? measured[`${windowStart}:${activeId}`] : undefined;
  // The window of the active preset came back from the render: it can be heard.
  const rendered = activeId !== null && windowMeasure !== undefined;
  const audible = hearOriginal || !rendered ? ORIGINAL_KEY : activeId;
  const gains = previewGains({
    matching,
    keys,
    originalLufs: windowMeasure?.original ?? originalLufs,
    presetLufs: activeId ? { [activeId]: windowMeasure?.lufs ?? null } : {},
  });

  const player = usePreviewPlayer({
    target,
    windowStart,
    keys,
    audible,
    gains,
    fetchPresetWindow,
  });
  const activeReady =
    activeId !== null && rendered && player.loadedKeys.includes(activeId) && !player.error;
  const heard = activeReady ? audible : ORIGINAL_KEY;

  const maxStart = Math.max(0, Math.floor(durationSeconds - PREVIEW_SECONDS));
  const shownStart = draft ?? windowStart;
  const playedStart = player.servedStart ?? windowStart;
  const playedRange = range(playedStart, player.duration ?? PREVIEW_SECONDS, durationSeconds);
  const activeName = activeId ? t(`mastering.presets.${activeId}.name`) : null;
  const rendering = activeId !== null && player.loading;

  const select = (presetId: string | null) => {
    if (presetId === activeId) return;
    setPreviousId(activeId);
    setActiveId(presetId);
    setHearOriginal(false);
  };
  const restorePrevious = () => {
    if (previousId === null) return;
    setPreviousId(activeId);
    setActiveId(previousId);
    setHearOriginal(false);
  };

  // Actionable errors (S8): a failed window says what to do.
  const failureKind = player.error ? (player.errorKind ?? "generic") : null;
  const actions = failureKind ? previewErrorActions(failureKind, "window", maxStart > 0) : [];
  const tryAnotherWindow = () => {
    setDraft(null);
    setWindowStart(nextWindowStart(windowStart, maxStart, PREVIEW_SECONDS));
  };

  // A track still being analyzed gets its window retried on its own.
  const analyzingRetries = useRef(0);
  const { retry } = player;
  useEffect(() => {
    if (failureKind !== "analyzing") {
      if (!failureKind) analyzingRetries.current = 0;
      return;
    }
    if (analyzingRetries.current >= MAX_ANALYZING_RETRIES) return;
    const timer = setTimeout(() => {
      analyzingRetries.current += 1;
      retry();
    }, ANALYZING_RETRY_MS);
    return () => clearTimeout(timer);
  }, [failureKind, retry]);

  return (
    <motion.section
      aria-labelledby={titleId}
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
      className="w-full rounded-3xl border border-dashed p-4 shadow-lg backdrop-blur-2xl sm:p-5"
      style={{ background: "var(--bg-glass-elevated)", borderColor: "var(--accent-primary)" }}
    >
      <header className="min-w-0">
        <h2 id={titleId} className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
          <FlaskConical size={16} aria-hidden="true" className="text-[var(--accent-primary)]" />
          {t("preview.title")}
        </h2>
        <p className="mt-1 text-xs text-[var(--text-secondary)]">{t("preview.subtitle")}</p>
      </header>

      {/* One preset at a time, from a list. */}
      <label htmlFor={selectId} className="mt-4 block text-xs font-medium text-[var(--text-primary)]">
        {t("preview.pickLabel")}
      </label>
      <select
        id={selectId}
        value={activeId ?? ""}
        onChange={(event) => select(event.target.value || null)}
        className="mt-2 min-h-11 w-full rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-2 text-sm text-[var(--text-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-primary)] sm:min-h-0"
      >
        <option value="">{t("preview.pickPlaceholder")}</option>
        {PRESETS.map((preset) => (
          <option key={preset.id} value={preset.id}>
            {t(`mastering.presets.${preset.id}.name`)}
          </option>
        ))}
      </select>

      {/* What the user is waiting on right now. */}
      {activeId && (rendering || activeReady) && (
        <p
          role="status"
          aria-live="polite"
          className="mt-3 flex items-center gap-2 rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] p-3 text-xs font-medium text-[var(--text-primary)]"
        >
          {rendering ? (
            <Loader2 size={14} aria-hidden="true" className="shrink-0 animate-spin text-[var(--accent-primary)]" />
          ) : (
            <Check size={14} aria-hidden="true" className="shrink-0 text-[var(--accent-primary)]" />
          )}
          <span className="min-w-0">
            {rendering ? t("preview.stage.window", { name: activeName ?? "" }) : t("preview.stage.ready")}
          </span>
        </p>
      )}

      {/* Player bar: always says it is a 30 s trial (S6). */}
      <div className="mt-4 flex flex-wrap items-center gap-2 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5">
        <span className="shrink-0 whitespace-nowrap rounded-full bg-[var(--accent-primary)] px-2.5 py-1 text-xs font-bold text-[var(--text-on-accent)]">
          {t("preview.badge", { range: playedRange })}
        </span>
        <button
          type="button"
          onClick={player.error ? player.retry : player.toggle}
          disabled={player.loading && !player.loadedKeys.includes(ORIGINAL_KEY)}
          aria-label={player.playing ? t("preview.pause") : t("preview.play")}
          className="flex size-11 shrink-0 items-center justify-center rounded-full bg-[var(--accent-primary)] text-[var(--text-on-accent)] transition-opacity disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--text-primary)] sm:size-8"
        >
          {player.playing ? <Pause size={14} aria-hidden="true" /> : <Play size={14} aria-hidden="true" />}
        </button>
        <span className="text-xs tabular-nums text-[var(--text-secondary)]">
          {player.loadedKeys.includes(ORIGINAL_KEY)
            ? `${clock(player.position)} / ${clock(player.duration ?? PREVIEW_SECONDS)}`
            : t("preview.loading")}
        </span>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            aria-pressed={heard === ORIGINAL_KEY}
            onClick={() => setHearOriginal(true)}
            className={chip}
            style={chipStyle(heard === ORIGINAL_KEY)}
          >
            {t("preview.sourceOriginal")}
          </button>
          <button
            type="button"
            aria-pressed={heard !== ORIGINAL_KEY}
            disabled={!activeReady}
            onClick={() => setHearOriginal(false)}
            className={chip}
            style={chipStyle(heard !== ORIGINAL_KEY)}
          >
            {activeName ? t("preview.sourcePreset", { name: activeName }) : t("preview.sourcePresetEmpty")}
          </button>
          <button
            type="button"
            role="switch"
            aria-checked={matching}
            title={t("preview.loudnessMatchHint")}
            onClick={() => setMatching((on) => !on)}
            className={chip}
            style={chipStyle(matching)}
          >
            {t("preview.loudnessMatch")}
          </button>
        </div>
      </div>

      {/* 30 s window over the track (S1). */}
      <label className="mt-4 block">
        <span className="flex items-center justify-between text-xs font-medium text-[var(--text-primary)]">
          <span>{t("preview.windowLabel")}</span>
          <span className="tabular-nums text-[var(--text-secondary)]">
            {t("preview.window", { range: range(shownStart, PREVIEW_SECONDS, durationSeconds) })}
          </span>
        </span>
        <input
          type="range"
          min={0}
          max={maxStart}
          step={1}
          value={Math.min(shownStart, maxStart)}
          disabled={maxStart === 0}
          aria-label={t("preview.windowLabel")}
          aria-valuetext={range(shownStart, PREVIEW_SECONDS, durationSeconds)}
          onChange={(event) => setDraft(Number(event.target.value))}
          className="mt-2 h-11 w-full accent-[var(--accent-primary)] sm:h-auto"
        />
      </label>

      {/* Active and previous trial (S7). */}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
        <AnimatePresence mode="wait" initial={false}>
          <motion.p
            key={activeId ?? "none"}
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.15 }}
            className="text-sm font-medium text-[var(--text-primary)]"
          >
            {activeName ? t("preview.active", { name: activeName }) : t("preview.noneActive")}
          </motion.p>
        </AnimatePresence>
        <button
          type="button"
          onClick={restorePrevious}
          disabled={previousId === null}
          className={`${chip} flex items-center gap-1.5`}
          style={chipStyle(false)}
        >
          <RotateCcw size={12} aria-hidden="true" />
          {t("preview.restorePrevious")}
        </button>
      </div>

      {/* Full track (S10): the chosen preset on the whole song, then its download. */}
      {onUseForFullTrack && (
        <FullTrackActions
          presetId={activeReady ? activeId : null}
          presetName={activeReady ? activeName : null}
          appliedId={fullTrackPresetId}
          busy={fullTrackBusy}
          canDownload={canDownload}
          onUse={(presetId) => void onUseForFullTrack?.(presetId)}
          delivery={delivery}
        />
      )}

      {/* A failure says what happened and what to do; no button stays stuck (S8). */}
      <AnimatePresence>
        {failureKind && (
          <motion.div
            role="alert"
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            className="mt-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] p-3 text-xs text-[var(--text-primary)]"
          >
            <p className="flex items-start gap-2">
              <AlertCircle size={14} aria-hidden="true" className="mt-0.5 shrink-0" style={{ color: "var(--accent-error)" }} />
              <span>
                <span className="block font-semibold">{t("preview.errors.windowTitle")}</span>
                <span className="block text-[var(--text-secondary)]">{t(`preview.errors.${failureKind}`)}</span>
              </span>
            </p>
            {actions.length > 0 && (
              <div className="mt-2 flex flex-wrap justify-end gap-1.5">
                {actions.includes("anotherWindow") && (
                  <button
                    type="button"
                    onClick={tryAnotherWindow}
                    className={`${chip} flex items-center gap-1.5`}
                    style={chipStyle(false)}
                  >
                    <Shuffle size={12} aria-hidden="true" />
                    {t("preview.anotherWindow")}
                  </button>
                )}
                <button type="button" onClick={player.retry} className={chip} style={chipStyle(true)}>
                  {t("preview.retry")}
                </button>
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </motion.section>
  );
}
