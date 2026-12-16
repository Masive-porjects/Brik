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
import type { BrikCreateBody, BrikDestination, BrikRecommendationRecord } from "./api";
import HeardPanel from "./HeardPanel";
import { buildChangeList, type ChangeItem } from "./changeList";
import { nextStep } from "./nextStep";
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
  /** "Corregir" in "Lo que escuché" (5C C1; the genre picker of 5B IA3 lives
   *  there): recalculates the proposal from what the user confirmed. */
  onCorrect?: (body: BrikCreateBody) => void;
  /** "Es correcto" in "Lo que escuché" (5C C1). */
  onConfirmHeard?: () => void;
  /** "Deshacer" (5C C2): back to the project's version before the plan. */
  onUndo?: () => void;
  /** The suggested next step "Descargar master" (5C C4). */
  onDownload?: () => void;
  /** The last mix's report, for the per-track changes (5C C3). */
  mixAnalysis?: unknown;
  /** The user chose "Masterizar igual" for this run. */
  mixSkipped?: boolean;
  /** Bloque 6 Q3: the backend proposes targets by destination and a louder
   *  urban option (MASTER_GENRE_TARGETS); the card then offers them. */
  targetOptions?: boolean;
  onClose: () => void;
}

const DESTINATIONS: BrikDestination[] = ["streaming", "club", "cd"];
const URBAN = new Set(["hip_hop", "reggaeton"]);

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
  onCorrect,
  onConfirmHeard,
  onUndo,
  onDownload,
  mixAnalysis = null,
  mixSkipped = false,
  targetOptions = false,
}: BrikRecommendationCardProps) {
  const { t, locale } = useTranslation();
  // Mobile bottom sheet: half height until the user expands it.
  const [expanded, setExpanded] = useState(false);
  const num = useNumber();
  const rec = record?.recommendation ?? null;
  const running = RUNNING.includes(phase);
  const decision = record?.decision ?? "pending";
  const [louder, setLouder] = useState(false);
  // A failed approval can be tried again: it was approved but has no result.
  // "Lo que escuché" comes first (5C C1): the proposal waits for the user to
  // confirm or correct what Brik heard.
  const heardPending = Boolean(
    rec && decision === "pending" && !record?.result && !record?.heard_confirmed_at,
  );
  const canDecide =
    !heardPending &&
    (decision === "pending" || (phase === "error" && decision === "approved" && !record?.result));

  const finished = Boolean(record?.result);
  const mixPlan = Boolean(rec?.mix) && !mixSkipped;
  // Visible steps while the approved plan runs and after it (5C C2): a
  // master-only plan has one step, a mix-first plan three.
  const stepNames: readonly (typeof PLAN)[number][] = mixPlan ? PLAN : ["master"];
  const stepStates: StepState[] = mixPlan
    ? planState(phase, Boolean(rec?.mix?.stems_ready), finished && record?.result?.source === "mix", false)
    : [finished ? "done" : phase === "mastering" ? "active" : "pending"];
  const steps = (
    <ol className="space-y-1" aria-label={t("brik.planLabel")}>
      {stepStates.map((state, i) => (
        <li
          key={stepNames[i]}
          data-testid="brik-step"
          data-step={stepNames[i]}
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
            {mixPlan ? `${i + 1}. ` : ""}
            {t(`brik.plan.${stepNames[i]}`)}
            {state === "active" && stepNames[i] === "mix" ? ` · ${Math.round(progress)} %` : ""}
          </span>
        </li>
      ))}
    </ol>
  );
  const undone = Boolean(record?.undone_at);
  const signed = (v: number) => `${v > 0 ? "+" : ""}${num(v)}`;
  const hz = (v: number) => v.toLocaleString(locale === "en" ? "en-US" : "es-419");
  const changeText = (c: ChangeItem): string => {
    if (c.scope === "track" && c.key === "engineer") {
      return t("brik.changes.track.engineer", {
        stem: t(`brik.instruments.${c.stem}`),
        reason: c.params.reason,
      });
    }
    if (c.scope === "track") {
      return t(`brik.changes.track.${c.key}`, {
        stem: t(`brik.instruments.${c.stem}`),
        db: signed(c.params.db),
        hz: c.key === "eq" ? hz(c.params.hz) : "",
      });
    }
    switch (c.key) {
      case "loudness":
        return t("brik.changes.master.loudness", {
          target: num(c.params.target),
          reached: num(c.params.reached),
          peak: num(c.params.peak),
        });
      case "compression":
        return t("brik.changes.master.compression", { ratio: num(c.params.ratio) });
      case "brightness":
        return t("brik.changes.master.brightness", { db: signed(c.params.db), hz: hz(c.params.hz ?? 0) });
      default:
        return t(`brik.changes.master.${c.key}`, { db: signed(c.params.db) });
    }
  };
  // What the finished plan changed (C3) and ONE next step (C4), only while
  // its result is the project's current version.
  const shown = rec && record?.result && !undone && !running ? record.result : null;
  const changes = shown && rec ? buildChangeList(rec, shown, mixAnalysis) : [];
  const next = shown && rec ? nextStep(rec, shown) : null;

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
          <HeardPanel
            key={record?.id}
            input={rec.input}
            confirmed={!heardPending}
            editable={decision === "pending" && !running && phase !== "loading" && Boolean(onCorrect)}
            onConfirm={() => onConfirmHeard?.()}
            onCorrect={(body) => onCorrect?.(body)}
          />
        )}

        {rec && heardPending && (
          <p className="text-[11px] text-[var(--text-secondary)]" data-testid="brik-heard-hint">
            {t("brik.heard.hint")}
          </p>
        )}

        {rec && !heardPending && (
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
                {steps}
              </section>
            )}

            {!rec.mix && (running || finished) && (
              <section aria-label={t("brik.planLabel")} className="rounded-xl border border-[var(--border-subtle)] px-3 py-2">
                {steps}
              </section>
            )}

            <p className="text-sm text-[var(--text-primary)]" data-testid="brik-summary">
              {rec.summary}
            </p>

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
              {targetOptions && decision === "pending" && !running && onCorrect && (
                <div data-testid="brik-destination" className="space-y-1.5 pt-1">
                  <div role="group" aria-label={t("brik.destination.title")} className="flex gap-1">
                    {DESTINATIONS.map((d) => (
                      <button
                        key={d}
                        type="button"
                        aria-pressed={rec.master.destination === d}
                        onClick={() => onCorrect({ destination: d, louder })}
                        className={`rounded-full border px-2.5 py-0.5 text-[11px] transition-colors ${
                          rec.master.destination === d
                            ? "border-[var(--accent-primary)] text-[var(--accent-primary)]"
                            : "border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                        }`}
                      >
                        {t(`brik.destination.${d}`)}
                      </button>
                    ))}
                  </div>
                  {URBAN.has(rec.input.genre) && (
                    <label className="flex items-center gap-2 text-[11px] text-[var(--text-secondary)]">
                      <input
                        type="checkbox"
                        checked={louder}
                        onChange={(e) => {
                          setLouder(e.target.checked);
                          onCorrect({ destination: rec.master.destination, louder: e.target.checked });
                        }}
                      />
                      {t("brik.destination.louder")}
                    </label>
                  )}
                </div>
              )}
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

            {changes.length > 0 && (
              <section aria-labelledby="brik-changes-title" className="space-y-1.5" data-testid="brik-changes">
                <h3
                  id="brik-changes-title"
                  className="text-[11px] font-bold uppercase tracking-wider text-[var(--accent-primary)]"
                >
                  {t("brik.changes.title")}
                </h3>
                {changes.some((c) => c.scope === "track") && (
                  <>
                    <h4 className="text-[11px] font-semibold text-[var(--text-primary)]">{t("brik.changes.tracksTitle")}</h4>
                    <ul className="space-y-0.5 text-[var(--text-secondary)]">
                      {changes
                        .filter((c) => c.scope === "track")
                        .map((c, i) => (
                          <li key={`t${i}`}>{changeText(c)}</li>
                        ))}
                    </ul>
                  </>
                )}
                <h4 className="text-[11px] font-semibold text-[var(--text-primary)]">{t("brik.changes.masterTitle")}</h4>
                <ul className="space-y-0.5 text-[var(--text-secondary)]">
                  {changes
                    .filter((c) => c.scope === "master")
                    .map((c, i) => (
                      <li key={`m${i}`}>{changeText(c)}</li>
                    ))}
                </ul>
              </section>
            )}

            {next && (
              <div
                data-testid="brik-next-step"
                className="space-y-2 rounded-xl border border-[var(--accent-primary)]/30 bg-[var(--accent-primary)]/10 px-3 py-2.5"
              >
                <p className="text-[var(--text-primary)]">
                  <span className="font-semibold">{t("brik.next.title")} </span>
                  {next.key === "compare"
                    ? t("brik.next.compare", { gap: num(next.params.gap) })
                    : t(`brik.next.${next.key}`)}
                </p>
                {next.key === "download" && !onDownload ? (
                  <p data-testid="brik-download-locked" className="text-[var(--text-secondary)]">
                    {t("preview.full.downloadAdminOnly")}
                  </p>
                ) : (
                <button
                  type="button"
                  onClick={next.key === "download" ? onDownload : next.key === "compare" ? onCompare : onRefresh}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-3 py-1.5 text-xs font-bold text-[var(--text-on-accent)] transition-colors hover:bg-[var(--accent-hover)]"
                >
                  {t(`brik.next.${next.key}Action`)}
                </button>
                )}
              </div>
            )}

            {undone && (
              <p
                className="flex items-start gap-2 rounded-xl border border-[var(--border-subtle)] px-3 py-2 text-[var(--text-secondary)]"
                data-testid="brik-undone"
              >
                <RotateCcw size={14} className="mt-0.5 shrink-0" />
                <span>{t("brik.undone")}</span>
              </p>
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
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-3 py-2 text-xs font-bold text-[var(--text-on-accent)] transition-colors hover:bg-[var(--accent-hover)]"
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

        {record?.result && !running && !undone && onUndo && (
          <button
            type="button"
            onClick={onUndo}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-[var(--border-strong)] px-3 py-2 text-xs font-semibold text-[var(--text-primary)] transition-colors hover:bg-[var(--surface-hover)]"
          >
            <RotateCcw size={14} />
            {t("brik.undo")}
          </button>
        )}

        {record?.result && !running && !undone && next?.key !== "compare" && (
          <button
            type="button"
            onClick={onCompare}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-3 py-2 text-xs font-bold text-[var(--text-on-accent)] transition-colors hover:bg-[var(--accent-hover)]"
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
