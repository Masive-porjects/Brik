"use client";

import { useId } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { AlertCircle, Check, Download, Loader2, Music } from "lucide-react";

import { useTranslation } from "@/i18n";
import { previewErrorActions } from "./previewErrors";
import type { FullTrackDownload } from "./useFullTrackDownload";

export interface FullTrackActionsProps {
  /** The active preview preset when its full master is ready, else null. */
  presetId: string | null;
  presetName: string | null;
  /** Preset whose full master is the session's master right now. */
  appliedId: string | null;
  /** The session's full master is being applied or rendered. */
  busy: boolean;
  /** Downloads are for admins only (role gating S3). */
  canDownload: boolean;
  onUse: (presetId: string) => void;
  delivery: FullTrackDownload;
}

const button =
  "flex min-h-11 items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold transition-opacity disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--text-primary)] sm:min-h-0";

/**
 * The full track (preview-30s S6, S8, S10): apply the validated preset to
 * the whole song, then download that full master. Its labels always say
 * "full master", never "30 s", so the two are never confused.
 */
export default function FullTrackActions({
  presetId,
  presetName,
  appliedId,
  busy,
  canDownload,
  onUse,
  delivery,
}: FullTrackActionsProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const applied = presetId !== null && appliedId === presetId && !busy;
  const stage = presetId !== null && delivery.presetId === presetId ? delivery.stage : "idle";
  const kind = delivery.errorKind ?? "generic";
  const canRetry = previewErrorActions(kind, "warm", false).includes("retry");

  const message = busy
    ? t("preview.full.rendering")
    : applied
      ? t("preview.full.ready", { name: presetName ?? "" })
      : presetName
        ? t("preview.full.hint", { name: presetName })
        : t("preview.full.pickPreset");

  return (
    <section
      aria-labelledby={titleId}
      className="mt-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={titleId} className="flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
          <Music size={14} aria-hidden="true" className="text-[var(--accent-primary)]" />
          {t("preview.full.title")}
        </h3>
        {applied && (
          <span className="whitespace-nowrap rounded-full border border-[var(--accent-primary)] px-2.5 py-1 text-xs font-bold text-[var(--text-primary)]">
            {t("preview.full.badge")}
          </span>
        )}
      </div>

      <AnimatePresence mode="wait" initial={false}>
        <motion.p
          key={message}
          initial={{ opacity: 0, y: 3 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -3 }}
          transition={{ duration: 0.15 }}
          className="mt-1 flex items-center gap-1.5 text-xs text-[var(--text-secondary)]"
        >
          {busy && <Loader2 size={12} aria-hidden="true" className="shrink-0 animate-spin text-[var(--accent-primary)]" />}
          {message}
        </motion.p>
      </AnimatePresence>

      <div className="mt-2 flex flex-wrap items-center justify-end gap-1.5">
        {!applied && (
          <button
            type="button"
            onClick={() => presetId && onUse(presetId)}
            disabled={presetId === null || busy}
            className={button}
            style={{ background: "var(--accent-primary)", color: "var(--text-on-accent)" }}
          >
            {t("preview.full.generate")}
          </button>
        )}
        {applied && canDownload && presetId && (
          <button
            type="button"
            onClick={() => void delivery.download(presetId)}
            disabled={stage === "preparing"}
            className={button}
            style={{ background: "var(--accent-primary)", color: "var(--text-on-accent)" }}
          >
            {stage === "preparing" ? (
              <Loader2 size={12} aria-hidden="true" className="animate-spin" />
            ) : (
              <Download size={12} aria-hidden="true" />
            )}
            {t("preview.full.download")}
          </button>
        )}
      </div>

      {applied && !canDownload && (
        <p className="mt-2 text-[11px] leading-snug text-[var(--text-secondary)]">
          {t("preview.full.downloadAdminOnly")}
        </p>
      )}

      {/* Staged delivery (S8): asking for the file, then the browser has it. */}
      <div aria-live="polite" className="mt-2 text-xs text-[var(--text-primary)]">
        {(stage === "preparing" || stage === "started") && (
          <motion.p
            key={stage}
            initial={{ opacity: 0, y: 3 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.15 }}
            className="flex items-center gap-2"
          >
            {stage === "preparing" ? (
              <Loader2 size={14} aria-hidden="true" className="shrink-0 animate-spin text-[var(--accent-primary)]" />
            ) : (
              <Check size={14} aria-hidden="true" className="shrink-0 text-[var(--accent-primary)]" />
            )}
            {t(stage === "preparing" ? "preview.full.stage.preparing" : "preview.full.stage.started")}
          </motion.p>
        )}
      </div>

      <AnimatePresence>
        {stage === "error" && (
          <motion.div
            role="alert"
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            className="mt-2 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 text-xs text-[var(--text-primary)]"
          >
            <p className="flex items-start gap-2">
              <AlertCircle size={14} aria-hidden="true" className="mt-0.5 shrink-0" style={{ color: "var(--accent-error)" }} />
              <span>
                <span className="block font-semibold">{t("preview.full.errorTitle")}</span>
                <span className="block text-[var(--text-secondary)]">{t(`preview.errors.${kind}`)}</span>
              </span>
            </p>
            {canRetry && presetId && (
              <div className="mt-2 flex justify-end">
                <button
                  type="button"
                  onClick={() => void delivery.download(presetId)}
                  className={button}
                  style={{ border: "1px solid var(--accent-primary)", color: "var(--accent-primary)" }}
                >
                  {t("preview.retry")}
                </button>
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </section>
  );
}
