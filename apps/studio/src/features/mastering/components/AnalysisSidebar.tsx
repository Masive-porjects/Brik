"use client";

import { useOptionalMastering } from "../context/MasteringContext";
import dynamic from "next/dynamic";
import { ChevronRight } from "lucide-react";
import StereoField from "@/presentation/components/StereoField";
import ShareCard from "@/presentation/components/ShareCard";
import DropZone from "@/presentation/components/DropZone";
import type { SessionData } from "@/lib/api";
import { playerSources } from "@/features/mastering/studioBackend";
import { isPresetCompleted } from "@/lib/audioUtils";
import type { MasteringTab } from "@/presentation/components/dock/types";
import { useTranslation } from "@/i18n/useTranslation";
import { useHasFullAccess } from "@/features/auth/hooks/useHasFullAccess";
import { PremiumLock } from "@/presentation/components/ui/PremiumLock";

// Loaded on demand like the canvas panels (Bloque 5C F).
const AnalysisPanel = dynamic(() => import("@/presentation/components/AnalysisPanel"), {
  loading: () => <div className="min-h-[240px]" aria-busy="true" />,
});

interface AnalysisSidebarProps {
  open: boolean;
  onClose: () => void;
  currentTab: MasteringTab | null;
  onSelectTab: (tab: MasteringTab) => void;
  session: SessionData | null;
  activePresetId: string | null;
  onDownload: (format: "wav" | "mp3") => void;
  onFileSelected: (file: File) => void;
  onError: (title: string, message: string) => void;
  loading: boolean;
  isDownloading: boolean;
}

export default function AnalysisSidebar({
  open,
  onClose,
  currentTab,
  onSelectTab,
  session,
  activePresetId,
  onDownload,
  onFileSelected,
  onError,
  loading,
  isDownloading,
}: AnalysisSidebarProps) {
  const { t } = useTranslation();
  // The genre is editable on a project session only (the change is kept on the project).
  const mastering = useOptionalMastering();
  const onGenreChange = session?.project_id ? mastering?.handleGenreChange : undefined;
  // Downloads are for admins only (role gating S3): a common user sees them
  // locked, with a "premium users only" note. The share card stays.
  const canDownload = useHasFullAccess();

  return (
    <aside
      // Below lg the panel floats over the workspace instead of squeezing it
      // (tablets: 768-1023 px); from lg it sits beside it.
      className={`absolute inset-y-0 right-0 z-30 shadow-2xl lg:static lg:z-auto lg:shadow-none shrink-0 border-l border-[var(--border-subtle)] bg-[var(--bg-app)]/95 lg:bg-[var(--bg-app)]/80 backdrop-blur-md transition-all duration-300 ease-out overflow-hidden ${
        open ? "w-80 2xl:w-96" : "w-0 border-l-0"
      }`}
    >
      <div className="w-80 2xl:w-96 h-full flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 border-b border-[var(--border-subtle)] shrink-0">
          <span className="text-[10px] font-semibold text-[var(--text-muted)] uppercase tracking-widest">
            {t("report.panelTitle", "Panel de Análisis")}
          </span>
          <button
            onClick={onClose}
            aria-label={t("common.close", "Cerrar")}
            className="w-6 h-6 rounded-md hover:bg-[var(--surface-hover)] flex items-center justify-center text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-all cursor-pointer"
          >
            <ChevronRight size={14} />
          </button>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-4 pb-dock space-y-4">
          {currentTab === "analysis" ? (
            <>
              <AnalysisPanel
                analysis={session?.analysis ?? null}
                presetId={activePresetId ?? undefined}
                masterResult={session?.master_result ?? null}
                validation={session?.validation ?? null}
                onGenreChange={onGenreChange}
              />

              {/* Botones de Descarga */}
              {session?.mastered_path && (
                <div className="space-y-2">
                  <p className="text-[10px] text-[var(--text-muted)] uppercase tracking-widest">
                    {t("common.download", "Descargar")}
                  </p>
                  <div className="flex gap-2">
                    <PremiumLock locked={!canDownload}>
                    <button
                      onClick={() => onDownload("wav")}
                      disabled={isDownloading}
                      className="flex-1 py-2.5 rounded-lg text-xs font-medium text-center transition-all border border-[var(--border-subtle)]"
                      style={{
                        background: isDownloading
                          ? "rgba(98, 126, 132, 0.12)"
                          : "var(--surface-hover)",
                        color: isDownloading
                          ? "var(--text-muted)"
                          : "var(--text-secondary)",
                        borderColor: isDownloading
                          ? "rgba(98, 126, 132, 0.25)"
                          : "var(--border-subtle)",
                      }}
                    >
                      {isDownloading ? (
                        <span className="flex items-center justify-center gap-1">
                          <svg className="animate-spin h-3.5 w-3.5" viewBox="0 0 24 24" fill="none">
                            <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                            <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                          </svg>
                          {t("common.downloading")}
                        </span>
                      ) : (
                        "WAV"
                      )}
                    </button>
                    </PremiumLock>
                    <PremiumLock locked={!canDownload}>
                    <button
                      onClick={() => onDownload("mp3")}
                      disabled={isDownloading}
                      className="flex-1 py-2.5 rounded-lg text-xs font-medium text-center transition-all border border-[var(--border-subtle)]"
                      style={{
                        background: isDownloading
                          ? "rgba(98, 126, 132, 0.12)"
                          : "var(--surface-hover)",
                        color: isDownloading
                          ? "var(--text-muted)"
                          : "var(--text-secondary)",
                        borderColor: isDownloading
                          ? "rgba(98, 126, 132, 0.25)"
                          : "var(--border-subtle)",
                      }}
                    >
                      {isDownloading ? (
                        <span className="flex items-center justify-center gap-1">
                          <svg className="animate-spin h-3.5 w-3.5" viewBox="0 0 24 24" fill="none">
                            <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                            <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                          </svg>
                          {t("common.downloading")}
                        </span>
                      ) : (
                        "MP3"
                      )}
                    </button>
                    </PremiumLock>
                    <ShareCard
                      sessionId={session.session_id}
                      originalPath={session.original_path}
                      presetId={activePresetId}
                      analysis={session.analysis}
                      masterResult={session.master_result ?? null}
                    />
                  </div>
                </div>
              )}
            </>
          ) : currentTab === "stereo" ? (
            <>
              {session && isPresetCompleted(session, activePresetId) ? (
                <StereoField audioUrl={playerSources(session, activePresetId).mastered} />
              ) : (
                <div className="rounded-xl border border-dashed border-[var(--border-subtle)] p-4 text-center">
                  <p className="text-xs leading-relaxed text-[var(--text-muted)]">
                    {t(
                      "stereo.needMasteredFirst",
                      "Primero necesitas masterizar un track para ver el campo estéreo.",
                    )}
                  </p>
                </div>
              )}
            </>
          ) : (
            <div className="rounded-xl border border-dashed border-[var(--border-subtle)] p-4 text-center">
              <p className="text-xs leading-relaxed text-[var(--text-muted)]">
                {t("analysis.dockHintPrefix", "Abre el módulo")}{" "}
                <span className="text-[var(--text-secondary)]">
                  {t("nav.analysis", "Análisis")}
                </span>{" "}
                {t(
                  "analysis.dockHintSuffix",
                  "desde el dock para ver los resultados y descargar tu master.",
                )}
              </p>
              <button
                onClick={() => onSelectTab("analysis")}
                className="mt-2 text-xs font-medium text-[var(--accent-primary)] hover:underline cursor-pointer"
              >
                {t("analysis.openAnalysisShort", "Abrir Análisis")}
              </button>
            </div>
          )}

          {/* Subir otro track */}
          <div>
            <p className="text-[10px] text-[var(--text-muted)] uppercase tracking-widest mb-2">
              {t("upload.uploadAnother", "Subir otro track")}
            </p>
            <DropZone
              onFileSelected={onFileSelected}
              onError={onError}
              disabled={loading}
              compact
            />
          </div>
        </div>
      </div>
    </aside>
  );
}
