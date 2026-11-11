"use client";

import { useState, useCallback, useRef, useEffect } from "react";
import {
  Upload,
  X,
  Loader2,
  Download,
  AlertCircle,
  CheckCircle,
  Plus,
  Settings,
  Music,
  Waves,
} from "lucide-react";
import {
  negotiateAlbum,
  processAlbum,
  previewMix,
  fetchPreviewAudio,
  downloadAlbumZip,
  type AlbumNegotiationTrack,
  type AlbumProcessTrack,
  type AlbumProcessResponse,
  type RouteId,
} from "@/adapters/api/album";
import { ApiError, uploadAudio } from "@/adapters/api/client";
import MixWaveformAB from "@/presentation/components/MixWaveformAB";
import { useTranslation } from "@/i18n";

interface PreviewUrls {
  original: string;
  mixed: string;
  duration: number;
  start: number;
}

interface AlbumTrackState {
  /** Stable client-side id: upload callbacks never depend on list position. */
  id: string;
  file: File;
  sessionId: string | null;
  uploadProgress: number;
  uploadStatus: "pending" | "uploading" | "completed" | "error";
  uploadError: string | null;
  analysis: AlbumNegotiationTrack | null;
  masteringResult: AlbumProcessTrack | null;
  previewStatus: "idle" | "loading" | "ready" | "error";
  previewUrls: PreviewUrls | null;
  previewError: string | null;
  previewOpen: boolean;
}

const emptyTrack = (file: File): AlbumTrackState => ({
  id:
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `${file.name}-${Date.now()}-${Math.random().toString(36).slice(2)}`,
  file,
  sessionId: null,
  uploadProgress: 0,
  uploadStatus: "pending",
  uploadError: null,
  analysis: null,
  masteringResult: null,
  previewStatus: "idle",
  previewUrls: null,
  previewError: null,
  previewOpen: false,
});

function formatSeconds(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

function routeLabelKey(route: RouteId | null | undefined): string {
  return route === "mix_then_master"
    ? "albumMastering.route.mixThenMaster"
    : "albumMastering.route.masterOnly";
}

export default function AlbumMastering() {
  const { t } = useTranslation();

  const [tracks, setTracks] = useState<AlbumTrackState[]>([]);
  const [albumTargetLufs, setAlbumTargetLufs] = useState<number | null>(null);
  const [preserveDynamics, setPreserveDynamics] = useState(true);
  const [maxGainAdjustment, setMaxGainAdjustment] = useState(2.0);
  const [platformTarget, setPlatformTarget] = useState<"spotify" | "apple_music" | "youtube" | "tidal" | "custom">("spotify");
  const [processingMode, setProcessingMode] = useState<"master" | "transparent">("master");
  const [outputSr, setOutputSr] = useState<"same_as_input" | "44100" | "48000" | "96000">("same_as_input");
  const [outputBitDepth, setOutputBitDepth] = useState<16 | 24 | 32>(24);
  const [strictMode, setStrictMode] = useState(false);

  const [phase, setPhase] = useState<"idle" | "uploading" | "analyzing" | "processing" | "completed" | "error">("idle");
  const [albumReport, setAlbumReport] = useState<AlbumProcessResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);

  // Object URLs created for preview playback: revoked on replace, removal,
  // clear-all and unmount so the browser never leaks blobs.
  const previewUrlsRef = useRef<Set<string>>(new Set());

  const revokePreviewUrls = useCallback((urls?: PreviewUrls | null) => {
    if (!urls) return;
    for (const url of [urls.original, urls.mixed]) {
      if (previewUrlsRef.current.delete(url)) {
        URL.revokeObjectURL(url);
      }
    }
  }, []);

  useEffect(() => {
    const created = previewUrlsRef.current;
    return () => {
      for (const url of created) URL.revokeObjectURL(url);
      created.clear();
    };
  }, []);

  const updateTrack = useCallback(
    (id: string, patch: Partial<AlbumTrackState>) => {
      setTracks(prev =>
        prev.map(track => (track.id === id ? { ...track, ...patch } : track))
      );
    },
    []
  );

  const analyzeAlbum = useCallback(
    async (sessionIds: string[]) => {
      if (sessionIds.length === 0) return;

      try {
        const response = await negotiateAlbum({
          session_ids: sessionIds,
          target_lufs_db: albumTargetLufs ?? undefined,
          preserve_relative_dynamics: preserveDynamics,
          max_gain_adjustment_db: maxGainAdjustment,
        });

        // Match by session_id, never by list position: the negotiation keeps
        // the request order but the track list can change while it runs.
        const bySession = new Map(
          response.tracks.map(track => [track.session_id, track])
        );
        setTracks(prev =>
          prev.map(track =>
            track.sessionId && bySession.has(track.sessionId)
              ? { ...track, analysis: bySession.get(track.sessionId) ?? null }
              : track
          )
        );

        setAlbumTargetLufs(response.target_base_lufs_db);
        setPhase("idle");
      } catch (err) {
        setError(
          err instanceof ApiError && err.status === 401
            ? t(
                "errors.authenticationRequired",
                "Your sign-in session expired or could not be restored. Sign in again to continue."
              )
            : err instanceof Error
            ? err.message
            : t("albumMastering.errorAnalyze", "No se pudo analizar el álbum")
        );
        setPhase("error");
      }
    },
    [albumTargetLufs, preserveDynamics, maxGainAdjustment, t]
  );

  const handleFiles = useCallback(
    async (files: FileList) => {
      const newTracks = Array.from(files).map(emptyTrack);
      // Album negotiation needs EVERY track: adding a second batch must
      // re-negotiate against the tracks already uploaded, not just the new
      // ones, or the relative targets stop being coherent.
      const existingSessionIds = tracks
        .map(track => track.sessionId)
        .filter((id): id is string => id !== null);

      setTracks(prev => [...prev, ...newTracks]);
      setPhase("uploading");
      setError(null);

      // Upload all tracks in parallel; collect the session ids that made it.
      const uploaded = await Promise.all(
        newTracks.map(async track => {
          updateTrack(track.id, { uploadStatus: "uploading" });
          try {
            const session = await uploadAudio(track.file, pct => {
              updateTrack(track.id, { uploadProgress: pct });
            });
            updateTrack(track.id, {
              sessionId: session.session_id,
              uploadStatus: "completed",
              uploadProgress: 100,
            });
            return session.session_id;
          } catch (err) {
            updateTrack(track.id, {
              uploadStatus: "error",
              uploadError:
                err instanceof Error
                  ? err.message
                  : t("albumMastering.uploadFailed", "Error al subir"),
            });
            return null;
          }
        })
      );

      const sessionIds = uploaded.filter((id): id is string => id !== null);
      if (sessionIds.length === 0) {
        setPhase("idle");
        return;
      }

      setPhase("analyzing");
      await analyzeAlbum([...existingSessionIds, ...sessionIds]);
    },
    [analyzeAlbum, updateTrack, tracks, t]
  );

  const reanalyzeAlbum = useCallback(() => {
    const sessionIds = tracks
      .map(track => track.sessionId)
      .filter((id): id is string => id !== null);
    if (sessionIds.length === 0) return;
    setPhase("analyzing");
    void analyzeAlbum(sessionIds);
  }, [tracks, analyzeAlbum]);

  const runPreview = useCallback(
    async (track: AlbumTrackState) => {
      if (!track.sessionId) return;
      updateTrack(track.id, {
        previewOpen: true,
        previewStatus: "loading",
        previewError: null,
      });
      try {
        const result = await previewMix(track.sessionId);
        const [originalBlob, mixedBlob] = await Promise.all([
          fetchPreviewAudio(result.preview_original_url),
          fetchPreviewAudio(result.preview_mix_url),
        ]);
        const original = URL.createObjectURL(originalBlob);
        const mixed = URL.createObjectURL(mixedBlob);
        previewUrlsRef.current.add(original);
        previewUrlsRef.current.add(mixed);
        // Replacing an existing pair: release the previous object URLs.
        revokePreviewUrls(track.previewUrls);
        updateTrack(track.id, {
          previewStatus: "ready",
          previewUrls: {
            original,
            mixed,
            duration: result.duration_seconds,
            start: result.window_start_seconds,
          },
        });
      } catch (err) {
        updateTrack(track.id, {
          previewStatus: "error",
          previewError:
            err instanceof ApiError && err.status === 401
              ? t(
                  "errors.authenticationRequired",
                  "Your sign-in session expired or could not be restored. Sign in again to continue."
                )
              : err instanceof Error
              ? err.message
              : t(
                  "albumMastering.preview.failed",
                  "No se pudo generar la vista previa"
                ),
        });
      }
    },
    [updateTrack, revokePreviewUrls, t]
  );

  const processAlbumMaster = async () => {
    const sessionIds = tracks
      .map(track => track.sessionId)
      .filter((id): id is string => id !== null);
    if (sessionIds.length === 0) return;

    setPhase("processing");
    setError(null);

    try {
      const response = await processAlbum({
        session_ids: sessionIds,
        platform_target: platformTarget,
        target_lufs_db: albumTargetLufs ?? undefined,
        preserve_relative_dynamics: preserveDynamics,
        max_gain_adjustment_db: maxGainAdjustment,
        processing_mode: processingMode,
        output_sr: outputSr,
        output_bit_depth: outputBitDepth,
        strict_mode: strictMode,
      });

      const bySession = new Map(
        response.tracks.map(track => [track.session_id, track])
      );
      setTracks(prev =>
        prev.map(track =>
          track.sessionId && bySession.has(track.sessionId)
            ? {
                ...track,
                masteringResult: bySession.get(track.sessionId) ?? null,
              }
            : track
        )
      );
      setAlbumReport(response);
      setPhase("completed");
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 401
          ? t(
              "errors.authenticationRequired",
              "Your sign-in session expired or could not be restored. Sign in again to continue."
            )
          : err instanceof Error
          ? err.message
          : t(
              "albumMastering.errorProcess",
              "Error al masterizar el álbum"
            )
      );
      setPhase("error");
    }
  };

  const handleDownload = async () => {
    if (!albumReport) return;
    setDownloading(true);
    try {
      const blob = await downloadAlbumZip(albumReport.album_id);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `album_${albumReport.album_id}.zip`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 401
          ? t(
              "errors.authenticationRequired",
              "Your sign-in session expired or could not be restored. Sign in again to continue."
            )
          : err instanceof Error
          ? err.message
          : t("albumMastering.errorDownload", "Error al descargar")
      );
    } finally {
      setDownloading(false);
    }
  };

  const removeTrack = (id: string) => {
    revokePreviewUrls(tracks.find(track => track.id === id)?.previewUrls);
    setTracks(prev => prev.filter(track => track.id !== id));
  };

  const clearAll = () => {
    for (const track of tracks) revokePreviewUrls(track.previewUrls);
    setTracks([]);
    setAlbumReport(null);
    setAlbumTargetLufs(null);
    setPhase("idle");
    setError(null);
  };

  const triggerFileInput = () => fileInputRef.current?.click();

  const allUploaded =
    tracks.length > 0 && tracks.every(track => track.uploadStatus === "completed");
  const allAnalyzed =
    tracks.length > 0 && tracks.every(track => track.analysis !== null);
  const canProcess = allAnalyzed;
  const showSettings = tracks.some(track => track.sessionId !== null);
  const busy = phase === "uploading" || phase === "analyzing" || phase === "processing";

  return (
    <div className="flex flex-col h-full overflow-y-auto p-4 lg:p-6 gap-4">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-[var(--text-primary)] flex items-center gap-2">
            <Music size={24} className="text-[var(--accent-primary)]" />
            {t("albumMastering.title", "Mastering de Álbum / EP")}
          </h2>
          <p className="text-sm text-[var(--text-muted)] mt-1">
            {t(
              "albumMastering.subtitle",
              "Carga varios tracks, analiza el álbum completo y masteriza con targets relativos coherentes."
            )}
          </p>
        </div>
        {tracks.length > 0 && (
          <button
            onClick={clearAll}
            className="px-3 py-1.5 text-sm text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors flex items-center gap-1"
          >
            <X size={14} /> {t("albumMastering.clearAll", "Limpiar todo")}
          </button>
        )}
      </div>

      {/* Dropzone / Track List */}
      <div className="bg-[var(--surface)] border border-[var(--border)] rounded-xl overflow-hidden">
        {tracks.length === 0 && (
          <div
            className="relative p-8 lg:p-12 text-center border-2 border-dashed border-[var(--border)] rounded-xl hover:border-[var(--accent-primary)] transition-colors cursor-pointer"
            onClick={triggerFileInput}
            onDragOver={e => {
              e.preventDefault();
              e.currentTarget.classList.add(
                "border-[var(--accent-primary)]",
                "bg-[var(--surface-hover)]"
              );
            }}
            onDragLeave={e => {
              e.currentTarget.classList.remove(
                "border-[var(--accent-primary)]",
                "bg-[var(--surface-hover)]"
              );
            }}
            onDrop={e => {
              e.preventDefault();
              e.currentTarget.classList.remove(
                "border-[var(--accent-primary)]",
                "bg-[var(--surface-hover)]"
              );
              if (e.dataTransfer.files.length) handleFiles(e.dataTransfer.files);
            }}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept="audio/*"
              multiple
              className="hidden"
              onChange={e => e.target.files && handleFiles(e.target.files)}
            />
            <Upload size={48} className="mx-auto mb-4 text-[var(--text-muted)]" />
            <p className="text-lg font-medium text-[var(--text-primary)] mb-1">
              {t("albumMastering.dropTitle", "Arrastra tus tracks aquí")}
            </p>
            <p className="text-sm text-[var(--text-muted)]">
              {t(
                "albumMastering.dropHint",
                "O haz clic para seleccionar varios archivos (WAV, MP3, FLAC, OGG, M4A y más — máx 50 MB cada uno)"
              )}
            </p>
          </div>
        )}

        {tracks.length > 0 && (
          <div className="divide-y divide-[var(--border)]">
            {/* Column header */}
            <div className="flex items-center gap-3 px-4 py-3 text-[10px] font-semibold uppercase tracking-widest text-[var(--text-muted)] bg-[var(--bg-glass)]">
              <span className="w-6">#</span>
              <span className="flex-1 min-w-0">
                {t("albumMastering.columns.track", "Track")}
              </span>
              <span className="w-16 text-right">
                {t("albumMastering.columns.lufs", "LUFS")}
              </span>
              <span className="w-16 text-right">
                {t("albumMastering.columns.truePeak", "TP")}
              </span>
              <span className="w-16 text-right">
                {t("albumMastering.columns.lra", "LRA")}
              </span>
              <span className="w-20 text-right">
                {t("albumMastering.columns.target", "Target")}
              </span>
              <span className="w-24" />
            </div>

            {tracks.map((track, index) => {
              const needsMix = track.analysis?.needs_mix === true;
              return (
                <div key={track.id}>
                  <div className="flex items-center gap-3 px-4 py-3">
                    <span className="w-6 text-sm text-[var(--text-muted)]">
                      {index + 1}
                    </span>

                    <div className="flex-1 min-w-0 flex items-center gap-3">
                      {track.uploadStatus === "uploading" && (
                        <div className="w-24 h-2 bg-[var(--border)] rounded-full overflow-hidden shrink-0">
                          <div
                            className="h-full bg-[var(--accent-primary)] transition-all duration-200"
                            style={{ width: `${track.uploadProgress}%` }}
                          />
                        </div>
                      )}
                      <div className="min-w-0">
                        <p className="text-sm font-medium text-[var(--text-primary)] truncate">
                          {track.file.name}
                        </p>
                        <div className="flex items-center gap-2 flex-wrap">
                          <p className="text-[10px] text-[var(--text-muted)]">
                            {(track.file.size / 1024 / 1024).toFixed(1)} MB
                          </p>
                          {track.analysis?.recommended_path && (
                            <span
                              className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold"
                              style={{
                                background: "var(--bg-elevated)",
                                border: "1px solid var(--border-subtle)",
                                color: needsMix
                                  ? "var(--accent-primary)"
                                  : "var(--text-secondary)",
                              }}
                            >
                              {needsMix ? (
                                <Waves size={11} />
                              ) : (
                                <CheckCircle size={11} />
                              )}
                              {t(
                                routeLabelKey(track.analysis.recommended_path),
                                needsMix ? "Mezcla + master" : "Solo master"
                              )}
                            </span>
                          )}
                        </div>
                      </div>
                    </div>

                    {track.analysis ? (
                      <>
                        <span className="w-16 text-sm text-[var(--text-primary)] tabular-nums text-right">
                          {track.analysis.input_lufs_db?.toFixed(1) ?? "—"}
                        </span>
                        <span className="w-16 text-sm text-[var(--text-secondary)] tabular-nums text-right">
                          {track.analysis.input_true_peak_dbtp?.toFixed(1) ?? "—"}
                        </span>
                        <span className="w-16 text-sm text-[var(--text-secondary)] tabular-nums text-right">
                          {track.analysis.input_lra_lu?.toFixed(1) ?? "—"}
                        </span>
                        <span className="w-20 text-sm text-[var(--accent-primary)] tabular-nums text-right font-medium">
                          {track.analysis.negotiated_target_lufs_db?.toFixed(1) ?? "—"}
                        </span>
                        <div className="w-24 flex items-center justify-end gap-1">
                          {needsMix && (
                            <button
                              onClick={() => {
                                if (track.previewOpen) {
                                  updateTrack(track.id, { previewOpen: false });
                                } else if (track.previewStatus === "ready") {
                                  updateTrack(track.id, { previewOpen: true });
                                } else {
                                  void runPreview(track);
                                }
                              }}
                              className="text-[var(--text-secondary)] hover:text-[var(--accent-primary)] transition-colors p-1"
                              aria-label={t(
                                "albumMastering.preview.button",
                                "Escuchar vista previa"
                              )}
                              title={t(
                                "albumMastering.preview.button",
                                "Escuchar vista previa"
                              )}
                            >
                              <Waves size={16} />
                            </button>
                          )}
                          <button
                            onClick={() => removeTrack(track.id)}
                            className="text-[var(--text-muted)] hover:text-[var(--accent-error)] transition-colors p-1"
                            aria-label={t(
                              "albumMastering.removeTrack",
                              "Eliminar track"
                            )}
                          >
                            <X size={16} />
                          </button>
                        </div>
                      </>
                    ) : track.uploadStatus === "error" ? (
                      <>
                        <div className="w-16 text-right text-sm text-[var(--accent-error)]">
                          <AlertCircle size={14} className="inline" />
                        </div>
                        <span className="w-16" />
                        <span className="w-16" />
                        <span className="w-20" />
                        <div className="w-24 flex items-center justify-end">
                          <button
                            onClick={() => removeTrack(track.id)}
                            className="text-[var(--text-muted)] hover:text-[var(--accent-error)]"
                            aria-label={t(
                              "albumMastering.removeTrack",
                              "Eliminar track"
                            )}
                          >
                            <X size={16} />
                          </button>
                        </div>
                      </>
                    ) : (
                      <>
                        <div className="w-16 text-right text-xs text-[var(--text-muted)]">
                          {track.uploadStatus === "completed"
                            ? t("albumMastering.analyzingTrack", "Analizando…")
                            : t("albumMastering.uploading", "Subiendo…")}
                        </div>
                        <span className="w-16" />
                        <span className="w-16" />
                        <span className="w-20" />
                        <div className="w-24 flex items-center justify-end">
                          <button
                            onClick={() => removeTrack(track.id)}
                            className="text-[var(--text-muted)] hover:text-[var(--accent-error)]"
                            aria-label={t(
                              "albumMastering.removeTrack",
                              "Eliminar track"
                            )}
                          >
                            <X size={16} />
                          </button>
                        </div>
                      </>
                    )}
                  </div>

                  {track.uploadStatus === "error" && track.uploadError && (
                    <p className="px-4 pb-3 -mt-1 text-xs text-[var(--accent-error)]">
                      {t(
                        "albumMastering.uploadError",
                        { message: track.uploadError },
                        "Error: {message}"
                      )}
                    </p>
                  )}

                  {track.previewOpen && (
                    <div className="px-4 pb-4">
                      {track.previewStatus === "loading" && (
                        <p className="flex items-center gap-2 text-xs text-[var(--text-muted)]">
                          <Loader2 size={14} className="animate-spin" />
                          {t(
                            "albumMastering.preview.loading",
                            "Renderizando vista previa…"
                          )}
                        </p>
                      )}
                      {track.previewStatus === "error" && (
                        <p className="text-xs text-[var(--accent-error)]">
                          {track.previewError ??
                            t(
                              "albumMastering.preview.failed",
                              "No se pudo generar la vista previa"
                            )}
                        </p>
                      )}
                      {track.previewStatus === "ready" && track.previewUrls && (
                        <>
                          <p className="mb-2 text-[11px] text-[var(--text-muted)]">
                            {t(
                              "albumMastering.preview.window",
                              {
                                start: formatSeconds(track.previewUrls.start),
                                end: formatSeconds(
                                  track.previewUrls.start +
                                    track.previewUrls.duration
                                ),
                              },
                              "Pasaje más denso: {start}–{end}"
                            )}
                          </p>
                          <MixWaveformAB
                            originalUrl={track.previewUrls.original}
                            mixedUrl={track.previewUrls.mixed}
                            mixedDuration={track.previewUrls.duration}
                            hasMix
                            mixedLabel={t(
                              "albumMastering.preview.mixedLabel",
                              "Vista previa de mezcla"
                            )}
                            originalLabel={t(
                              "albumMastering.preview.originalLabel",
                              "Original (misma ventana)"
                            )}
                          />
                        </>
                      )}
                    </div>
                  )}
                </div>
              );
            })}

            <div className="px-4 py-3">
              <button
                onClick={triggerFileInput}
                className="w-full flex items-center justify-center gap-2 px-4 py-3 border-2 border-dashed border-[var(--border)] rounded-lg text-[var(--text-secondary)] hover:border-[var(--accent-primary)] hover:text-[var(--accent-primary)] transition-colors"
              >
                <Plus size={18} /> {t("albumMastering.addMore", "Agregar más tracks")}
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Album Settings Panel */}
      {showSettings && (
        <div className="bg-[var(--surface)] border border-[var(--border)] rounded-xl p-4 lg:p-6 space-y-4">
          <h3 className="font-semibold text-[var(--text-primary)] flex items-center gap-2">
            <Settings size={20} className="text-[var(--accent-primary)]" />
            {t("albumMastering.settingsTitle", "Configuración del álbum")}
          </h3>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <div>
              <label className="block text-[11px] font-medium text-[var(--text-muted)] uppercase tracking-wide mb-1">
                {t("albumMastering.platformTarget", "Plataforma destino")}
              </label>
              <select
                value={platformTarget}
                onChange={e =>
                  setPlatformTarget(e.target.value as typeof platformTarget)
                }
                className="w-full px-3 py-2 bg-[var(--bg-primary)] border border-[var(--border)] rounded-lg text-sm text-[var(--text-primary)] focus:outline-none focus:border-[var(--accent-primary)]"
              >
                <option value="spotify">
                  {t("albumMastering.platform.spotify", "Spotify (-14 LUFS, -1.0 dBTP)")}
                </option>
                <option value="apple_music">
                  {t("albumMastering.platform.appleMusic", "Apple Music (-16 LUFS, -1.0 dBTP)")}
                </option>
                <option value="youtube">
                  {t("albumMastering.platform.youtube", "YouTube (-13 LUFS, -1.0 dBTP)")}
                </option>
                <option value="tidal">
                  {t("albumMastering.platform.tidal", "Tidal (-14 LUFS, -1.0 dBTP)")}
                </option>
                <option value="custom">
                  {t("albumMastering.platform.custom", "Personalizado")}
                </option>
              </select>
            </div>

            <div>
              <label className="block text-[11px] font-medium text-[var(--text-muted)] uppercase tracking-wide mb-1">
                {t("albumMastering.albumTarget", "Target LUFS del álbum")}
              </label>
              <div className="flex items-center gap-2">
                <input
                  type="number"
                  step="0.5"
                  min="-24"
                  max="-6"
                  value={albumTargetLufs ?? ""}
                  onChange={e =>
                    setAlbumTargetLufs(
                      e.target.value ? parseFloat(e.target.value) : null
                    )
                  }
                  placeholder={t(
                    "albumMastering.albumTargetPlaceholder",
                    "Auto (mediana)"
                  )}
                  className="flex-1 px-3 py-2 bg-[var(--bg-primary)] border border-[var(--border)] rounded-lg text-sm text-[var(--text-primary)] focus:outline-none focus:border-[var(--accent-primary)]"
                />
                <span className="text-sm text-[var(--text-muted)]">LUFS</span>
              </div>
            </div>

            <div>
              <label className="block text-[11px] font-medium text-[var(--text-muted)] uppercase tracking-wide mb-1">
                {t("albumMastering.maxGain", "Ajuste máximo de gain")}
              </label>
              <div className="flex items-center gap-2">
                <input
                  type="number"
                  step="0.5"
                  min="0"
                  max="2"
                  value={maxGainAdjustment}
                  onChange={e => setMaxGainAdjustment(parseFloat(e.target.value) || 0)}
                  className="flex-1 px-3 py-2 bg-[var(--bg-primary)] border border-[var(--border)] rounded-lg text-sm text-[var(--text-primary)] focus:outline-none focus:border-[var(--accent-primary)]"
                />
                <span className="text-sm text-[var(--text-muted)]">dB</span>
              </div>
            </div>

            <div className="flex items-end">
              <label className="flex items-center gap-2 cursor-pointer w-full">
                <input
                  type="checkbox"
                  checked={preserveDynamics}
                  onChange={e => setPreserveDynamics(e.target.checked)}
                  className="w-4 h-4 accent-[var(--accent-primary)] border-[var(--border)] rounded"
                />
                <span className="text-sm text-[var(--text-primary)]">
                  {t(
                    "albumMastering.preserveDynamics",
                    "Preservar dinámica relativa"
                  )}
                </span>
              </label>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 pt-2 border-t border-[var(--border)]">
            <div>
              <label className="block text-[11px] font-medium text-[var(--text-muted)] uppercase tracking-wide mb-1">
                {t("albumMastering.processingMode", "Modo de procesamiento")}
              </label>
              <select
                value={processingMode}
                onChange={e =>
                  setProcessingMode(e.target.value as typeof processingMode)
                }
                className="w-full px-3 py-2 bg-[var(--bg-primary)] border border-[var(--border)] rounded-lg text-sm text-[var(--text-primary)] focus:outline-none focus:border-[var(--accent-primary)]"
              >
                <option value="master">
                  {t(
                    "albumMastering.processingModes.master",
                    "Master (DSP completo)"
                  )}
                </option>
                <option value="transparent">
                  {t(
                    "albumMastering.processingModes.transparent",
                    "Transparente (solo gain/LUFS/TP)"
                  )}
                </option>
              </select>
            </div>

            <div>
              <label className="block text-[11px] font-medium text-[var(--text-muted)] uppercase tracking-wide mb-1">
                {t("albumMastering.outputSr", "Sample rate de salida")}
              </label>
              <select
                value={outputSr}
                onChange={e => setOutputSr(e.target.value as typeof outputSr)}
                className="w-full px-3 py-2 bg-[var(--bg-primary)] border border-[var(--border)] rounded-lg text-sm text-[var(--text-primary)] focus:outline-none focus:border-[var(--accent-primary)]"
              >
                <option value="same_as_input">
                  {t("albumMastering.outputSrSame", "Igual al original")}
                </option>
                <option value="44100">44.1 kHz</option>
                <option value="48000">48 kHz</option>
                <option value="96000">96 kHz</option>
              </select>
            </div>

            <div>
              <label className="block text-[11px] font-medium text-[var(--text-muted)] uppercase tracking-wide mb-1">
                {t("albumMastering.outputBitDepth", "Profundidad de bits")}
              </label>
              <select
                value={outputBitDepth}
                onChange={e =>
                  setOutputBitDepth(parseInt(e.target.value) as 16 | 24 | 32)
                }
                className="w-full px-3 py-2 bg-[var(--bg-primary)] border border-[var(--border)] rounded-lg text-sm text-[var(--text-primary)] focus:outline-none focus:border-[var(--accent-primary)]"
              >
                <option value="16">
                  {t("albumMastering.bitDepth16", "16-bit (con dither)")}
                </option>
                <option value="24">{t("albumMastering.bitDepth24", "24-bit")}</option>
                <option value="32">
                  {t("albumMastering.bitDepth32", "32-bit float")}
                </option>
              </select>
            </div>
          </div>

          <div className="flex items-center gap-2 pt-2">
            <input
              type="checkbox"
              id="strict-mode"
              checked={strictMode}
              onChange={e => setStrictMode(e.target.checked)}
              className="w-4 h-4 accent-[var(--accent-primary)] border-[var(--border)] rounded"
            />
            <label
              htmlFor="strict-mode"
              className="text-sm text-[var(--text-secondary)]"
            >
              {t(
                "albumMastering.strictMode",
                "Modo estricto (rechaza tracks con clipping/TP alto)"
              )}
            </label>
          </div>
        </div>
      )}

      {/* Analyze / Recalculate */}
      {allUploaded && phase !== "analyzing" && phase !== "processing" && (
        <div className="flex flex-wrap items-center gap-3">
          {!allAnalyzed && (
            <button
              onClick={reanalyzeAlbum}
              className="px-6 py-3 bg-[var(--accent-primary)] text-[var(--bg-primary)] font-semibold rounded-lg hover:brightness-110 transition-all disabled:opacity-50 flex items-center justify-center gap-2"
            >
              <Music size={18} />
              {t("albumMastering.analyze", "Analizar álbum")}
            </button>
          )}
          {allAnalyzed && (
            <button
              onClick={reanalyzeAlbum}
              className="px-4 py-2 text-sm text-[var(--text-secondary)] border border-[var(--border)] rounded-lg hover:border-[var(--accent-primary)] hover:text-[var(--accent-primary)] transition-colors flex items-center justify-center gap-2"
            >
              <Settings size={15} />
              {t("albumMastering.reanalyze", "Recalcular targets")}
            </button>
          )}
        </div>
      )}

      {phase === "analyzing" && (
        <p className="flex items-center gap-2 text-sm text-[var(--text-muted)]">
          <Loader2 size={16} className="animate-spin" />
          {t("albumMastering.analyzing", "Analizando…")}
        </p>
      )}

      {/* Process */}
      {canProcess && (
        <button
          onClick={processAlbumMaster}
          disabled={busy}
          className="w-full sm:w-auto px-6 py-3 bg-[var(--accent-primary)] text-[var(--bg-primary)] font-semibold rounded-lg hover:brightness-110 transition-all disabled:opacity-50 flex items-center justify-center gap-2"
        >
          {phase === "processing" ? (
            <Loader2 size={18} className="animate-spin" />
          ) : (
            <Waves size={18} />
          )}
          {phase === "processing"
            ? t("albumMastering.processing", "Masterizando el álbum…")
            : t("albumMastering.process", "Masterizar álbum")}
        </button>
      )}

      {/* Indeterminate progress: the backend answers once with every track,
          so there is no honest per-track percentage to show. */}
      {phase === "processing" && (
        <div className="space-y-2">
          <div className="w-full h-2 bg-[var(--border)] rounded-full overflow-hidden">
            <div className="h-full w-full bg-[var(--accent-primary)] animate-pulse" />
          </div>
          <p className="text-xs text-[var(--text-muted)]">
            {t(
              "albumMastering.processingHint",
              { count: tracks.length },
              "{count} tracks en proceso. Esto puede tardar varios minutos."
            )}
          </p>
        </div>
      )}

      {/* Error Display */}
      {error && (
        <div className="p-4 bg-[var(--accent-error)]/10 border border-[var(--accent-error)]/30 rounded-lg flex items-start gap-3">
          <AlertCircle size={20} className="text-[var(--accent-error)] mt-0.5" />
          <div>
            <p className="font-medium text-[var(--accent-error)]">
              {t("albumMastering.errorTitle", "Error")}
            </p>
            <p className="text-sm text-[var(--text-secondary)]">{error}</p>
          </div>
        </div>
      )}

      {/* Results / Download */}
      {phase === "completed" && albumReport && (
        <div className="bg-[var(--surface)] border border-[var(--border)] rounded-xl p-4 lg:p-6 space-y-4 animate-fade-up">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div>
              <h3 className="text-lg font-semibold text-[var(--text-primary)] flex items-center gap-2">
                <CheckCircle size={22} className="text-[var(--accent-primary)]" />
                {t(
                  "albumMastering.resultsTitle",
                  "Álbum masterizado correctamente"
                )}
              </h3>
              <p className="text-sm text-[var(--text-muted)] mt-1">
                {t(
                  "albumMastering.resultsSummary",
                  {
                    count: albumReport.tracks.length,
                    lufs:
                      albumReport.target_base_lufs_db?.toFixed(1) ?? "—",
                    lra: albumReport.lra_median_lu?.toFixed(1) ?? "—",
                  },
                  "{count} tracks · Target LUFS del álbum: {lufs} · LRA mediana: {lra}"
                )}
              </p>
            </div>
            <button
              onClick={handleDownload}
              disabled={downloading}
              className="px-6 py-3 bg-[var(--accent-primary)] text-[var(--bg-primary)] font-semibold rounded-lg hover:brightness-110 transition-all disabled:opacity-50 flex items-center gap-2"
            >
              {downloading ? (
                <Loader2 size={18} className="animate-spin" />
              ) : (
                <Download size={18} />
              )}
              {downloading
                ? t("albumMastering.downloading", "Descargando…")
                : t("albumMastering.downloadZip", "Descargar ZIP")}
            </button>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-[10px] font-semibold uppercase tracking-widest text-[var(--text-muted)] border-b border-[var(--border)]">
                  <th className="pb-2">#</th>
                  <th className="pb-2">
                    {t("albumMastering.columns.track", "Track")}
                  </th>
                  <th className="pb-2">
                    {t("albumMastering.route.label", "Proceso")}
                  </th>
                  <th className="pb-2 text-right">
                    {t("albumMastering.table.target", "Target LUFS")}
                  </th>
                  <th className="pb-2 text-right">
                    {t("albumMastering.table.output", "LUFS de salida")}
                  </th>
                  <th className="pb-2 text-right">
                    {t("albumMastering.table.gain", "Gain")}
                  </th>
                  <th className="pb-2 text-right">
                    {t("albumMastering.table.truePeak", "TP de salida")}
                  </th>
                  <th className="pb-2">
                    {t("albumMastering.table.status", "Estado")}
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border)]">
                {albumReport.tracks.map((track, index) => {
                  const sessionTrack = tracks.find(
                    item => item.sessionId === track.session_id
                  );
                  return (
                    <tr key={track.session_id} className="hover:bg-[var(--surface-hover)]">
                      <td className="py-3 text-[var(--text-muted)]">{index + 1}</td>
                      <td className="py-3 font-medium text-[var(--text-primary)]">
                        {sessionTrack?.file.name ??
                          track.original_filename ??
                          `Track ${index + 1}`}
                      </td>
                      <td className="py-3">
                        <span
                          className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold"
                          style={{
                            background: "var(--bg-elevated)",
                            border: "1px solid var(--border-subtle)",
                            color:
                              track.route === "mix_then_master"
                                ? "var(--accent-primary)"
                                : "var(--text-secondary)",
                          }}
                        >
                          {track.route === "mix_then_master" ? (
                            <Waves size={11} />
                          ) : (
                            <CheckCircle size={11} />
                          )}
                          {t(
                            routeLabelKey(track.route),
                            track.route === "mix_then_master"
                              ? "Mezcla + master"
                              : "Solo master"
                          )}
                        </span>
                      </td>
                      <td className="py-3 text-right tabular-nums text-[var(--text-secondary)]">
                        {track.negotiated_target_lufs_db?.toFixed(1) ?? "—"}
                      </td>
                      <td className="py-3 text-right tabular-nums text-[var(--text-primary)] font-medium">
                        {track.output_lufs_db?.toFixed(1) ?? "—"}
                      </td>
                      <td className="py-3 text-right tabular-nums">
                        <span
                          className={
                            track.lufs_deviation_db !== null &&
                            track.lufs_deviation_db > 0
                              ? "text-[var(--accent-primary)]"
                              : track.lufs_deviation_db !== null &&
                                track.lufs_deviation_db < 0
                              ? "text-[var(--accent-error)]"
                              : "text-[var(--text-muted)]"
                          }
                        >
                          {track.lufs_deviation_db !== null
                            ? (track.lufs_deviation_db >= 0 ? "+" : "") +
                              track.lufs_deviation_db.toFixed(1)
                            : "—"}{" "}
                          dB
                        </span>
                      </td>
                      <td className="py-3 text-right tabular-nums text-[var(--text-secondary)]">
                        {track.output_true_peak_dbtp?.toFixed(2) ?? "—"}
                      </td>
                      <td className="py-3">
                        {!track.within_tolerance ? (
                          <span className="text-[var(--accent-error)] flex items-center gap-1">
                            <AlertCircle size={12} />{" "}
                            {track.warnings[0] ??
                              t("albumMastering.statusWarning", "Revisar")}
                          </span>
                        ) : (
                          <span className="text-[var(--accent-primary)] flex items-center gap-1">
                            <CheckCircle size={12} />{" "}
                            {t("albumMastering.statusOk", "OK")}
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-4 bg-[var(--bg-glass)] rounded-lg">
            <div className="text-center">
              <p className="text-2xl font-bold text-[var(--accent-primary)] tabular-nums">
                {albumReport.target_base_lufs_db?.toFixed(1) ?? "—"}
              </p>
              <p className="text-[11px] text-[var(--text-muted)] uppercase tracking-wide">
                {t("albumMastering.summary.target", "Target LUFS")}
              </p>
            </div>
            <div className="text-center">
              <p className="text-2xl font-bold text-[var(--text-primary)] tabular-nums">
                {albumReport.lra_median_lu?.toFixed(1) ?? "—"}
              </p>
              <p className="text-[11px] text-[var(--text-muted)] uppercase tracking-wide">
                {t("albumMastering.summary.lra", "LRA mediana")}
              </p>
            </div>
            <div className="text-center">
              <p className="text-2xl font-bold text-[var(--text-primary)] tabular-nums">
                {albumReport.tracks.length}
              </p>
              <p className="text-[11px] text-[var(--text-muted)] uppercase tracking-wide">
                {t("albumMastering.summary.tracks", "Tracks")}
              </p>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
