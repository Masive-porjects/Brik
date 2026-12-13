"use client";

import { AlertCircle, FileText, Loader2, Pause, Play, X } from "lucide-react";

import type { AlbumTrackAnalysis } from "@/adapters/api/projects";
import { useTranslation } from "@/i18n/useTranslation";

import AlbumAnalysisInfo, { verdictKeyOf } from "./AlbumAnalysisInfo";
import { formatDb, type AlbumPreviewState, type AlbumTrackState } from "./types";

type AlbumStatus = "needsMix" | "mixing" | "mixed" | "mixFailed" | "readyForMaster" | "alreadyMastered";

/**
 * One badge per track (album-mix-master-steps S1, S4): the group the analysis
 * put it in, and for a track that needs a mix, where that mix stands. It is the
 * only place that says what happens to the track, so nothing can disagree.
 */
export function trackStatusOf(analysis: AlbumTrackAnalysis, mixStatus: AlbumTrackState["mixStatus"]): AlbumStatus {
  const verdict = verdictKeyOf(analysis);
  if (verdict !== "needsMix") return verdict;
  if (mixStatus === "mixing") return "mixing";
  if (mixStatus === "mixed") return "mixed";
  if (mixStatus === "failed") return "mixFailed";
  return "needsMix";
}

const STATUS_TONE: Record<AlbumStatus, string> = {
  needsMix: "border-[var(--accent-warning)]/40 bg-[var(--accent-warning)]/10 text-[var(--accent-warning)]",
  readyForMaster: "border-[var(--accent-success)]/40 bg-[var(--accent-success)]/10 text-[var(--accent-success)]",
  alreadyMastered: "border-[var(--border-subtle)] bg-[var(--surface-elevated)] text-[var(--text-secondary)]",
  mixing: "border-[var(--accent-primary)]/40 bg-[var(--accent-primary)]/10 text-[var(--accent-primary)]",
  mixed: "border-[var(--accent-success)]/40 bg-[var(--accent-success)]/10 text-[var(--accent-success)]",
  mixFailed: "border-[var(--accent-error)]/40 bg-[var(--accent-error)]/10 text-[var(--accent-error)]",
};

interface AlbumTrackTableProps {
  tracks: AlbumTrackState[];
  /** Signed in: the genre and verdict columns (guests have no analysis). */
  signedIn: boolean;
  /** The album is being measured right now. */
  analyzing: boolean;
  /** Rows can't be removed while the album is busy. */
  locked: boolean;
  preview: AlbumPreviewState;
  onTogglePlay: (track: AlbumTrackState) => void;
  onRemove: (key: string) => void;
  /** Open the track's mix and master report (album-mix-master-steps S3). */
  onOpenReport: (key: string) => void;
}

/** A track has a report once it was mixed or mastered. */
export const hasReport = (track: AlbumTrackState): boolean =>
  track.mixStatus === "mixed" || track.master !== null;

const num = "px-2 py-2 text-right tabular-nums whitespace-nowrap";

export default function AlbumTrackTable({
  tracks,
  signedIn,
  analyzing,
  locked,
  preview,
  onTogglePlay,
  onRemove,
  onOpenReport,
}: AlbumTrackTableProps) {
  const { t } = useTranslation();
  const anyMaster = tracks.some((track) => track.master !== null);
  const measureColumns = signedIn ? 6 : 4;

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] text-xs">
        <thead>
          <tr className="border-b border-[var(--border-subtle)] text-left text-[10px] font-semibold uppercase tracking-widest text-[var(--text-muted)]">
            <th className="px-2 py-2">{t("album.columns.number")}</th>
            <th className="px-2 py-2">{t("album.columns.track")}</th>
            <th className="px-2 py-2 text-right">{t("album.columns.lufs")}</th>
            <th className="px-2 py-2 text-right">{t("album.columns.truePeak")}</th>
            <th className="px-2 py-2 text-right">{t("album.columns.lra")}</th>
            <th className="px-2 py-2 text-right">{t("album.columns.target")}</th>
            {signedIn && <th className="px-2 py-2">{t("album.columns.genre")}</th>}
            {signedIn && <th className="px-2 py-2">{t("album.columns.status")}</th>}
            {anyMaster && <th className="px-2 py-2">{t("album.columns.master")}</th>}
            {/* Phones: the actions stay in view while the table scrolls sideways. */}
            <th className="sticky right-0 bg-[var(--bg-elevated)] px-2 py-2 sm:static sm:bg-transparent">
              <span className="sr-only">{t("album.columns.actions")}</span>
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[var(--border-subtle)]">
          {tracks.map((track, index) => {
            const name = track.file.name;
            const measure = track.measure;
            const analysis = measure?.analysis ?? null;
            const playing = preview.playingKey === track.key;
            const loading = preview.loadingKey === track.key;
            return (
              <tr key={track.key} className="transition-colors hover:bg-[var(--surface-hover)]">
                <td className="px-2 py-2 text-[var(--text-muted)]">{index + 1}</td>
                <td className="px-2 py-2">
                  {/* The width cap lives on the text: a table cell ignores max-width. */}
                  <p className="max-w-[16rem] truncate font-medium text-[var(--text-primary)]" title={name}>
                    {name}
                  </p>
                  {track.uploadStatus === "uploading" && (
                    <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-[var(--border-subtle)]">
                      <div
                        className="h-full bg-[var(--accent-primary)] transition-all duration-200"
                        style={{ width: `${track.uploadProgress}%` }}
                      />
                    </div>
                  )}
                </td>

                {measure ? (
                  <>
                    <td className={`${num} text-[var(--text-primary)]`}>{formatDb(measure.input_lufs_db)}</td>
                    <td className={`${num} text-[var(--text-secondary)]`}>{formatDb(analysis?.true_peak_dbtp ?? measure.input_true_peak_dbtp)}</td>
                    <td className={`${num} text-[var(--text-secondary)]`}>{formatDb(measure.input_lra_lu)}</td>
                    <td className={`${num} font-medium text-[var(--accent-primary)]`}>
                      {formatDb(measure.negotiated_target_lufs_db)}
                    </td>
                    {signedIn && (
                      <td className="whitespace-nowrap px-2 py-2 text-[var(--text-secondary)]">
                        {analysis?.genre ? t(`brik.genres.${analysis.genre}`, analysis.genre) : "—"}
                      </td>
                    )}
                    {signedIn && (
                      <td className="whitespace-nowrap px-2 py-2">
                        {analysis ? (
                          <span className="flex items-center gap-1">
                            <span
                              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${STATUS_TONE[trackStatusOf(analysis, track.mixStatus)]}`}
                            >
                              {track.mixStatus === "mixing" && analysis.needs_mix && (
                                <Loader2 size={10} className="animate-spin" aria-hidden="true" />
                              )}
                              {t(`album.status.${trackStatusOf(analysis, track.mixStatus)}`)}
                              {track.mixStatus === "mixing" && analysis.needs_mix && (
                                <span className="tabular-nums">{`${track.mixPercent}%`}</span>
                              )}
                            </span>
                            <AlbumAnalysisInfo name={name} analysis={analysis} lraLu={measure.input_lra_lu} />
                          </span>
                        ) : (
                          <span className="text-[var(--text-muted)]">{t("album.notMeasured")}</span>
                        )}
                      </td>
                    )}
                  </>
                ) : (
                  <td colSpan={measureColumns} className="px-2 py-2">
                    {track.uploadStatus === "error" ? (
                      <span className="flex items-center gap-1 text-[var(--accent-error)]">
                        <AlertCircle size={12} aria-hidden="true" />
                        {track.uploadError}
                      </span>
                    ) : (
                      <span className="text-[var(--text-muted)]">
                        {track.uploadStatus === "uploading"
                          ? t("album.uploading", { progress: Math.round(track.uploadProgress) })
                          : track.uploadStatus === "pending"
                            ? t("album.queued")
                            : analyzing
                              ? t("album.analyzing")
                              : t("album.notMeasured")}
                      </span>
                    )}
                  </td>
                )}

                {anyMaster && (
                  <td className="whitespace-nowrap px-2 py-2">
                    {track.master && (
                      <span className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => onTogglePlay(track)}
                          aria-label={t(playing ? "album.pauseTrack" : "album.playTrack", { name })}
                          className="flex size-7 pointer-coarse:size-10 items-center justify-center rounded-full border border-[var(--accent-primary)]/40 bg-[var(--accent-primary)]/10 text-[var(--accent-primary)] transition-colors hover:bg-[var(--accent-primary)]/20"
                        >
                          {loading ? (
                            <Loader2 size={13} className="animate-spin" aria-hidden="true" />
                          ) : playing ? (
                            <Pause size={13} aria-hidden="true" />
                          ) : (
                            <Play size={13} aria-hidden="true" />
                          )}
                        </button>
                        <span className="tabular-nums text-[var(--text-primary)]">
                          {t("album.masterLufs", { lufs: formatDb(track.master.output_lufs_db) })}
                        </span>
                        {track.master.warnings.length > 0 && (
                          <AlertCircle
                            size={12}
                            className="text-[var(--accent-warning)]"
                            aria-label={t("album.masterWarning")}
                          />
                        )}
                        {preview.failedKey === track.key && (
                          <span role="alert" className="text-[10px] text-[var(--accent-error)]">
                            {t("album.errors.preview")}
                          </span>
                        )}
                      </span>
                    )}
                  </td>
                )}

                <td className="sticky right-0 whitespace-nowrap bg-[var(--bg-elevated)] px-2 py-2 text-right sm:static sm:bg-transparent">
                  {hasReport(track) && (
                    <button
                      type="button"
                      onClick={() => onOpenReport(track.key)}
                      aria-label={t("album.report.open", { name })}
                      title={t("album.report.open", { name })}
                      className="inline-grid size-8 place-items-center rounded pointer-coarse:size-10 text-[var(--text-muted)] transition-colors hover:text-[var(--accent-primary)]"
                    >
                      <FileText size={14} aria-hidden="true" />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => onRemove(track.key)}
                    disabled={locked}
                    aria-label={t("album.removeTrack", { name })}
                    className="inline-grid size-8 place-items-center rounded pointer-coarse:size-10 text-[var(--text-muted)] transition-colors hover:text-[var(--accent-error)] disabled:opacity-40"
                  >
                    <X size={14} aria-hidden="true" />
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
