"use client";

import { useCallback, useEffect, useId, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { AlertCircle, FlaskConical, Pause, Play, RotateCcw } from "lucide-react";

import { useTranslation } from "@/i18n";
import { DEFAULT_PARAMS, type MasteringParameters, type SessionData } from "@/lib/api";
import { PRESETS } from "@/presentation/components/ModulePanel";
import PreviewPresetCard from "./PreviewPresetCard";
import { PREVIEW_SECONDS } from "./previewApi";
import { ORIGINAL_KEY, previewGains } from "./previewGains";
import { usePresetPreview } from "./usePresetPreview";
import { usePreviewPlayer } from "./usePreviewPlayer";

export interface PresetPreviewPanelProps {
  sessionId: string;
  /** Length of the whole track, in seconds. */
  durationSeconds: number;
  /** Integrated LUFS of the original, for the loudness match. */
  originalLufs: number | null;
  /** The parameters `/process` would get for a preset (workflow `presetParamsFor`). */
  presetParamsFor: (presetParams: MasteringParameters) => MasteringParameters;
  /** Re-reads the session, for the per-preset render status. */
  studio: { read(): Promise<SessionData> };
}

const PRESET_IDS = PRESETS.map((preset) => preset.id);
/** The window is committed (and its slices refetched) once the slider rests. */
const WINDOW_COMMIT_MS = 300;

function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

function range(start: number, length: number, trackSeconds: number): string {
  return `${clock(start)} – ${clock(Math.min(start + length, trackSeconds))}`;
}

const chip =
  "rounded-full border px-3 py-1.5 text-xs font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-primary)]";

function chipStyle(on: boolean) {
  return {
    borderColor: on ? "var(--accent-primary)" : "var(--border-subtle)",
    color: on ? "var(--accent-primary)" : "var(--text-primary)",
    background: on ? "var(--bg-base)" : "transparent",
  };
}

/**
 * 30 s preset trial (preview-30s S1, S3, S5, S6, S7): pick a 30 s window,
 * prepare the 8 presets (favorites first), play any ready one against the
 * original with loudness matching, and go back to the previous trial.
 * Never touches the full master or its download.
 */
export default function PresetPreviewPanel({
  sessionId,
  durationSeconds,
  originalLufs,
  presetParamsFor,
  studio,
}: PresetPreviewPanelProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const buildParams = useCallback(
    (presetId: string) =>
      presetParamsFor(PRESETS.find((preset) => preset.id === presetId)?.params ?? DEFAULT_PARAMS),
    [presetParamsFor],
  );
  const readSession = useCallback(() => studio.read(), [studio]);
  const preview = usePresetPreview({
    sessionId,
    enabled: true,
    presetIds: PRESET_IDS,
    buildParams,
    readSession,
  });
  const { statuses, presetMasters, activeId, previousId, setWindowStart } = preview;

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
    sessionId,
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
          onClick={() => void preview.warm()}
          disabled={preview.warming}
          className={chip}
          style={chipStyle(true)}
        >
          {preview.warming ? t("preview.preparing") : t("preview.prepare")}
        </button>
      </header>

      {/* Player bar: always says it is a 30 s trial (S6). */}
      <div className="mt-4 flex flex-wrap items-center gap-2 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5">
        <span className="rounded-full bg-[var(--accent-primary)] px-2.5 py-1 text-xs font-bold text-[var(--text-on-accent)]">
          {t("preview.badge", { range: playedRange })}
        </span>
        <button
          type="button"
          onClick={player.toggle}
          disabled={player.loading || Boolean(player.error)}
          aria-label={player.playing ? t("preview.pause") : t("preview.play")}
          className="flex size-8 items-center justify-center rounded-full bg-[var(--accent-primary)] text-[var(--text-on-accent)] transition-opacity disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--text-primary)]"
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
          className="mt-2 w-full accent-[var(--accent-primary)]"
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

      <AnimatePresence>
        {(preview.error || player.error) && (
          <motion.div
            role="alert"
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            className="mt-3 flex items-center justify-between gap-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] p-3 text-xs text-[var(--text-primary)]"
          >
            <span className="flex items-center gap-2">
              <AlertCircle size={14} aria-hidden="true" style={{ color: "var(--accent-error)" }} />
              {preview.error
                ? t("preview.warmError", { message: preview.error })
                : t("preview.playerError", { message: player.error ?? "" })}
            </span>
            <button
              type="button"
              onClick={() => (preview.error ? void preview.warm() : player.retry())}
              className={chip}
              style={chipStyle(true)}
            >
              {t("preview.retry")}
            </button>
          </motion.div>
        )}
      </AnimatePresence>

      {/* The 8 presets: ready ones play while the rest render (S5). */}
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
            />
          </div>
        ))}
      </div>
    </motion.section>
  );
}
