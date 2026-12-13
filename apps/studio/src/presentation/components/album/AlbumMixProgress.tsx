"use client";

import { useMemo } from "react";
import { motion } from "framer-motion";

import { useTranslation } from "@/i18n/useTranslation";

import MixStatusStream from "../MixStatusStream";
import { MIX_STATUS_STAGES } from "../mixI18n";

interface AlbumMixProgressProps {
  /** The track being mixed right now. */
  name: string;
  /** Its place in this Mix step: 1-based, out of `total`. */
  index: number;
  total: number;
  /** The DSP stage the mix engine reports (`null` until the first report). */
  stage: string | null;
  /** The engine's own progress, 0..100. */
  percent: number;
}

/**
 * The Mix step's progress (album-mix-master-steps S2): the same DSP chain the
 * single-track mix shows, one row per real stage, fed only by what the engine
 * reports. Nothing here is simulated.
 */
export default function AlbumMixProgress({ name, index, total, stage, percent }: AlbumMixProgressProps) {
  const { t } = useTranslation();
  const stages = useMemo(
    () => MIX_STATUS_STAGES.map((item) => ({ ...item, label: t(`mezcla.stages.${item.id}`) })),
    [t],
  );
  const activeIndex = stage ? stages.findIndex((item) => item.id === stage) : -1;

  return (
    <motion.section
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0 }}
      aria-label={t("album.mixProgress.title")}
      className="space-y-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-3 backdrop-blur-2xl"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="min-w-0 truncate text-sm font-semibold text-[var(--text-primary)]">
          {t("album.mixProgress.track", { index, total, name })}
        </p>
        <span className="text-xs tabular-nums text-[var(--accent-primary)]">{percent}%</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-[var(--surface-elevated)]">
        <motion.div
          className="h-full rounded-full bg-[var(--accent-primary)]"
          animate={{ width: `${percent}%` }}
          transition={{ duration: 0.4 }}
        />
      </div>
      <MixStatusStream stages={stages} activeIndex={activeIndex} percent={percent} />
      <p className="text-[11px] text-[var(--text-muted)]">{t("album.mixProgress.hint")}</p>
    </motion.section>
  );
}
