"use client";

import { motion } from "framer-motion";
import { CheckCircle2, Download, Headphones, Loader2 } from "lucide-react";

import { useTranslation } from "@/i18n/useTranslation";

import { formatDb } from "./types";
import { PremiumLock } from "@/presentation/components/ui/PremiumLock";

/**
 * Mastering is one synchronous request: there is no real percentage to show,
 * so the bar is indeterminate.
 */
export function AlbumProcessingBar({ trackCount }: { trackCount: number }) {
  const { t } = useTranslation();
  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0 }}
      className="space-y-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-3 backdrop-blur-2xl"
    >
      <div
        role="progressbar"
        aria-label={t("album.processing")}
        aria-busy="true"
        className="relative h-1.5 w-full overflow-hidden rounded-full bg-[var(--border-subtle)]"
      >
        <motion.div
          className="absolute inset-y-0 w-1/3 rounded-full bg-[var(--accent-primary)]"
          initial={{ x: "-100%" }}
          animate={{ x: "300%" }}
          transition={{ duration: 1.4, repeat: Infinity, ease: "easeInOut" }}
        />
      </div>
      <p className="text-xs text-[var(--text-secondary)]">{t("album.processingHint", { count: trackCount })}</p>
    </motion.div>
  );
}

interface AlbumDoneCardProps {
  trackCount: number;
  targetLufs: number | null;
  lraMedian: number | null;
  /** Admins only (S2): a common user listens in the app and sees the download locked. */
  canDownload: boolean;
  zipping: boolean;
  onDownloadZip: () => void;
}

export function AlbumDoneCard({
  trackCount,
  targetLufs,
  lraMedian,
  canDownload,
  zipping,
  onDownloadZip,
}: AlbumDoneCardProps) {
  const { t } = useTranslation();
  return (
    <motion.section
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0 }}
      className="flex flex-col gap-3 rounded-xl border border-[var(--accent-primary)]/30 bg-[var(--bg-glass-elevated)] p-3 backdrop-blur-2xl sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="min-w-0">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
          <CheckCircle2 size={18} className="text-[var(--accent-primary)]" aria-hidden="true" />
          {t("album.doneTitle")}
        </h3>
        <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
          {t("album.doneSummary", {
            count: trackCount,
            target: formatDb(targetLufs),
            lra: formatDb(lraMedian),
          })}
        </p>
        <p className="mt-1 flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
          <Headphones size={12} aria-hidden="true" />
          {t("album.listenHint")}
        </p>
      </div>
      <PremiumLock locked={!canDownload}>
        <button
          type="button"
          onClick={onDownloadZip}
          disabled={zipping}
          aria-label={t("album.downloadZip")}
          className="flex shrink-0 items-center justify-center gap-2 rounded-lg bg-[var(--accent-primary)] px-4 py-2 text-sm font-semibold text-[var(--bg-base)] transition-all hover:brightness-110 disabled:opacity-60"
        >
          {zipping ? (
            <Loader2 size={16} className="animate-spin" aria-hidden="true" />
          ) : (
            <Download size={16} aria-hidden="true" />
          )}
          {zipping ? t("album.preparingZip") : t("album.downloadZip")}
        </button>
      </PremiumLock>
    </motion.section>
  );
}
