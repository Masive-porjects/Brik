"use client";

import { useEffect, useId, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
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

/** Room the tooltip needs below its icon before it opens upward instead. */
const TOOLTIP_ROOM_PX = 220;

/**
 * Where the tooltip goes: fixed to the viewport, so the album table's
 * horizontal scroll box cannot clip it; below the icon, or above it near the
 * bottom of the screen.
 */
function tooltipPosition(anchor: DOMRect): CSSProperties {
  const right = Math.max(8, window.innerWidth - anchor.right);
  return anchor.bottom + TOOLTIP_ROOM_PX < window.innerHeight
    ? { position: "fixed", right, top: anchor.bottom + 4 }
    : { position: "fixed", right, bottom: window.innerHeight - anchor.top + 4 };
}

/**
 * A small info icon next to a track's status: hover, focus or click shows
 * what that track's DSP analysis found and what it decided.
 */
export default function AlbumAnalysisInfo({ name, analysis, lraLu }: AlbumAnalysisInfoProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState<DOMRect | null>(null);
  const tooltipId = useId();
  const wrapperRef = useRef<HTMLSpanElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  const show = () => {
    setAnchor(buttonRef.current?.getBoundingClientRect() ?? null);
    setOpen(true);
  };

  // The tooltip is fixed to the viewport: a scroll would leave it behind.
  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
  }, [open]);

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
      onMouseEnter={show}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        ref={buttonRef}
        type="button"
        onClick={() => (open ? setOpen(false) : show())}
        onFocus={show}
        onBlur={() => setOpen(false)}
        aria-label={t("album.analysisInfo", { name })}
        aria-describedby={open ? tooltipId : undefined}
        className="flex size-7 pointer-coarse:size-10 items-center justify-center rounded-full text-[var(--text-muted)] transition-colors hover:text-[var(--accent-primary)] focus:text-[var(--accent-primary)] focus:outline-none"
      >
        <Info size={13} aria-hidden="true" />
      </button>
      {typeof document !== "undefined" &&
        createPortal(
          <AnimatePresence>
            {open && anchor && (
              <motion.span
                id={tooltipId}
                role="tooltip"
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: 4 }}
                transition={{ duration: 0.15 }}
                style={tooltipPosition(anchor)}
                className="z-[200] w-56 whitespace-normal rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-3 text-left text-[11px] shadow-lg backdrop-blur-2xl"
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
          </AnimatePresence>,
          document.body,
        )}
    </span>
  );
}
