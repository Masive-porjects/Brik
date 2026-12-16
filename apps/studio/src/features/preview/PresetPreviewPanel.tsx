"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { AlertCircle, Check, FlaskConical, Loader2, Pause, Play, RotateCcw, Shuffle } from "lucide-react";

import { useTranslation } from "@/i18n";
import { DEFAULT_PARAMS, type MasteringParameters, type SessionData } from "@/lib/api";
import { PRESETS } from "@/presentation/components/ModulePanel";
import FullTrackActions from "./FullTrackActions";
import PreviewPresetCard from "./PreviewPresetCard";
import { PREVIEW_SECONDS, type PreviewTarget } from "./previewApi";
import {
  ANALYZING_RETRY_MS,
  nextWindowStart,
  previewErrorActions,
  type PreviewErrorKind,
  type PreviewErrorSource,
} from "./previewErrors";
import { ORIGINAL_KEY, previewGains } from "./previewGains";
import { PREVIEW_STAGES, previewStage, showsWaitEstimate } from "./previewStage";
import { useFullTrackDownload } from "./useFullTrackDownload";
import { usePresetPreview } from "./usePresetPreview";
import { usePreviewPlayer } from "./usePreviewPlayer";

export interface PresetPreviewPanelProps {
  /** A guest's demo session or a signed-in user's project (S14). */
  target: PreviewTarget;
  /** Length of the whole track, in seconds. */
  durationSeconds: number;
  /** Integrated LUFS of the original, for the loudness match. */
  originalLufs: number | null;
  /** The parameters `/process` would get for a preset (workflow `presetParamsFor`). */
  presetParamsFor: (presetParams: MasteringParameters) => MasteringParameters;
  /** Re-reads the session (per-preset render status) and streams its master
   *  (the fallback of the full-track download). */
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

const PRESET_IDS = PRESETS.map((preset) => preset.id);
/** The window is committed (and its slices refetched) once the slider rests. */
const WINDOW_COMMIT_MS = 300;
/** Automatic warm-up retries while the track is still analyzed (then the
 *  user keeps the Retry button). */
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
 * 30 s preset trial (preview-30s S1, S3, S5, S6, S7, S8): pick a 30 s window,
 * prepare the 8 presets (favorites first) with a staged progress, play any
 * ready one against the original with loudness matching, go back to the
 * previous trial, and recover from any failure with a retry.
 * The trial never touches the full master: only "Generate full track" does,
 * and then its full master can be downloaded (S10).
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
  const buildParams = useCallback(
    (presetId: string) =>
      presetParamsFor(PRESETS.find((preset) => preset.id === presetId)?.params ?? DEFAULT_PARAMS),
    [presetParamsFor],
  );
  // One object per demo session or project, whatever the caller rebuilds:
  // the hooks below key their requests and their slices on it.
  const targetMode = givenTarget.mode;
  const targetId = givenTarget.mode === "project" ? givenTarget.projectId : givenTarget.sessionId;
  const target = useMemo<PreviewTarget>(
    () =>
      targetMode === "project"
        ? { mode: "project", projectId: targetId }
        : { mode: "demo", sessionId: targetId },
    [targetMode, targetId],
  );
  const readSession = useCallback(() => studio.read(), [studio]);
  const downloadBlob = useCallback((presetId: string) => studio.download("wav", presetId), [studio]);
  const delivery = useFullTrackDownload({ target, downloadBlob });
  const preview = usePresetPreview({
    target,
    enabled: true,
    presetIds: PRESET_IDS,
    buildParams,
    readSession,
  });
  const { statuses, presetMasters, activeId, previousId, setWindowStart, warm } = preview;

  const [draft, setDraft] = useState<number | null>(null);
  const [matching, setMatching] = useState(true);
  const [hearOriginal, setHearOriginal] = useState(false);

  useEffect(() => {
    if (draft === null) return;
    const timer = setTimeout(() => {
      setWindowStart(draft);
      setDraft(null);
    }, WINDOW_COMMIT_MS);
    return () => clearTimeout(timer);
  }, [draft, setWindowStart]);

  const isReady = (id: string | null): id is string => id !== null && statuses[id] === "ready";
  const activeReady = isReady(activeId);
  const keys = [ORIGINAL_KEY, ...new Set([activeId, previousId].filter(isReady))];
  const presetLufs = Object.fromEntries(
    keys.map((key) => [key, presetMasters[key]?.master_result?.integrated_lufs]),
  );
  const gains = previewGains({ matching, keys, originalLufs, presetLufs });
  const audible = hearOriginal || !activeReady ? ORIGINAL_KEY : activeId;
  const player = usePreviewPlayer({
    target,
    windowStart: preview.windowStart,
    keys,
    audible,
    gains,
  });

  const maxStart = Math.max(0, Math.floor(durationSeconds - PREVIEW_SECONDS));
  const shownStart = draft ?? preview.windowStart;
  const playedStart = player.servedStart ?? preview.windowStart;
  const playedRange = range(playedStart, player.duration ?? PREVIEW_SECONDS, durationSeconds);
  const activeName = activeId ? t(`mastering.presets.${activeId}.name`) : null;

  // Staged progress (S8): what the user is waiting on right now.
  const stage = previewStage({
    warming: preview.warming,
    statuses,
    presetMasters,
    trialLoading: player.loading,
  });
  const stageIndex = stage.stage === "idle" ? -1 : PREVIEW_STAGES.indexOf(stage.stage);
  const stageLabel =
    stage.stage === "rendering" && stage.presetId
      ? t("preview.stage.rendering", {
          name: t(`mastering.presets.${stage.presetId}.name`),
          percent: stage.percent ?? 0,
        })
      : t(`preview.stage.${stage.stage}`);

  // Actionable errors (S8): the warm-up first, then the 30 s slice.
  const failure: { kind: PreviewErrorKind; source: PreviewErrorSource } | null = preview.error
    ? { kind: preview.errorKind ?? "generic", source: "warm" }
    : player.error
      ? { kind: player.errorKind ?? "generic", source: "window" }
      : null;
  const actions = failure ? previewErrorActions(failure.kind, failure.source, maxStart > 0) : [];
  const retry = () => (failure?.source === "warm" ? void warm() : player.retry());
  const tryAnotherWindow = () => {
    setDraft(null);
    setWindowStart(nextWindowStart(preview.windowStart, maxStart, PREVIEW_SECONDS));
  };

  // A track still being analyzed gets its warm-up retried on its own.
  const analyzingRetries = useRef(0);
  const warmErrorKind = preview.error ? preview.errorKind : null;
  useEffect(() => {
    if (warmErrorKind !== "analyzing") {
      if (!preview.warming) analyzingRetries.current = 0;
      return;
    }
    if (analyzingRetries.current >= MAX_ANALYZING_RETRIES) return;
    const timer = setTimeout(() => {
      analyzingRetries.current += 1;
      void warm();
    }, ANALYZING_RETRY_MS);
    return () => clearTimeout(timer);
  }, [warmErrorKind, preview.warming, warm]);

  return (
    <motion.section
      aria-labelledby={titleId}
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
      className="w-full rounded-3xl border border-dashed p-4 shadow-lg backdrop-blur-2xl sm:p-5"
      style={{ background: "var(--bg-glass-elevated)", borderColor: "var(--accent-primary)" }}
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id={titleId} className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
            <FlaskConical size={16} aria-hidden="true" className="text-[var(--accent-primary)]" />
            {t("preview.title")}
          </h2>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">{t("preview.subtitle")}</p>
        </div>
        <button
          type="button"
          onClick={() => void warm()}
          disabled={preview.warming}
          className={chip}
          style={chipStyle(true)}
        >
          {preview.warming ? t("preview.preparing") : t("preview.prepare")}
        </button>
      </header>

      {/* Staged progress (S8): one line for the current stage, one step bar. */}
      {stage.stage !== "idle" && (
        <div
          role="status"
          aria-live="polite"
          className="mt-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] p-3"
        >
          <div className="flex items-center gap-2 text-xs font-medium text-[var(--text-primary)]">
            {stage.stage === "ready" ? (
              <Check size={14} aria-hidden="true" className="shrink-0 text-[var(--accent-primary)]" />
            ) : (
              <Loader2 size={14} aria-hidden="true" className="shrink-0 animate-spin text-[var(--accent-primary)]" />
            )}
            <AnimatePresence mode="wait" initial={false}>
              <motion.span
                key={stage.stage}
                initial={{ opacity: 0, y: 3 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -3 }}
                transition={{ duration: 0.15 }}
                className="min-w-0"
              >
                {stageLabel}
              </motion.span>
            </AnimatePresence>
            {stage.total > 0 && (
              <span className="ml-auto shrink-0 tabular-nums text-[var(--text-secondary)]">
                {t("preview.stage.count", { ready: stage.ready, total: stage.total })}
              </span>
            )}
          </div>
          <ol aria-hidden="true" className="mt-2 grid grid-cols-5 gap-1">
            {PREVIEW_STAGES.map((step, index) => (
              <li key={step} className="h-1 overflow-hidden rounded-full bg-[var(--bg-base)]">
                <motion.span
                  className="block h-full rounded-full bg-[var(--accent-primary)]"
                  initial={false}
                  animate={{
                    width:
                      index < stageIndex
                        ? "100%"
                        : index === stageIndex
                          ? step === "rendering"
                            ? `${stage.percent ?? 0}%`
                            : "100%"
                          : "0%",
                  }}
                  transition={{ duration: 0.3 }}
                />
              </li>
            ))}
          </ol>
          {showsWaitEstimate(stage.stage) && (
            <p className="mt-2 text-[11px] leading-snug text-[var(--text-secondary)]">
              {t("preview.stage.estimate")}
            </p>
          )}
        </div>
      )}

      {/* Player bar: always says it is a 30 s trial (S6). */}
      <div className="mt-4 flex flex-wrap items-center gap-2 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5">
        <span className="shrink-0 whitespace-nowrap rounded-full bg-[var(--accent-primary)] px-2.5 py-1 text-xs font-bold text-[var(--text-on-accent)]">
          {t("preview.badge", { range: playedRange })}
        </span>
        <button
          type="button"
          onClick={player.error ? player.retry : player.toggle}
          disabled={player.loading}
          aria-label={player.playing ? t("preview.pause") : t("preview.play")}
          className="flex size-11 shrink-0 items-center justify-center rounded-full bg-[var(--accent-primary)] text-[var(--text-on-accent)] transition-opacity disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--text-primary)] sm:size-8"
        >
          {player.playing ? <Pause size={14} aria-hidden="true" /> : <Play size={14} aria-hidden="true" />}
        </button>
        <span className="text-xs tabular-nums text-[var(--text-secondary)]">
          {player.loading ? t("preview.loading") : `${clock(player.position)} / ${clock(player.duration ?? PREVIEW_SECONDS)}`}
        </span>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            aria-pressed={audible === ORIGINAL_KEY}
            onClick={() => setHearOriginal(true)}
            className={chip}
            style={chipStyle(audible === ORIGINAL_KEY)}
          >
            {t("preview.sourceOriginal")}
          </button>
          <button
            type="button"
            aria-pressed={audible !== ORIGINAL_KEY}
            disabled={!activeReady}
            onClick={() => setHearOriginal(false)}
            className={chip}
            style={chipStyle(audible !== ORIGINAL_KEY)}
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
          onClick={preview.restorePrevious}
          disabled={previousId === null}
          className={`${chip} flex items-center gap-1.5`}
          style={chipStyle(false)}
        >
          <RotateCcw size={12} aria-hidden="true" />
          {t("preview.restorePrevious")}
        </button>
      </div>

      {/* Full track (S10): the validated preset on the whole song, then its download. */}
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
        {failure && (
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
                <span className="block font-semibold">
                  {t(failure.source === "warm" ? "preview.errors.warmTitle" : "preview.errors.windowTitle")}
                </span>
                <span className="block text-[var(--text-secondary)]">{t(`preview.errors.${failure.kind}`)}</span>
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
                <button type="button" onClick={retry} className={chip} style={chipStyle(true)}>
                  {t("preview.retry")}
                </button>
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>

      {/* The 8 presets: ready ones play while the rest render (S5); two
          columns on narrow screens. */}
      <div role="list" aria-label={t("preview.grid")} className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
        {PRESET_IDS.map((id) => (
          <div role="listitem" key={id}>
            <PreviewPresetCard
              presetId={id}
              status={statuses[id] ?? "idle"}
              progress={presetMasters[id]?.progress ?? 0}
              active={id === activeId}
              favorite={preview.favorites.includes(id)}
              onSelect={() => {
                setHearOriginal(false);
                preview.select(id);
              }}
              onToggleFavorite={() => preview.toggleFavorite(id)}
              onRetry={() => void warm([id])}
            />
          </div>
        ))}
      </div>
    </motion.section>
  );
}
