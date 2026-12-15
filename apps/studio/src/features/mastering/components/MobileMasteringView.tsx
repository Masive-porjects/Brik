"use client";

import { motion } from "framer-motion";
import { fadeUp } from "@/shared/motion";
import Player from "@/presentation/components/Player";
import MobilePresetStrip from "@/presentation/components/MobilePresetStrip";
import MixGateNotice, {
  type MixGateState,
} from "@/presentation/components/MixGateNotice";
import type { MasteringParameters, SessionData } from "@/lib/api";
import { playerSources } from "@/features/mastering/studioBackend";
import type { MasteringTab } from "@/presentation/components/dock/types";
import { useTranslation } from "@/i18n/useTranslation";
import { LoudnessShortfallNote } from "@/features/mastering/components/LoudnessShortfallNote";
import FloatingReportCard from "@/presentation/components/FloatingReportCard";
import { useHasFullAccess } from "@/features/auth/hooks/useHasFullAccess";
import { PremiumLock } from "@/presentation/components/ui/PremiumLock";
import { useMobileShell } from "@/shared/hooks/useMobileShell";
import { PLAYER_STRIP_KEY, useSessionFlag } from "@/shared/hooks/useSessionFlag";

interface MobileMasteringViewProps {
  session: SessionData | null;
  currentTab: MasteringTab | null;
  sheetTab: MasteringTab | null;
  setCurrentTab: (tab: MasteringTab | null) => void;
  activePresetId: string | null;
  processing: boolean;
  masterBurst: number;
  error: string | null;
  onPresetSelect: (p: MasteringParameters, id?: string) => Promise<void>;
  onProcess: () => Promise<void>;
  onDownload: (format: "wav" | "mp3") => void;
  isDownloading: boolean;
  renderTabContent: (tab: MasteringTab) => React.ReactNode;
  /** Gate de mezcla (T4): aviso accionable sobre el botón de masterizar.
   *  En mobile el CTA abre el tab de mezcla, que en esta vista se llama igual
   *  que en desktop ("mezcla"). */
  mixGate?: MixGateState;
  /** The 30 s preset trial (preview-30s T3c), already gated by the page with
   *  the same condition as on desktop; null or absent shows nothing. */
  previewPanel?: React.ReactNode;
}

export default function MobileMasteringView({
  session,
  currentTab,
  setCurrentTab,
  activePresetId,
  processing,
  masterBurst,
  error,
  onPresetSelect,
  onProcess,
  onDownload,
  isDownloading,
  renderTabContent,
  mixGate,
  previewPanel,
}: MobileMasteringViewProps) {
  const { t } = useTranslation();
  // Downloads are for admins only (role gating S3): a common user sees them
  // locked, with a "premium users only" note. Playback stays for everyone.
  const canDownload = useHasFullAccess();
  const sources = session ? playerSources(session, activePresetId) : null;
  // Mobile shell (S6): flow actions stack in the scroll column instead of
  // floating over it; pb-dock keeps them clear of the bottom bar.
  const mobileShell = useMobileShell();
  // A player folded earlier in the session (S4) arrives as the slim strip.
  const [playerStripFolded] = useSessionFlag(PLAYER_STRIP_KEY);
  const placeholderHeight = mobileShell && playerStripFolded ? "h-16" : "h-41";
  const backToFlowLabel = t("common.backToMainFlow", "← Volver al flujo principal");
  const backToFlow = () => setCurrentTab("modules");

  return (
    /* Short phones (≤740px tall): the player, report and content scroll as one
       column, otherwise the dock clearance leaves no room for the content. */
    <div className="flex flex-1 w-full min-h-0 flex-col overflow-hidden [@media(max-height:740px)]:overflow-y-auto">
      {/* Player en la parte superior — siempre visible cuando hay sesión cargada */}
      <div className="relative z-[1] w-full shrink-0 px-3 sm:px-4 mt-2 pt-2 pb-1">
        {session ? (
          <Player
            originalUrl={sources?.original ?? null}
            masteredUrl={sources?.mastered ?? null}
            disabled={processing}
            presetId={activePresetId ?? undefined}
            studio={sources?.studio}
            burstSignal={masterBurst}
          />
        ) : (
          // The Player's height on a phone (164 px), held while the session
          // loads so its arrival does not push the studio down (Bloque 4B U3).
          <div data-testid="player-placeholder" aria-hidden="true" className={placeholderHeight} />
        )}
      </div>

      {/* The master's report and why it may sit under its target (Bloque 5B
          review H1): in the flow under the player, as on desktop. */}
      {session?.mastering_report && (
        <div className="relative z-[1] w-full shrink-0 space-y-1.5 px-3 pb-1 sm:px-4">
          <LoudnessShortfallNote report={session.mastering_report} />
          <FloatingReportCard
            report={session.mastering_report}
            mode={session.parameters?.processing_mode ?? "master"}
            platform={session.parameters?.platform_target ?? null}
          />
        </div>
      )}

      {/* Contenido móvil según pestaña activa o flujo predeterminado */}
      {currentTab !== null && currentTab !== "modules" ? (
        <div className="relative z-[1] w-full flex-1 overflow-y-auto px-3 sm:px-4 pt-3 pb-dock [@media(max-height:740px)]:flex-none [@media(max-height:740px)]:overflow-visible">
          {renderTabContent(currentTab)}
          {mobileShell && (
            <button
              type="button"
              onClick={backToFlow}
              className="mt-4 flex w-full min-h-11 items-center justify-center rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-glass-elevated)] px-4 text-sm font-medium text-[var(--text-secondary)] backdrop-blur-2xl transition-colors hover:text-[var(--text-primary)]"
            >
              {backToFlowLabel}
            </button>
          )}
        </div>
      ) : (
        <div className="relative z-[1] w-full flex-1 overflow-y-auto px-3 sm:px-4 pt-3 pb-dock [@media(max-height:740px)]:flex-none [@media(max-height:740px)]:overflow-visible">
          {/* Banner de error */}
          {error && (
            <motion.div className="mb-3" {...fadeUp(0)}>
              <div
                className="p-3 rounded-xl text-xs"
                style={{
                  background: "rgba(220, 38, 38, 0.08)",
                  border: "1px solid rgba(220, 38, 38, 0.2)",
                  color: "var(--accent-error)",
                }}
              >
                {error}
              </div>
            </motion.div>
          )}

          {/* Selector horizontal de presets */}
          <div className="mb-4">
            <MobilePresetStrip
              activePresetId={activePresetId}
              onSelect={onPresetSelect}
              disabled={processing}
            />
          </div>

          {/* Gate de mezcla (T4): mismo banner que en desktop, sobre el botón
              de masterizar (ver `MixGateNotice`). */}
          <MixGateNotice gate={mixGate} className="mb-3" />

          {/* Botón prominente de procesamiento */}
          <button
            onClick={onProcess}
            disabled={processing || !session}
            className="w-full py-3.5 rounded-2xl text-sm font-semibold
              transition-all duration-300 ease-out
              disabled:opacity-40 disabled:cursor-not-allowed
              hover:brightness-110 active:scale-[0.98]"
            style={{
              background: processing
                ? "rgba(98, 126, 132, 0.06)"
                : "linear-gradient(135deg, rgba(98,126,132,0.2), rgba(98,126,132,0.08))",
              border: "1px solid rgba(98,126,132,0.25)",
              color: "var(--accent-primary)",
            }}
          >
            {processing ? (
              <span className="flex items-center justify-center gap-2">
                <svg className="animate-spin h-4 w-4" viewBox="0 0 24 24" fill="none">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                </svg>
                {t("common.processing", "Procesando audio...")}
              </span>
            ) : (
              t("mastering.processWithPreset", "Procesar con este preset")
            )}
          </button>

          {/* Botones de descarga */}
          {session?.mastered_path && (
            <div className="mt-4 space-y-2">
              <p className="text-[10px] text-[var(--text-muted)] uppercase tracking-widest text-center">
                {t("mastering.downloadMaster", "Descargar master")}
              </p>
              <div className="flex gap-2">
                <PremiumLock locked={!canDownload}>
                <button
                  onClick={() => onDownload("wav")}
                  disabled={isDownloading}
                  className="flex-1 py-2.5 rounded-xl text-xs font-medium text-center transition-all border border-[var(--border-subtle)]"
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
                    "WAV (24-bit)"
                  )}
                </button>
                </PremiumLock>
                <PremiumLock locked={!canDownload}>
                <button
                  onClick={() => onDownload("mp3")}
                  disabled={isDownloading}
                  className="flex-1 py-2.5 rounded-xl text-xs font-medium text-center transition-all border border-[var(--border-subtle)]"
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
                    "MP3 (320kbps)"
                  )}
                </button>
                </PremiumLock>
              </div>
            </div>
          )}

          {/* 30 s preset trial: inside the scroll column, under the main
              actions, so it never pushes them out of reach. */}
          {previewPanel && (
            <div data-testid="mobile-preview-slot" className="mt-4">
              {previewPanel}
            </div>
          )}

          {/* Resumen de análisis compacto */}
          {session?.analysis && (
            <div
              className="mt-4 p-3 rounded-xl"
              style={{
                background: "var(--bg-glass)",
                border: "1px solid var(--border-subtle)",
                backdropFilter: "blur(12px)",
                WebkitBackdropFilter: "blur(12px)",
              }}
            >
              <p className="text-[10px] text-[var(--text-muted)] uppercase tracking-widest mb-2">
                {t("nav.analysis", "Análisis")}
              </p>
              <div className="grid grid-cols-3 gap-2 text-center">
                <div className="min-w-0">
                  <p className="text-xs font-mono text-[var(--text-primary)]">
                    {session.analysis.integrated_lufs.toFixed(1)}
                  </p>
                  <p className="text-[9px] text-[var(--text-muted)]">LUFS</p>
                </div>
                <div className="min-w-0">
                  <p className="text-xs font-mono text-[var(--text-primary)]">
                    {session.analysis.tempo_bpm.toFixed(0)}
                  </p>
                  <p className="text-[9px] text-[var(--text-muted)]">BPM</p>
                </div>
                <div className="min-w-0">
                  <p className="text-xs font-mono text-[var(--text-primary)] truncate">
                    {session.analysis.detected_genre !== "other"
                      ? session.analysis.detected_genre.replace("_", " ")
                      : "—"}
                  </p>
                  <p className="text-[9px] text-[var(--text-muted)]">
                    {t("report.genre", "Género")}
                  </p>
                </div>
              </div>
              {session.analysis.is_already_mastered && (
                <div
                  className="mt-2 p-2 rounded-lg text-[10px] leading-relaxed"
                  style={{
                    background: "rgba(255,159,10,0.08)",
                    border: "1px solid rgba(255,159,10,0.2)",
                    color: "var(--accent-warning)",
                  }}
                >
                  ⚠️ {t("report.alreadyMasteredNotice", "Audio ya masterizado — riesgo de sobremasterización")}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Botón flotante para regresar al flujo principal */}
      {!mobileShell && currentTab !== null && currentTab !== "modules" && (
        <button
          onClick={backToFlow}
          className="fixed bottom-36 sm:bottom-24 left-1/2 -translate-x-1/2 z-40 w-max max-w-[calc(100vw-2rem)]
            px-4 py-2 rounded-full text-xs font-medium
            bg-[var(--bg-glass-elevated)] border border-[var(--border-strong)]
            text-[var(--text-secondary)] hover:text-[var(--text-primary)]
            shadow-lg backdrop-blur-md transition-all"
        >
          {backToFlowLabel}
        </button>
      )}
    </div>
  );
}
