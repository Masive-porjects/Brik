"use client";

import { useId } from "react";
import { motion } from "framer-motion";
import { FileText, Loader2, Pause, Play, X } from "lucide-react";

import type { AlbumMedium } from "@/adapters/api/projects";
import { useTranslation } from "@/i18n/useTranslation";
import MasteringReportCard from "@/presentation/components/MasteringReportCard";
import MixAnalysisGrid from "@/presentation/components/MixAnalysisGrid";

import type { AlbumPreviewState, AlbumTrackState } from "./types";

/** The preview key of one medium of a track: media of one track share its row key. */
export const mediumKey = (trackKey: string, medium: AlbumMedium): string => `${trackKey}:${medium}`;

interface AlbumTrackReportProps {
  track: AlbumTrackState;
  /** Signed in: the track has a project mix to listen to (guests have none). */
  signedIn: boolean;
  /** The master's mode and platform, as the report card shows them. */
  mode: "master" | "transparent";
  platform: string | null;
  preview: AlbumPreviewState;
  onListen: (track: AlbumTrackState, medium: AlbumMedium) => void;
  onClose: () => void;
}

/**
 * One track's report (album-mix-master-steps S3): how its mix went, how it was
 * mastered, and its original, mix and master to compare by ear. Everyone
 * listens here; nothing is downloaded (S5).
 */
export default function AlbumTrackReport({
  track,
  signedIn,
  mode,
  platform,
  preview,
  onListen,
  onClose,
}: AlbumTrackReportProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const name = track.file.name;
  const media: AlbumMedium[] = [
    "original",
    ...(signedIn && track.mixStatus === "mixed" ? (["mix"] as const) : []),
    ...(track.master ? (["master"] as const) : []),
  ];

  return (
    <motion.section
      role="region"
      aria-labelledby={titleId}
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: 6 }}
      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-3 backdrop-blur-2xl"
    >
      <header className="mb-3 flex items-center justify-between gap-2">
        <h3 id={titleId} className="flex min-w-0 items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
          <FileText size={15} className="shrink-0 text-[var(--accent-primary)]" aria-hidden="true" />
          <span className="truncate">{t("album.report.title", { name })}</span>
        </h3>
        <button
          type="button"
          onClick={onClose}
          aria-label={t("album.report.close")}
          className="rounded p-1 text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)]"
        >
          <X size={14} aria-hidden="true" />
        </button>
      </header>

      <div className="mb-3">
        <p className="mb-1.5 text-[10px] font-semibold uppercase tracking-widest text-[var(--text-muted)]">
          {t("album.report.listenTitle")}
        </p>
        <div className="flex flex-wrap gap-2">
          {media.map((medium) => {
            const key = mediumKey(track.key, medium);
            const playing = preview.playingKey === key;
            const loading = preview.loadingKey === key;
            return (
              <button
                key={medium}
                type="button"
                aria-pressed={playing}
                onClick={() => onListen(track, medium)}
                className={`flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                  playing
                    ? "border-[var(--accent-primary)] bg-[var(--accent-primary)]/15 text-[var(--accent-primary)]"
                    : "border-[var(--border-subtle)] bg-[var(--surface-elevated)] text-[var(--text-secondary)] hover:border-[var(--accent-primary)]"
                }`}
              >
                {loading ? (
                  <Loader2 size={12} className="animate-spin" aria-hidden="true" />
                ) : playing ? (
                  <Pause size={12} aria-hidden="true" />
                ) : (
                  <Play size={12} aria-hidden="true" />
                )}
                {t(`album.listen.${medium}`)}
              </button>
            );
          })}
        </div>
        {media.some((medium) => preview.failedKey === mediumKey(track.key, medium)) && (
          <p role="alert" className="mt-1.5 text-[10px] text-[var(--accent-error)]">
            {t("album.errors.preview")}
          </p>
        )}
      </div>

      {track.mixReport && (
        <div className="mb-3">
          <p className="text-[10px] font-semibold uppercase tracking-widest text-[var(--text-muted)]">
            {t("album.report.mixTitle")}
          </p>
          <MixAnalysisGrid result={track.mixReport} />
        </div>
      )}

      {track.master?.report && (
        <div>
          <p className="mb-1.5 text-[10px] font-semibold uppercase tracking-widest text-[var(--text-muted)]">
            {t("album.report.masterTitle")}
          </p>
          <MasteringReportCard report={track.master.report} mode={mode} platform={platform} />
        </div>
      )}
    </motion.section>
  );
}
