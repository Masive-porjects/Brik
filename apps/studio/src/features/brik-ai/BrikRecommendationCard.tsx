"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Circle,
  Layers,
  Loader2,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  X,
  Headphones,
} from "lucide-react";
import { useTranslation } from "@/i18n/useTranslation";
import { BRIK_GENRES, type BrikGenreChoice, type BrikRecommendationRecord } from "./api";
import type { BrikPhase } from "./useBrikRecommendation";

export interface BrikRecommendationCardProps {
  record: BrikRecommendationRecord | null;
  phase: BrikPhase;
  progress: number;
  error: string | null;
  onApprove: () => void;
  onAdjust: () => void;
  onDiscard: () => void;
  onRefresh: () => void;
  onCompare: () => void;
  /** "Masterizar igual": master a mix-first proposal without the mix (IA1). */
  onMasterAnyway?: () => void;
  /** The genre picker (IA3): recalculates the proposal for that genre. */
  onGenreChange?: (genre: BrikGenreChoice) => void;
  /** The user chose "Masterizar igual" for this run. */
  mixSkipped?: boolean;
  onClose: () => void;
}

const RUNNING: BrikPhase[] = ["splitting", "mixing", "mastering"];

type StepState = "pending" | "active" | "done";
const PLAN = ["split", "mix", "master"] as const;

/** Where the mix-first plan is (Bloque 5B, IA1). */
function planState(
  phase: BrikPhase,
  stemsReady: boolean,
  finished: boolean,
  mixSkipped: boolean,
): StepState[] {
  if (mixSkipped) {
    const master: StepState = phase === "mastering" ? "active" : phase === "done" ? "done" : "pending";
    return ["pending", "pending", master];
  }
  if (finished) return ["done", "done", "done"];
  const split: StepState = stemsReady ? "done" : "pending";
  switch (phase) {
    case "splitting":
      return ["active", "pending", "pending"];
    case "mixing":
      return ["done", "active", "pending"];
    case "mastering":
      return ["done", "done", "active"];
    default:
      return [split, "pending", "pending"];
  }
}

function useNumber() {
  const { locale } = useTranslation();
  return (value: number | null | undefined, digits = 1): string =>
    value === null || value === undefined || !Number.isFinite(value)
      ? "—"
      : value.toLocaleString(locale === "en" ? "en-US" : "es-419", {
          maximumFractionDigits: digits,
          minimumFractionDigits: 0,
        });
}

/** "Brik IA recomienda": the proposal, why, and the user's three choices. */
export default function BrikRecommendationCard({
  record,
  phase,
  progress,
  error,
  onApprove,
  onAdjust,
  onDiscard,
  onRefresh,
  onCompare,
  onClose,
  onMasterAnyway,
  onGenreChange,
  mixSkipped = false,
}: BrikRecommendationCardProps) {
  const { t } = useTranslation();
  // Mobile bottom sheet: half height until the user expands it.
  const [expanded, setExpanded] = useState(false);
  const num = useNumber();
  const rec = record?.recommendation ?? null;
  const running = RUNNING.includes(phase);
  const decision = record?.decision ?? "pending";
  // A failed approval can be tried again: it was approved but has no result.
  const canDecide =
    decision === "pending" || (phase === "error" && decision === "approved" && !record?.result);

  const runningLabel =
    phase === "splitting"
      ? t("brik.phaseSplitting")
      : phase === "mixing"
        ? t("brik.phaseMixing", { progress: Math.round(progress) })
        : t("brik.phaseMastering");

  return (
    <motion.aside
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: 12 }}
      transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
      role="dialog"
      aria-labelledby="brik-card-title"
      data-testid="brik-card"
      data-expanded={expanded}
      className={`pointer-events-auto flex w-full flex-col overflow-hidden rounded-t-2xl border backdrop-blur-2xl md:h-full md:max-h-none md:rounded-2xl ${
        expanded ? "max-h-[88dvh]" : "max-h-[55dvh]"
      }`}
      style={{
        background: "var(--bg-glass-elevated)",
        borderColor: "var(--border-strong)",
        boxShadow: "var(--shadow-card)",
      }}
    >
      <header className="relative flex shrink-0 items-start justify-between gap-2 border-b border-[var(--border-subtle)] px-4 pb-3 pt-4 md:pt-3">
        <span aria-hidden className="absolute left-1/2 top-1.5 h-1 w-10 -translate-x-1/2 rounded-full bg-[var(--border-strong)] md:hidden" />
        <div className="flex min-w-0 items-center gap-2">
          <span className="flex size-7 items-center justify-center rounded-lg bg-[var(--accent-primary)]/15 text-[var(--accent-primary)]">
            <Sparkles size={15} />
          </span>
          <h2 id="brik-card-title" className="text-sm font-semibold leading-snug text-[var(--text-primary)]">
            {t("brik.title")}
          </h2>
        </div>
        <div className="flex shrink-0 items-center gap-1">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          aria-label={expanded ? t("brik.sheetCollapse") : t("brik.sheetExpand")}
          className="rounded-full p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)] md:hidden"
        >
          {expanded ? <ChevronDown size={15} /> : <ChevronUp size={15} />}
        </button>
        <button
          type="button"
          onClick={onClose}
          aria-label={t("common.close", "Cerrar")}
          className="rounded-full p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
        >
          <X size={15} />
        </button>
        </div>
      </header>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain px-4 py-3 text-xs leading-relaxed break-words">
        {phase === "loading" && (
          <p className="flex items-center gap-2 text-[var(--text-secondary)]" role="status">
            <Loader2 size={14} className="animate-spin" />
            {t("brik.loading")}
          </p>
        )}

        {!rec && phase !== "loading" && (
          <p className="text-[var(--text-secondary)]">{t("brik.empty")}</p>
        )}

        {rec && (
          <>
            {rec.mix && (
              <section
                aria-labelledby="brik-mixfirst-title"
                data-testid="brik-mix-first"
                className="space-y-2 rounded-xl border border-[var(--accent-primary)]/30 bg-[var(--accent-primary)]/10 px-3 py-2.5"
              >
                <h3 id="brik-mixfirst-title" className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--text-primary)]">
                  <Layers size={14} className="shrink-0 text-[var(--accent-primary)]" />
                  {t("brik.mixFirstTitle")}
                </h3>
                {rec.mix_reason && <p className="text-[var(--text-secondary)]">{rec.mix_reason}</p>}
                <ol className="space-y-1" aria-label={t("brik.planLabel")}>
                  {planState(
                    phase,
                    rec.mix.stems_ready,
                    Boolean(record?.result) && record?.result?.source === "mix",
                    mixSkipped,
                  ).map(
                    (state, i) => (
                      <li
                        key={PLAN[i]}
                        data-testid="brik-step"
                        data-step={PLAN[i]}
                        data-state={state}
                        className={`flex items-center gap-2 ${
                          state === "active" ? "text-[var(--text-primary)] font-semibold" : "text-[var(--text-secondary)]"
                        }`}
                      >
                        {state === "done" ? (
                          <CheckCircle2 size={13} className="shrink-0 text-[var(--accent-success)]" />
                        ) : state === "active" ? (
                          <Loader2 size={13} className="shrink-0 animate-spin text-[var(--accent-primary)]" />
                        ) : (
                          <Circle size={13} className="shrink-0 text-[var(--text-muted)]" />
                        )}
                        <span>
                          {i + 1}. {t(`brik.plan.${PLAN[i]}`)}
                          {state === "active" && PLAN[i] === "mix" ? ` · ${Math.round(progress)} %` : ""}
                        </span>
                      </li>
                    ),
                  )}
                </ol>
              </section>
            )}

            <p className="text-sm text-[var(--text-primary)]" data-testid="brik-summary">
              {rec.summary}
            </p>

            <label className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-secondary)]">
              <span>{t("brik.genreLabel")}</span>
              <select
                aria-label={t("brik.genreLabel")}
                value={rec.input.genre_source === "user" ? rec.input.genre : "auto"}
                // Not while a proposal is loading: two recalculations would race.
                disabled={running || phase === "loading" || !onGenreChange}
                onChange={(e) => onGenreChange?.(e.target.value as BrikGenreChoice)}
                className="min-w-0 flex-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-elevated)] px-2 py-1 text-[11px] text-[var(--text-primary)] disabled:opacity-50"
              >
                <option value="auto">
                  {rec.input.genre_confident === false
                    ? t("brik.genreUnsure")
                    : t("brik.genreAuto", { genre: t(`brik.genres.${rec.input.detected_genre ?? rec.input.genre}`) })}
                </option>
                {BRIK_GENRES.map((g) => (
                  <option key={g} value={g}>
                    {t(`brik.genres.${g}`)}
                  </option>
                ))}
              </select>
            </label>

            {rec.warnings.length > 0 && (
              <ul className="space-y-1.5" aria-label={t("brik.warnings")}>
                {rec.warnings.map((w) => (
                  <li
                    key={w.code}
                    className="flex gap-2 rounded-xl border border-[var(--accent-warning)]/25 bg-[var(--accent-warning)]/10 px-3 py-2 text-[var(--text-primary)]"
                  >
                    <AlertTriangle size={13} className="mt-0.5 shrink-0 text-[var(--accent-warning)]" />
                    <span>{w.message}</span>
                  </li>
                ))}
              </ul>
            )}

            {rec.mix && (
              <section aria-labelledby="brik-mix-title" className="space-y-1.5">
                <h3
                  id="brik-mix-title"
                  className="text-[11px] font-bold uppercase tracking-wider text-[var(--accent-primary)]"
                >
                  {t("brik.mixTitle")}
                </h3>
                <ul className="space-y-1 text-[var(--text-secondary)]">
                  <li>{rec.mix.auto_balance_explanation}</li>
                  {rec.mix.stem_trims.map((trim) => (
                    <li key={trim.stem}>{trim.explanation}</li>
                  ))}
                </ul>
              </section>
            )}

            <section aria-labelledby="brik-master-title" className="space-y-1.5">
              <h3
                id="brik-master-title"
                className="text-[11px] font-bold uppercase tracking-wider text-[var(--accent-primary)]"
              >
                {t("brik.masterTitle", {
                  preset: rec.master.preset_name,
                  lufs: num(rec.master.target_lufs_db),
                })}
              </h3>
              <ul className="space-y-1 text-[var(--text-secondary)]">
                <li>{rec.master.preset_explanation}</li>
                <li>{rec.master.target_explanation}</li>
                {rec.master.adjustments.map((a) => (
                  <li key={a.param}>{a.explanation}</li>
                ))}
                {rec.master.notes.map((n) => (
                  <li key={n.code} className="text-[var(--text-muted)]">
                    {n.explanation}
                  </li>
                ))}
              </ul>
            </section>

            <p className="text-[11px] text-[var(--text-muted)]" data-testid="brik-input">
              {t("brik.measured", {
                lufs: num(rec.input.integrated_lufs),
                peak: num(rec.input.true_peak_db),
                crest: num(rec.input.crest_factor_db),
                bpm: num(rec.input.tempo_bpm, 0),
              })}
            </p>

            {record?.result && (
              <div
                className="flex items-start gap-2 rounded-xl border border-[var(--accent-success)]/25 bg-[var(--accent-success)]/10 px-3 py-2 text-[var(--text-primary)]"
                data-testid="brik-result"
              >
                <CheckCircle2 size={14} className="mt-0.5 shrink-0" />
                <span>
                  {t("brik.resultLine", {
                    preset: rec.master.preset_name,
                    lufs: num(record.result.integrated_lufs),
                    peak: num(record.result.true_peak_db),
                  })}
                </span>
              </div>
            )}

            {decision !== "pending" && !running && (
              <p className="text-[11px] font-semibold text-[var(--text-secondary)]" data-testid="brik-decision">
                {t(`brik.decision.${decision}`)}
              </p>
            )}
          </>
        )}

        {running && (
          <p className="flex items-center gap-2 text-[var(--text-primary)]" role="status" data-testid="brik-progress">
            <Loader2 size={14} className="animate-spin" />
            {runningLabel}
          </p>
        )}

        {error && (
          <p role="alert" className="rounded-xl border border-[var(--accent-error)]/25 bg-[var(--accent-error)]/10 px-3 py-2 text-[var(--text-primary)]">
            {t("brik.error")}
          </p>
        )}
      </div>

      <footer className="shrink-0 space-y-2 border-t border-[var(--border-subtle)] px-4 py-3">
        {rec && canDecide && !running && (
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={onApprove}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-3 py-2 text-xs font-bold text-white transition-colors hover:bg-[var(--accent-hover)]"
            >
              <CheckCircle2 size={14} />
              {t("brik.approve")}
            </button>
            <button
              type="button"
              onClick={onAdjust}
              className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-[var(--border-strong)] px-3 py-2 text-xs font-semibold text-[var(--text-primary)] transition-colors hover:bg-[var(--surface-hover)]"
            >
              <SlidersHorizontal size={14} />
              {t("brik.adjust")}
            </button>
            <button
              type="button"
              onClick={onDiscard}
              className="inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium text-[var(--text-secondary)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
            >
              <X size={14} />
              {t("brik.discard")}
            </button>
          </div>
        )}

        {rec?.mix && canDecide && !running && onMasterAnyway && (
          <div className="space-y-1">
            <button
              type="button"
              onClick={onMasterAnyway}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl px-3 py-1.5 text-[11px] font-medium text-[var(--text-secondary)] underline-offset-2 transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)] hover:underline"
            >
              {t("brik.masterAnyway")}
            </button>
            <p className="flex gap-1.5 text-[10px] text-[var(--accent-warning)]">
              <AlertTriangle size={11} className="mt-0.5 shrink-0" />
              <span>{t("brik.masterAnywayWarning")}</span>
            </p>
          </div>
        )}

        {record?.result && !running && (
          <button
            type="button"
            onClick={onCompare}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-3 py-2 text-xs font-bold text-white transition-colors hover:bg-[var(--accent-hover)]"
          >
            <Headphones size={14} />
            {t("brik.compare")}
          </button>
        )}

        {((rec && (decision === "discarded" || phase === "error")) || (!rec && phase !== "loading")) && (
          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-[var(--border-strong)] px-3 py-2 text-xs font-semibold text-[var(--text-primary)] transition-colors hover:bg-[var(--surface-hover)]"
          >
            <RotateCcw size={14} />
            {t("brik.refresh")}
          </button>
        )}

        <p className="text-[10px] text-[var(--text-muted)]">
          {t("brik.neverWithoutApproval")}
        </p>
      </footer>
    </motion.aside>
  );
}
