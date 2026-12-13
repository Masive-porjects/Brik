"use client";

import { useEffect, useId, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Info } from "lucide-react";

import type { AlbumTrackAnalysis } from "@/adapters/api/projects";
import { useTranslation } from "@/i18n/useTranslation";

import { formatDb } from "./types";

/** What the analysis decided for the track, in words (album-mix-master-steps S6). */
export function verdictKeyOf(analysis: AlbumTrackAnalysis): "needsMix" | "alreadyMastered" | "readyForMaster" {
  if (analysis.needs_mix) return "needsMix";
  if (analysis.is_already_mastered) return "alreadyMastered";
  return "readyForMaster";
}

interface AlbumAnalysisInfoProps {
  name: string;
  analysis: AlbumTrackAnalysis;
  /** Loudness range from the album measure, when it has one. */
  lraLu: number | null;
}

/**
 * A small info icon next to a track's status: hover, focus or click shows
 * what that track's DSP analysis found and what it decided.
 */
export default function AlbumAnalysisInfo({ name, analysis, lraLu }: AlbumAnalysisInfoProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const tooltipId = useId();
  const wrapperRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (!wrapperRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  const genre = analysis.genre ? t(`brik.genres.${analysis.genre}`, analysis.genre) : "—";
  const rows: [string, string][] = [
    [t("album.info.loudness"), `${formatDb(analysis.integrated_lufs)} LUFS`],
    [t("album.info.truePeak"), `${formatDb(analysis.true_peak_dbtp)} dBTP`],
    [t("album.info.range"), `${formatDb(lraLu)} LU`],
    [t("album.info.genre"), genre],
  ];

  return (
    <span
      ref={wrapperRef}
      className="relative inline-flex"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        aria-label={t("album.analysisInfo", { name })}
        aria-describedby={open ? tooltipId : undefined}
        className="flex size-5 items-center justify-center rounded-full text-[var(--text-muted)] transition-colors hover:text-[var(--accent-primary)] focus:text-[var(--accent-primary)] focus:outline-none"
      >
        <Info size={13} aria-hidden="true" />
      </button>
      <AnimatePresence>
        {open && (
          <motion.span
            id={tooltipId}
            role="tooltip"
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 4 }}
            transition={{ duration: 0.15 }}
            className="absolute right-0 top-full z-30 mt-1 w-56 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-3 text-left text-[11px] shadow-lg backdrop-blur-2xl"
          >
            <span className="mb-2 block font-semibold text-[var(--text-primary)]">
              {t(`album.verdict.${verdictKeyOf(analysis)}`)}
            </span>
            {rows.map(([label, value]) => (
              <span key={label} className="flex justify-between gap-3 py-0.5">
                <span className="text-[var(--text-muted)]">{label}</span>
                <span className="tabular-nums text-[var(--text-primary)]">{value}</span>
              </span>
            ))}
            <span className="mt-2 block text-[10px] leading-snug text-[var(--text-muted)]">{t("album.info.source")}</span>
          </motion.span>
        )}
      </AnimatePresence>
    </span>
  );
}
