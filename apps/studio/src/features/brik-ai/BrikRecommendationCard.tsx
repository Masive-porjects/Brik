"use client";

import { motion } from "framer-motion";
import {
  AlertTriangle,
  CheckCircle2,
  Loader2,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  X,
  Headphones,
} from "lucide-react";
import { useTranslation } from "@/i18n/useTranslation";
import type { BrikRecommendationRecord } from "./api";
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
  onClose: () => void;
}

const RUNNING: BrikPhase[] = ["splitting", "mixing", "mastering"];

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
}: BrikRecommendationCardProps) {
  const { t } = useTranslation();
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
      className="pointer-events-auto flex max-h-[calc(100vh-16rem)] w-full flex-col overflow-hidden rounded-2xl border backdrop-blur-2xl"
      style={{
        background: "var(--bg-glass-elevated)",
        borderColor: "var(--border-strong)",
        boxShadow: "var(--shadow-card)",
      }}
    >
      <header className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="flex size-7 items-center justify-center rounded-lg bg-[var(--accent-primary)]/15 text-[var(--accent-primary)]">
            <Sparkles size={15} />
          </span>
          <h2 id="brik-card-title" className="text-sm font-semibold text-[var(--text-primary)]">
            {t("brik.title")}
          </h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label={t("common.close", "Cerrar")}
          className="rounded-full p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
        >
          <X size={15} />
        </button>
      </header>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3 text-xs leading-relaxed">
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
            <p className="text-sm text-[var(--text-primary)]" data-testid="brik-summary">
              {rec.summary}
            </p>

            {rec.warnings.length > 0 && (
              <ul className="space-y-1.5" aria-label={t("brik.warnings")}>
                {rec.warnings.map((w) => (
                  <li
                    key={w.code}
                    className="flex gap-2 rounded-xl border border-amber-400/25 bg-amber-400/10 px-3 py-2 text-amber-200"
                  >
                    <AlertTriangle size={13} className="mt-0.5 shrink-0" />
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
                className="flex items-start gap-2 rounded-xl border border-emerald-400/25 bg-emerald-400/10 px-3 py-2 text-emerald-200"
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
          <p role="alert" className="rounded-xl border border-red-400/25 bg-red-400/10 px-3 py-2 text-red-200">
            {t("brik.error")}
          </p>
        )}
      </div>

      <footer className="space-y-2 border-t border-[var(--border-subtle)] px-4 py-3">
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
