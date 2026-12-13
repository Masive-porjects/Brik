"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Activity, AlertCircle, Disc3, Loader2, Plus, SlidersHorizontal, Upload, X } from "lucide-react";
import JSZip from "jszip";

import { negotiateAlbum, processAlbum } from "@/adapters/api/album";
import { downloadMastered, getAudioUrl, uploadAudio, type MixResult } from "@/adapters/api/client";
import {
  addOriginalToProject,
  downloadProjectAlbumTrack,
  getAlbumTrackMediaUrl,
  negotiateProjectAlbum,
  processProjectAlbum,
  getProjectJob,
  setProjectGenre,
  submitProjectSessionMix,
  type AlbumMedium,
  type AlbumTrackAnalysis,
  type ProjectAlbumNegotiationTrack,
  type ProjectAlbumProcessTrack,
} from "@/adapters/api/projects";
import { useHasFullAccess } from "@/features/auth/hooks/useHasFullAccess";
import { useTranslation } from "@/i18n/useTranslation";
import { createProject } from "@/lib/api";
import { MAX_UPLOAD_MB, isUploadTooLarge } from "@/shared/config/upload";

import AlbumGenreCard from "./album/AlbumGenreCard";
import AlbumMixProgress from "./album/AlbumMixProgress";
import { AlbumDoneCard, AlbumProcessingBar } from "./album/AlbumProgress";
import AlbumSettingsPanel from "./album/AlbumSettingsPanel";
import AlbumTrackReport, { mediumKey } from "./album/AlbumTrackReport";
import AlbumTrackTable from "./album/AlbumTrackTable";
import {
  DEFAULT_GUEST_SETTINGS,
  type AlbumMaster,
  type AlbumMeasure,
  type AlbumTrackState,
  type GuestAlbumSettings,
  inMasterGroup,
  inMixGroup,
} from "./album/types";

/** How often a track's mix job is polled, and how long it may take. */
const MIX_POLL_MS = 2000;
const MIX_TIMEOUT_MS = 20 * 60 * 1000;

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

interface MixJobProgress {
  status: string;
  progress?: number | null;
  stage?: string | null;
  /** Once completed: what the mix measured and did, as the single-track mix reports it. */
  result?: { analysis?: MixResult | null } | null;
}

/** A delivered mix, with its report when the job sent one. */
interface DeliveredMix {
  report: MixResult | null;
}

/**
 * Mix one album track and wait for its job; the delivered mix, or `null` when
 * it failed. Every poll hands on the DSP stage and progress the engine reports.
 */
async function mixAlbumTrack(
  projectId: string,
  assetId: string,
  onProgress: (stage: string | null, percent: number) => void,
): Promise<DeliveredMix | null> {
  const { job_id: jobId } = await submitProjectSessionMix(projectId, {}, undefined, assetId);
  const deadline = Date.now() + MIX_TIMEOUT_MS;
  for (;;) {
    const job = await getProjectJob<MixJobProgress>(projectId, jobId);
    if (job.status === "completed") return { report: job.result?.analysis ?? null };
    if (job.status === "error" || Date.now() > deadline) return null;
    onProgress(job.stage ?? null, Math.round(job.progress ?? 0));
    await wait(MIX_POLL_MS);
  }
}
import { useAlbumPreview } from "./album/useAlbumPreview";

type Phase = "idle" | "uploading" | "analyzing" | "mixing" | "processing" | "completed";

interface AlbumSummary {
  target_base_lufs_db: number | null;
  lra_median_lu: number | null;
}

/** A track of either album route: named by asset id (signed in) or demo session id (guest). */
type RoutedTrack = { asset_id?: unknown; session_id?: unknown };

interface AlbumMasteringProps {
  /** A signed-in user's album is one project (Bloque 3B S7); a guest's uses demo sessions. */
  signedIn?: boolean;
}

const refsOf = (tracks: AlbumTrackState[]): string[] =>
  tracks.map((track) => track.ref).filter((ref): ref is string => ref !== null);

export default function AlbumMastering({ signedIn = false }: AlbumMasteringProps) {
  const { t } = useTranslation();
  // Downloads are for admins only (S2); everyone listens in the app (S6).
  const canDownload = useHasFullAccess();
  const preview = useAlbumPreview();
  const { stop: stopPreview } = preview;

  const [tracks, setTracks] = useState<AlbumTrackState[]>([]);
  const [albumTargetLufs, setAlbumTargetLufs] = useState<number | null>(null);
  /** The whole album's LRA median: a partial master is offset against it (L8). */
  const [albumLraMedian, setAlbumLraMedian] = useState<number | null>(null);
  /** The row whose report is open (album-mix-master-steps S3). */
  const [reportKey, setReportKey] = useState<string | null>(null);
  const [guestSettings, setGuestSettings] = useState<GuestAlbumSettings>(DEFAULT_GUEST_SETTINGS);
  const [phase, setPhase] = useState<Phase>("idle");
  const [summary, setSummary] = useState<AlbumSummary | null>(null);
  /** The rows of the running Mix step, in order ("track 2 of 3"). */
  const [mixQueue, setMixQueue] = useState<string[]>([]);
  /** How many tracks the running Master step masters. */
  const [processingCount, setProcessingCount] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [zipping, setZipping] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const tracksRef = useRef<AlbumTrackState[]>([]);
  const nextKeyRef = useRef(0);
  /** The album's project, created on the first upload and shared by every track. */
  const projectRef = useRef<Promise<string> | null>(null);

  useEffect(() => {
    tracksRef.current = tracks;
  }, [tracks]);

  /** The response track's handle: asset id when signed in, demo session id for a guest. */
  const refOf = useCallback(
    (track: RoutedTrack): string | null => {
      const ref = signedIn ? track.asset_id : track.session_id;
      return typeof ref === "string" ? ref : null;
    },
    [signedIn],
  );

  const albumProject = useCallback((): Promise<string> => {
    if (!projectRef.current) {
      const pending = createProject(t("album.projectName", "Álbum")).then((p) => p.id);
      // A failed creation must not poison the next attempt.
      pending.catch(() => {
        if (projectRef.current === pending) projectRef.current = null;
      });
      projectRef.current = pending;
    }
    return projectRef.current;
  }, [t]);

  const uploadTrack = useCallback(
    async (file: File, onProgress: (pct: number) => void): Promise<string> => {
      if (signedIn) {
        const projectId = await albumProject();
        const { assetId } = await addOriginalToProject(projectId, file, { onProgress });
        return assetId;
      }
      const session = await uploadAudio(file, onProgress);
      return session.session_id;
    },
    [signedIn, albumProject],
  );

  const patchTrack = useCallback((key: string, change: Partial<AlbumTrackState>) => {
    setTracks((prev) => prev.map((track) => (track.key === key ? { ...track, ...change } : track)));
  }, []);

  /** Measure every track (S4); each result goes to its own track by handle, never by position. */
  const analyzeAlbum = useCallback(
    async (refs: string[]) => {
      if (refs.length === 0) return;
      stopPreview();
      setPhase("analyzing");
      setError(null);
      try {
        const response = signedIn
          ? await negotiateProjectAlbum<ProjectAlbumNegotiationTrack>(await albumProject(), {
              assetIds: refs,
              targetLufsDb: albumTargetLufs ?? undefined,
            })
          : await negotiateAlbum({ session_ids: refs, target_lufs_db: albumTargetLufs ?? undefined });

        const byRef = new Map<string, AlbumMeasure>();
        for (const track of response.tracks) {
          const ref = refOf(track);
          if (ref === null) continue;
          const analysis = "analysis" in track ? (track.analysis as AlbumTrackAnalysis | null | undefined) : null;
          byRef.set(ref, {
            input_lufs_db: track.input_lufs_db ?? null,
            input_true_peak_dbtp: track.input_true_peak_dbtp ?? null,
            input_lra_lu: track.input_lra_lu ?? null,
            negotiated_target_lufs_db: track.negotiated_target_lufs_db ?? null,
            analysis: analysis ?? null,
          });
        }
        // A new measure makes any earlier master stale. A delivered mix stays
        // (the session keeps it); a failed one can be tried again.
        setTracks((prev) =>
          prev.map((track) => ({
            ...track,
            measure: (track.ref && byRef.get(track.ref)) || null,
            master: null,
            mixStatus: track.mixStatus === "mixed" ? "mixed" : "idle",
            mixStage: null,
            mixPercent: 0,
            mixReport: track.mixStatus === "mixed" ? track.mixReport : null,
          })),
        );
        setSummary(null);
        setAlbumTargetLufs(response.target_base_lufs_db);
        setAlbumLraMedian(response.lra_median_lu ?? null);
        setPhase("idle");
      } catch {
        setError(t("album.errors.analyze"));
        setPhase("idle");
      }
    },
    [signedIn, albumProject, albumTargetLufs, refOf, stopPreview, t],
  );

  const handleFiles = useCallback(
    async (files: FileList) => {
      const prior = tracksRef.current;
      const added: AlbumTrackState[] = Array.from(files).map((file) => ({
        key: `track-${nextKeyRef.current++}`,
        file,
        ref: null,
        uploadProgress: 0,
        uploadStatus: "pending",
        uploadError: null,
        measure: null,
        master: null,
        mixStatus: "idle",
        mixStage: null,
        mixPercent: 0,
        mixReport: null,
      }));

      setTracks((prev) => [...prev, ...added]);
      setPhase("uploading");
      setError(null);

      // Upload all tracks in parallel; each result is kept here, not read back from state.
      const refs = await Promise.all(
        added.map(async (track) => {
          if (isUploadTooLarge(track.file)) {
            patchTrack(track.key, {
              uploadStatus: "error",
              uploadError: t("upload.fileTooLarge", { maxMb: MAX_UPLOAD_MB }),
            });
            return null;
          }
          patchTrack(track.key, { uploadStatus: "uploading" });
          try {
            const ref = await uploadTrack(track.file, (pct) => patchTrack(track.key, { uploadProgress: pct }));
            patchTrack(track.key, { ref, uploadStatus: "completed", uploadProgress: 100 });
            return ref;
          } catch {
            patchTrack(track.key, { uploadStatus: "error", uploadError: t("album.errors.upload") });
            return null;
          }
        }),
      );

      if (refs.every((ref): ref is string => ref !== null)) {
        await analyzeAlbum([...refsOf(prior), ...refs]);
      } else {
        setPhase("idle");
      }
    },
    [uploadTrack, analyzeAlbum, patchTrack, t],
  );

  /**
   * The Mix step (album-mix-master-steps S1, S2): mixes, one at a time, only the
   * tracks the analysis sent to mixing. Tracks bound for mastering are never
   * touched. A failed mix stops the step and says which track.
   */
  const mixAlbum = async () => {
    const group = tracksRef.current.filter(inMixGroup);
    if (!signedIn || group.length === 0) return;
    stopPreview();
    const after: Phase = summary ? "completed" : "idle";
    setMixQueue(group.map((track) => track.key));
    setPhase("mixing");
    setError(null);
    try {
      const projectId = await albumProject();
      for (const track of group) {
        if (!track.ref) continue;
        patchTrack(track.key, { mixStatus: "mixing", mixStage: null, mixPercent: 0 });
        const mixed = await mixAlbumTrack(projectId, track.ref, (mixStage, mixPercent) =>
          patchTrack(track.key, { mixStage, mixPercent }),
        ).catch(() => null);
        patchTrack(track.key, {
          mixStatus: mixed ? "mixed" : "failed",
          mixStage: null,
          mixPercent: mixed ? 100 : 0,
          mixReport: mixed?.report ?? null,
        });
        if (!mixed) {
          setError(t("album.errors.mix", { name: track.file.name }));
          break;
        }
      }
    } catch {
      setError(t("album.errors.process"));
    }
    setPhase(after);
  };

  /**
   * The Master step: masters only the tracks ready for it (straight to master,
   * or already mixed), toward the album's one target. Tracks still waiting for
   * their mix are left alone; their masters already made are kept.
   */
  const processAlbumMaster = async () => {
    const refs = (signedIn ? tracksRef.current.filter(inMasterGroup) : tracksRef.current)
      .map((track) => track.ref)
      .filter((ref): ref is string => ref !== null);
    if (refs.length === 0) return;
    stopPreview();
    setProcessingCount(refs.length);
    setPhase("processing");
    setError(null);

    try {
      // The project route takes only the album's tracks and target.
      const response = signedIn
        ? await processProjectAlbum<ProjectAlbumProcessTrack>(await albumProject(), {
            assetIds: refs,
            targetLufsDb: albumTargetLufs ?? undefined,
            lraMedianLu: albumLraMedian ?? undefined,
          })
        : await processAlbum({
            session_ids: refs,
            platform_target: guestSettings.platformTarget,
            target_lufs_db: albumTargetLufs ?? undefined,
            preserve_relative_dynamics: guestSettings.preserveDynamics,
            max_gain_adjustment_db: guestSettings.maxGainAdjustment,
            processing_mode: guestSettings.processingMode,
            output_sr: guestSettings.outputSr,
            output_bit_depth: guestSettings.outputBitDepth,
            strict_mode: guestSettings.strictMode,
          });

      const byRef = new Map<string, AlbumMaster>();
      for (const track of response.tracks) {
        const ref = refOf(track);
        if (ref === null) continue;
        byRef.set(ref, {
          output_lufs_db: track.output_lufs_db ?? null,
          output_true_peak_dbtp: track.output_true_peak_dbtp ?? null,
          lufs_deviation_db: track.lufs_deviation_db ?? null,
          warnings: Array.isArray(track.warnings) ? track.warnings : [],
          report: track.mastering_report ?? null,
        });
      }
      setTracks((prev) =>
        prev.map((track) => ({ ...track, master: (track.ref && byRef.get(track.ref)) || track.master })),
      );
      setSummary({ target_base_lufs_db: response.target_base_lufs_db, lra_median_lu: response.lra_median_lu });
      setPhase("completed");
    } catch {
      setError(t("album.errors.process"));
      setPhase("idle");
    }
  };

  /** The album's genre (S1): kept on the project for every track, then the album is measured again. */
  const changeGenre = async (genre: string) => {
    const projectId = await albumProject();
    await setProjectGenre(projectId, genre);
    await analyzeAlbum(refsOf(tracksRef.current));
  };

  const togglePlay = (track: AlbumTrackState) => {
    const ref = track.ref;
    if (!ref) return;
    void preview.toggle(track.key, async () =>
      signedIn ? (await getAlbumTrackMediaUrl(await albumProject(), ref)).url : getAudioUrl(ref, "mastered"),
    );
  };

  /** Play one medium of a track from its report; switching media keeps the position (S3). */
  const listen = (track: AlbumTrackState, medium: AlbumMedium) => {
    const ref = track.ref;
    if (!ref) return;
    void preview.toggle(mediumKey(track.key, medium), async () =>
      signedIn
        ? (await getAlbumTrackMediaUrl(await albumProject(), ref, medium)).url
        : getAudioUrl(ref, medium === "master" ? "mastered" : "original"),
    );
  };

  const handleDownloadZip = async () => {
    setZipping(true);
    setError(null);
    try {
      const zip = new JSZip();
      const projectId = signedIn ? await albumProject() : null;
      for (const track of tracks) {
        if (!track.ref || !track.master) continue;
        try {
          const blob = projectId
            ? await downloadProjectAlbumTrack(projectId, track.ref, "wav")
            : await downloadMastered(track.ref, "wav");
          zip.file(`${track.file.name.replace(/\.[^/.]+$/, "")}_mastered.wav`, blob);
        } catch (trackErr) {
          console.warn("Album ZIP: a track could not be downloaded", trackErr);
        }
      }
      // The report names tracks by file, never by session or asset id.
      const report = {
        ...summary,
        tracks: tracks.filter((track) => track.master).map((track) => ({ file: track.file.name, ...track.master })),
      };
      zip.file("album_report.json", JSON.stringify(report, null, 2));

      const zipBlob = await zip.generateAsync({ type: "blob" });
      const url = URL.createObjectURL(zipBlob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `album_master_${Date.now()}.zip`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setError(t("album.errors.download"));
    } finally {
      setZipping(false);
    }
  };

  const removeTrack = (key: string) => {
    const ofTrack = (previewKey: string | null) => previewKey?.split(":")[0] === key;
    if (ofTrack(preview.playingKey) || ofTrack(preview.loadingKey)) stopPreview();
    if (reportKey === key) setReportKey(null);
    setTracks((prev) => prev.filter((track) => track.key !== key));
  };

  const clearAll = () => {
    stopPreview();
    // The next album is a new project.
    projectRef.current = null;
    setTracks([]);
    setSummary(null);
    setAlbumTargetLufs(null);
    setAlbumLraMedian(null);
    setReportKey(null);
    setPhase("idle");
    setError(null);
  };

  const triggerFileInput = () => fileInputRef.current?.click();

  // Every step locks the others: one decision runs at a time (album-mix-master-steps S1).
  const busy = phase === "uploading" || phase === "analyzing" || phase === "mixing" || phase === "processing";
  const mixGroup = signedIn ? tracks.filter(inMixGroup) : [];
  const masterGroup = signedIn ? tracks.filter(inMasterGroup) : tracks.filter((track) => track.ref !== null);
  const mixingTrack = phase === "mixing" ? tracks.find((track) => track.mixStatus === "mixing") : undefined;
  const allUploaded = tracks.length > 0 && tracks.every((track) => track.uploadStatus === "completed");
  const allMeasured = allUploaded && tracks.every((track) => track.measure !== null);
  const reportTrack = tracks.find((track) => track.key === reportKey) ?? null;
  const analyses = useMemo(
    () => tracks.map((track) => track.measure?.analysis).filter((a): a is AlbumTrackAnalysis => Boolean(a)),
    [tracks],
  );

  const actionButton =
    "flex items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold transition-all disabled:cursor-not-allowed disabled:opacity-50";

  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto p-3 lg:p-4">
      <input
        ref={fileInputRef}
        type="file"
        aria-label={t("upload.fileInputLabel")}
        accept="audio/*"
        multiple
        className="hidden"
        onChange={(e) => {
          if (e.target.files?.length) void handleFiles(e.target.files);
          e.target.value = "";
        }}
      />

      {tracks.length === 0 ? (
        <motion.div
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          role="button"
          tabIndex={0}
          onClick={triggerFileInput}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") triggerFileInput();
          }}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            if (e.dataTransfer.files.length) void handleFiles(e.dataTransfer.files);
          }}
          className="cursor-pointer rounded-xl border-2 border-dashed border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-6 text-center backdrop-blur-2xl transition-colors hover:border-[var(--accent-primary)] lg:p-10"
        >
          <Upload size={36} className="mx-auto mb-3 text-[var(--accent-primary)]" aria-hidden="true" />
          <p className="mb-1 text-base font-medium text-[var(--text-primary)]">{t("album.dropTitle")}</p>
          <p className="text-xs text-[var(--text-muted)]">{t("upload.albumDropHint", { maxMb: MAX_UPLOAD_MB })}</p>
        </motion.div>
      ) : (
        <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] backdrop-blur-2xl">
          <header className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-[var(--border-subtle)] px-3 py-2">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <Disc3 size={16} className="text-[var(--accent-primary)]" aria-hidden="true" />
              {t("album.tracksTitle")}
              <span className="text-xs font-normal text-[var(--text-muted)]">
                {t("album.trackCount", { count: tracks.length })}
              </span>
            </h2>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={triggerFileInput}
                disabled={busy}
                className="flex min-h-8 pointer-coarse:min-h-10 items-center gap-1 rounded-lg px-2 py-1 text-xs text-[var(--text-secondary)] transition-colors hover:text-[var(--accent-primary)] disabled:opacity-40"
              >
                <Plus size={14} aria-hidden="true" /> {t("album.addMore")}
              </button>
              <button
                type="button"
                onClick={clearAll}
                disabled={busy}
                className="flex min-h-8 pointer-coarse:min-h-10 items-center gap-1 rounded-lg px-2 py-1 text-xs text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] disabled:opacity-40"
              >
                <X size={14} aria-hidden="true" /> {t("album.clearAll")}
              </button>
            </div>
          </header>
          <AlbumTrackTable
            tracks={tracks}
            signedIn={signedIn}
            analyzing={phase === "analyzing"}
            locked={busy}
            preview={preview}
            onTogglePlay={togglePlay}
            onRemove={removeTrack}
            onOpenReport={setReportKey}
          />
        </section>
      )}

      <AnimatePresence>
        {reportTrack && (
          <AlbumTrackReport
            key={reportTrack.key}
            track={reportTrack}
            signedIn={signedIn}
            mode={signedIn ? "master" : guestSettings.processingMode}
            platform={signedIn ? null : guestSettings.platformTarget}
            preview={preview}
            onListen={listen}
            onClose={() => setReportKey(null)}
          />
        )}
      </AnimatePresence>

      {/* The genre changes every track's analysis: never while the album is busy. */}
      {signedIn && allMeasured && analyses.length > 0 && !busy && (
        <AlbumGenreCard analyses={analyses} onChange={changeGenre} />
      )}

      {allUploaded && (
        <AlbumSettingsPanel
          targetLufs={albumTargetLufs}
          onTargetLufsChange={setAlbumTargetLufs}
          guest={
            signedIn
              ? null
              : { value: guestSettings, onChange: (change) => setGuestSettings((s) => ({ ...s, ...change })) }
          }
          disabled={busy}
        />
      )}

      {allUploaded && (
        <div className="flex flex-col gap-2 sm:flex-row">
          <button
            type="button"
            onClick={() => void analyzeAlbum(refsOf(tracks))}
            disabled={busy}
            className={`${actionButton} border border-[var(--border-subtle)] bg-[var(--surface-elevated)] text-[var(--text-primary)] hover:border-[var(--accent-primary)]`}
          >
            {phase === "analyzing" ? (
              <Loader2 size={16} className="animate-spin" aria-hidden="true" />
            ) : (
              <Activity size={16} aria-hidden="true" />
            )}
            {phase === "analyzing" ? t("album.analyzing") : t("album.analyze")}
          </button>
          {/* Step 2, signed in only: mix the tracks the analysis sent to mixing. */}
          {allMeasured && (mixGroup.length > 0 || phase === "mixing") && (
            <button
              type="button"
              onClick={() => void mixAlbum()}
              disabled={busy}
              className={`${actionButton} bg-[var(--accent-primary)] text-[var(--bg-base)] hover:brightness-110`}
            >
              {phase === "mixing" ? (
                <Loader2 size={16} className="animate-spin" aria-hidden="true" />
              ) : (
                <SlidersHorizontal size={16} aria-hidden="true" />
              )}
              {phase === "mixing" ? t("album.mixing") : t("album.mixGroup", { count: mixGroup.length })}
            </button>
          )}
          {/* Step 3: master the tracks ready for it; tracks waiting for a mix are left alone. */}
          {allMeasured && (masterGroup.length > 0 || phase === "processing") && (
            <button
              type="button"
              onClick={() => void processAlbumMaster()}
              disabled={busy}
              className={`${actionButton} ${
                mixGroup.length > 0
                  ? "border border-[var(--accent-primary)] text-[var(--accent-primary)] hover:bg-[var(--accent-primary)]/10"
                  : "bg-[var(--accent-primary)] text-[var(--bg-base)] hover:brightness-110"
              }`}
            >
              {phase === "processing" ? (
                <Loader2 size={16} className="animate-spin" aria-hidden="true" />
              ) : (
                <Disc3 size={16} aria-hidden="true" />
              )}
              {phase === "processing" ? t("album.processing") : t("album.masterGroup", { count: masterGroup.length })}
            </button>
          )}
        </div>
      )}

      <AnimatePresence>
        {mixingTrack && (
          <AlbumMixProgress
            key="mixing"
            name={mixingTrack.file.name}
            index={mixQueue.indexOf(mixingTrack.key) + 1}
            total={mixQueue.length}
            stage={mixingTrack.mixStage}
            percent={mixingTrack.mixPercent}
          />
        )}
        {phase === "processing" && <AlbumProcessingBar key="processing" trackCount={processingCount} />}
      </AnimatePresence>

      <AnimatePresence>
        {error && (
          <motion.div
            key="error"
            role="alert"
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            className="flex items-start gap-2 rounded-lg border border-[var(--accent-error)]/30 bg-[var(--accent-error)]/10 p-3"
          >
            <AlertCircle size={16} className="mt-0.5 text-[var(--accent-error)]" aria-hidden="true" />
            <div>
              <p className="text-sm font-medium text-[var(--accent-error)]">{t("album.errorTitle")}</p>
              <p className="text-xs text-[var(--text-secondary)]">{error}</p>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      <AnimatePresence>
        {phase === "completed" && summary && (
          <AlbumDoneCard
            key="done"
            trackCount={tracks.filter((track) => track.master).length}
            targetLufs={summary.target_base_lufs_db}
            lraMedian={summary.lra_median_lu}
            canDownload={canDownload}
            zipping={zipping}
            onDownloadZip={() => void handleDownloadZip()}
          />
        )}
      </AnimatePresence>
    </div>
  );
}
