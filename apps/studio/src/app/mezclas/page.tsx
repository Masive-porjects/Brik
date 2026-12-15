"use client";

import { useState, useCallback, useEffect, useMemo, useRef, Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { motion, AnimatePresence } from "framer-motion";
import { VIEW_TRANSITION, fadeUp } from "@/shared/motion";
import LicenseGuard from "@/components/LicenseGuard";
import MobileDrawer from "@/components/MobileDrawer";
import ModuleNavigator from "@/components/dock/ModuleNavigator";
import { lufsReading } from "@/components/dock/DockTelemetryTile";
import type { MasteringTab } from "@/components/dock/types";
import ModuleSheet from "@/components/ModuleSheet";
import PaintedModule from "@/components/PaintedModule";
import Player from "@/components/Player";
import { ComingSoonNotice } from "@/components/ComingSoonNotice";
import { useIsMobile } from "@/shared/useIsMobile";
import type { MixGateState } from "@/presentation/components/MixGateNotice";
import { playerSources } from "@/features/mastering/studioBackend";
import { useTranslation } from "@/i18n";
import { ChevronLeft, AlertCircle, Loader2, X } from "lucide-react";
import {
  useMastering,
  MasteringHeader,
  MasteringOverlays,
  MasteringCanvas,
  AnalysisSidebar,
  MobileMasteringView,
  ConsolidateMasterModal,
  SelectWorkflowModal,
  AgentSidebar,
} from "@/features/mastering";
import { LibraryView } from "@/features/remastering-history";
import AgentStemStack from "@/features/mastering/components/AgentStemStack";
import PanelErrorBoundary from "@/presentation/components/PanelErrorBoundary";
import { PRESETS } from "@/presentation/components/ModulePanel";
import { DEFAULT_PARAMS } from "@/lib/api";
import { useAgentStudioStore } from "@/features/mastering/store/agentStudioStore";
import { fetchUserTracks, renameTrackDraft } from "@/features/tracks";
import { useAuth } from "@/features/auth";
import { useHasFullAccess } from "@/features/auth/hooks/useHasFullAccess";
import { useBrikFeatures } from "@/features/brik-ai/useBrikFeatures";
import { gateBrikFeatures } from "@/features/brik-ai/gateBrikFeatures";
import { useBrikRecommendation } from "@/features/brik-ai/useBrikRecommendation";
import { useBrikEntry } from "@/features/brik-ai/useBrikEntry";
import { LoudnessShortfallNote } from "@/features/mastering/components/LoudnessShortfallNote";
import {
  ReferenceMatchPanel,
  StereoGuardNote,
} from "@/features/mastering/components/ReferenceMatchCard";
import FloatingReportCard from "@/presentation/components/FloatingReportCard";
import dynamic from "next/dynamic";

// Brik IA loads when its card opens (Bloque 5C F).
const BrikRecommendationCard = dynamic(() => import("@/features/brik-ai/BrikRecommendationCard"));
// The 30 s preset trial loads only when its flag shows it (preview-30s T3b).
const PresetPreviewPanel = dynamic(() => import("@/features/preview/PresetPreviewPanel"));

const TABS: { key: MasteringTab; label: string }[] = [
  { key: "mezcla", label: "Mezcla de Audio" },
  { key: "modules", label: "Masterizar Audio" },
  { key: "splitter", label: "Splitter" },
  { key: "songstarter", label: "Beats" },
  { key: "analysis", label: "Análisis" },
  { key: "stereo", label: "Estéreo" },
  { key: "album", label: "Álbum" },
  { key: "productor", label: "Brik" },
];

type MasteringMode = "manual" | "ai";

function parseModeParam(value: string | null): MasteringMode | null {
  return value === "manual" || value === "ai" ? value : null;
}

function MezclasContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const trackIdParam = searchParams.get("track");
  const projectParam = searchParams.get("project");
  const assetParam = searchParams.get("asset");
  const modeParam = searchParams.get("mode");
  const isMobile = useIsMobile();
  const { t } = useTranslation();
  const { user, isLoading: authLoading } = useAuth();
  // AI (Brik IA, the agent chat) is for admins only (role gating S2).
  const hasFullAccess = useHasFullAccess();

  const workflow = useMastering();
  const playerSrc = workflow.session
    ? playerSources(workflow.session, workflow.activePresetId)
    : null;
  const storeCompletedStems = useAgentStudioStore((state) => state.completedStems);
  const storeStemSessionId = useAgentStudioStore((state) => state.activeStemSessionId);
  const storeStemPresence = useAgentStudioStore((state) => state.stemPresence);
  // Un stem en silencio no se muestra: el backend ya midió su RMS y lo marcó
  // como ausente. Antes esta ruta pasaba la lista cruda y pintaba una pista
  // vacía que el usuario no podía escuchar.
  const activeAgentStems =
    workflow.studio && storeStemSessionId === workflow.studio.storeKey
      ? storeCompletedStems.filter((name) => storeStemPresence[name] !== false)
      : [];

  const urlMode = parseModeParam(modeParam);
  const [masteringMode, setMasteringMode] = useState<MasteringMode>(() => urlMode ?? "manual");
  const [currentTab, setCurrentTab] = useState<MasteringTab | null>(null);
  const [sheetTab, setSheetTab] = useState<MasteringTab | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [consolidateModalOpen, setConsolidateModalOpen] = useState(false);
  const [workflowModalOpen, setWorkflowModalOpen] = useState(false);

  /* ── Brik IA recomienda (Bloque 5) ──────────────────────
     "Brik IA te recomienda" in the mode window lands here with ?mode=ai: the
     studio opens in its normal (manual) layout with the proposal card open.
     A saved proposal reopens with the project unless it was discarded. */
  const brikFeatures = gateBrikFeatures(useBrikFeatures(), hasFullAccess, authLoading);
  // 30 s preset trial: demo sessions with an analysis, never while a
  // reference match drives the master (its previews would not match).
  const previewAnalysis = workflow.session?.analysis ?? null;
  const previewSessionId =
    brikFeatures.preview_30s === true &&
    workflow.studio?.target.mode === "demo" &&
    previewAnalysis &&
    !workflow.referenceMatchActive
      ? workflow.studio.target.sessionId
      : null;
  // The same panel under the same condition on desktop and mobile.
  const previewPanel =
    previewSessionId && previewAnalysis && workflow.studio ? (
      <PanelErrorBoundary panel="preview">
        <PresetPreviewPanel
          sessionId={previewSessionId}
          durationSeconds={previewAnalysis.duration_seconds}
          originalLufs={previewAnalysis.integrated_lufs ?? null}
          presetParamsFor={workflow.presetParamsFor}
          studio={workflow.studio}
          // S10: the validated preset becomes the session's full master. A
          // warmed preset is served from its file, with no new render.
          onUseForFullTrack={(presetId) =>
            workflow.handlePresetSelect(
              PRESETS.find((preset) => preset.id === presetId)?.params ?? DEFAULT_PARAMS,
              presetId,
            )
          }
          fullTrackPresetId={
            workflow.session?.status === "completed" ? workflow.activePresetId : null
          }
          fullTrackBusy={workflow.processing}
          canDownload={hasFullAccess}
        />
      </PanelErrorBoundary>
    ) : null;
  // A common user never enters Brik IA: `?mode=ai` falls back to the manual
  // studio once the role is known.
  if (!authLoading && !hasFullAccess && masteringMode === "ai") {
    setMasteringMode("manual");
  }
  const { brikOn, brikOpen, setBrikOpen, showUnavailable, showComingSoon, showManual } = useBrikEntry(
    masteringMode,
    setMasteringMode,
    brikFeatures,
  );
  const [compareSignal, setCompareSignal] = useState(0);
  const brikProjectId = workflow.session?.project_id ?? null;
  const brik = useBrikRecommendation({
    projectId: brikProjectId,
    enabled: brikOn,
    autoCreate: brikOpen,
    analysisReady: Boolean(workflow.session?.analysis),
    studio: workflow.studio,
    runBrikMaster: workflow.runBrikMaster,
    onMixSettled: workflow.handleMixSettled,
    currentMaster: {
      session: workflow.session,
      presetId: workflow.activePresetId,
      source: workflow.hasMix ? "mix" : "original",
      processing: workflow.processing,
    },
    onRestored: workflow.restoreSession,
    onAdjust: (params, presetId) => {
      workflow.setParams(params);
      workflow.setActivePresetId(presetId);
      setBrikOpen(false);
      setSheetTab(null);
      setCurrentTab("modules");
    },
  });
  const [brikSeenRecord, setBrikSeenRecord] = useState<string | null>(null);
  if (brik.record && brik.record.id !== brikSeenRecord) {
    setBrikSeenRecord(brik.record.id);
    if (brik.record.decision !== "discarded") setBrikOpen(true);
  }

  /* `?mode=` only seeds the mode for the visit that /upload redirects into. Remember
     which param value has already been applied so an explicit user choice (workflow
     modal or "back to main flow") is never reverted by a later render. Adjusting state
     during render is React's sanctioned "derive from props" pattern: React re-renders
     immediately without committing, so the DOM output is unchanged. */
  const [appliedModeParam, setAppliedModeParam] = useState<string | null>(null);
  if (modeParam !== appliedModeParam) {
    setAppliedModeParam(modeParam);
    if (urlMode !== null) {
      setMasteringMode(urlMode);
    }
  }

  /* Si un `?track=` viene en la URL y no está cargado, se busca en TODAS las páginas
     del usuario: antes sólo miraba las primeras 50 y un track más viejo quedaba
     en silencio (pantalla en blanco, sin error ni salida). Ahora además el estado
     es explícito para que la UI pueda explicar qué pasó.

     `idle` y `ready` se DERIVAN en vez de almacenarse: un setState síncrono dentro
     del efecto dispara renders en cascada (react-hooks/set-state-in-effect). El
     único estado guardado es el resultado asíncrono del fallback de búsqueda. */
  const [trackLookupOutcome, setTrackLookupOutcome] = useState<"missing" | "error" | null>(null);
  const loadedTrackRef = useRef<string | null>(null);

  const trackIsLoaded = Boolean(
    trackIdParam && workflow.currentTrack?.id === trackIdParam && workflow.session,
  );
  const trackLookup = !user || !trackIdParam
    ? "idle"
    : trackIsLoaded
      ? "ready"
      : (trackLookupOutcome ?? "loading");

  useEffect(() => {
    if (!user || !trackIdParam || trackIsLoaded) return;
    if (loadedTrackRef.current === trackIdParam) return;
    loadedTrackRef.current = trackIdParam;

    let cancelled = false;
    (async () => {
      try {
        const pageSize = 50;
        for (let page = 1; page <= 200; page++) {
          const res = await fetchUserTracks(user.id, { page, pageSize });
          if (cancelled) return;
          const found = res.items.find((tr) => tr.id === trackIdParam);
          if (found) {
            workflow.handleLoadTrackProject(found);
            return;
          }
          if (page >= res.totalPages) break;
        }
        if (!cancelled) setTrackLookupOutcome("missing");
      } catch (err) {
        console.error("Error loading track from URL param:", err);
        if (!cancelled) setTrackLookupOutcome("error");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [user, trackIdParam, trackIsLoaded, workflow]);

  /* `?project=<id>&asset=<id>` opens a signed-in user's project (Bloque 3B,
     ND9): the URL is how a project is found again, never a session id. */
  const openedProjectRef = useRef<string | null>(null);
  const openProjectFromUrl = workflow.handleOpenProject;
  const openProjectId = workflow.session?.project_id ?? null;
  useEffect(() => {
    if (!user || !projectParam || openProjectId === projectParam) return;
    const key = `${projectParam}:${assetParam ?? ""}`;
    if (openedProjectRef.current === key) return;
    openedProjectRef.current = key;
    void openProjectFromUrl(projectParam, assetParam ?? undefined);
  }, [user, projectParam, assetParam, openProjectId, openProjectFromUrl]);

  // The open project is always in the URL, so a reload or a shared link finds it.
  useEffect(() => {
    if (!openProjectId || openProjectId === projectParam) return;
    openedProjectRef.current = `${openProjectId}:`;
    const params = new URLSearchParams();
    params.set("project", openProjectId);
    if (modeParam) params.set("mode", modeParam);
    router.replace(`/mezclas?${params.toString()}`);
  }, [openProjectId, projectParam, modeParam, router]);

  // If user visits /mezclas without an active session or track, send to /upload
  useEffect(() => {
    if (
      !workflow.session &&
      !workflow.loading &&
      !workflow.processing &&
      !workflow.isLoadingTrackProject &&
      !trackIdParam &&
      !projectParam
    ) {
      router.replace("/upload");
    }
  }, [workflow.session, workflow.loading, workflow.processing, workflow.isLoadingTrackProject, trackIdParam, projectParam, router]);

  // Right panel collapse state (manual mode analysis sidebar)
  const [rightPanelOpen, setRightPanelOpen] = useState(false);
  const [panelSyncTab, setPanelSyncTab] = useState<MasteringTab | null>(null);

  // Brik ahora es un widget de chat flotante (overlay). No ocupa espacio
  // del layout, así que no hay estado de rail que sincronizar con el dock.

  const needsRightPanel = currentTab === "analysis" || currentTab === "stereo";
  if (currentTab !== panelSyncTab) {
    setPanelSyncTab(currentTab);
    setRightPanelOpen(needsRightPanel);
  }

  const handleModuleClick = useCallback((tab: MasteringTab) => {
    setCurrentTab((prev) => (prev === tab ? null : tab));
    setSheetTab(null);
  }, []);

  const handleHomeClick = useCallback(() => {
    workflow.handleBackToUpload();
    router.push("/upload");
  }, [workflow, router]);

  /* ── Gate de mezcla → master (T4) ───────────────────────
     Estado único compartido por los 3 call sites de `MasteringCanvas` (mobile,
     canvas desktop, ModuleSheet) y por la vista mobile. El veredicto y los
     textos traducidos los arma el workflow; el CTA navega al tab de mezcla
     (`handleModuleClick` es el mismo toggle de tabs en mobile y desktop). */
  const mixGate = useMemo<MixGateState>(
    () => ({
      blocked: workflow.isMixGateBlocked,
      status: workflow.mixStatus,
      attempted: workflow.mixGateAttempted,
      message: workflow.mixGateNotice,
      ctaLabel: workflow.mixGateCtaLabel,
      onGoToMix: () => handleModuleClick("mezcla"),
    }),
    [
      workflow.isMixGateBlocked,
      workflow.mixStatus,
      workflow.mixGateAttempted,
      workflow.mixGateNotice,
      workflow.mixGateCtaLabel,
      handleModuleClick,
    ],
  );

  const isMezclaTab = currentTab === "mezcla" || sheetTab === "mezcla";

  return (
    <LicenseGuard>
      <main className="h-[100dvh] min-h-0 flex flex-col bg-[var(--bg-app)] text-[var(--text-primary)] overflow-hidden font-sans relative selection:bg-[var(--accent-primary)] selection:text-[var(--text-on-accent)]">
        {/* Estado explícito de resolución del `?track=`. Antes, si el track no
            aparecía en la primera página, no se renderizaba nada: pantalla en
            blanco que el usuario leía como un 404. */}
        {trackLookup !== "idle" && trackLookup !== "ready" && !workflow.session && (
          <div className="absolute inset-0 z-50 flex items-center justify-center p-6 bg-[var(--bg-app)]">
            <div className="w-full max-w-sm rounded-3xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] p-7 text-center">
              {trackLookup === "loading" ? (
                <>
                  <Loader2 size={22} className="mx-auto animate-spin text-[var(--accent-primary)]" aria-hidden="true" />
                  <p className="mt-4 text-sm text-[var(--text-secondary)]">
                    {t("mezclas.trackLoading")}
                  </p>
                </>
              ) : (
                <>
                  <AlertCircle size={22} className="mx-auto text-[var(--accent-error)]" aria-hidden="true" />
                  <h2 className="mt-4 text-base font-semibold text-[var(--text-primary)]">
                    {trackLookup === "missing"
                      ? t("mezclas.trackMissingTitle")
                      : t("mezclas.trackError")}
                  </h2>
                  {trackLookup === "missing" && (
                    <p className="mt-2 text-sm text-[var(--text-secondary)]">
                      {t("mezclas.trackMissingBody")}
                    </p>
                  )}
                  <button
                    type="button"
                    onClick={() => router.replace("/upload")}
                    className="mt-6 w-full rounded-xl border border-[var(--accent-primary)] bg-[var(--accent-primary)]/10 px-4 py-2.5 text-sm font-semibold text-[var(--accent-primary)] transition-colors hover:bg-[var(--accent-primary)]/20"
                  >
                    {t("mezclas.trackMissingCta")}
                  </button>
                </>
              )}
            </div>
          </div>
        )}

        {/* Global Overlays & Modals */}
        <MasteringOverlays
          currentView="mastering"
          session={workflow.session}
          params={workflow.params}
          setParams={workflow.setParams}
          errorModal={workflow.errorModal}
          setErrorModal={workflow.setErrorModal}
          overMasterWarning={workflow.overMasterWarning}
          onOverMasterConfirm={workflow.handleOverMasterConfirm}
          onOverMasterCancel={workflow.handleOverMasterCancel}
          loading={workflow.loading}
          uploadProgress={workflow.uploadProgress}
          processing={workflow.processing}
          processingProgress={workflow.progress}
          deliveryAvoidRight={rightPanelOpen || Boolean(brikOn && brikOpen && brikProjectId)}
        />

        {/* Header Bar */}
        <MasteringHeader
          currentView="mastering"
          session={workflow.session}
          processing={workflow.processing}
          loading={workflow.loading}
          masteringMode={masteringMode}
          setMasteringMode={setMasteringMode}
          onBackToUpload={handleHomeClick}
          mobileMenuOpen={mobileMenuOpen}
          setMobileMenuOpen={setMobileMenuOpen}
          onClearSheet={() => setSheetTab(null)}
          autosaveStatus={workflow.autosaveStatus}
          onOpenLibrary={() => setLibraryOpen(true)}
          onConsolidate={() => setConsolidateModalOpen(true)}
          draftName={workflow.currentTrack?.draft_name || workflow.currentTrack?.active_preset || t("mastering.defaultDraftName")}
          canOpenLibrary={Boolean(user)}
          onOpenWorkflowModal={() => setWorkflowModalOpen(true)}
          onRenameDraft={async (newName) => {
            if (workflow.currentTrack) {
              try {
                await renameTrackDraft(workflow.currentTrack.id, newName);
                workflow.setCurrentTrack({ ...workflow.currentTrack, draft_name: newName });
              } catch (err) {
                console.error("Failed to rename draft:", err);
              }
            }
          }}
        />

        {/* Mobile Navigation Drawer */}
        <MobileDrawer
          open={mobileMenuOpen}
          onClose={() => setMobileMenuOpen(false)}
          session={workflow.session}
          onBackToUpload={handleHomeClick}
          currentTab={currentTab}
          onSelectTab={handleModuleClick}
          onOpenLibrary={() => setLibraryOpen(true)}
        />

        {/* Main Workspaces Layout */}
        <div
          className={`flex-1 min-h-0 w-full px-3 sm:px-6 md:px-10 pt-2 pb-4 relative flex flex-col lg:flex-row gap-4 overflow-hidden transition-[padding] duration-300 ${
            brikOn && brikOpen && brikProjectId ? "md:pr-[22rem] 2xl:pr-[26rem]" : ""
          }`}
        >
          <main className="flex-1 h-full w-full flex flex-col min-w-0 relative">
            <div className="flex flex-1 w-full min-h-0 relative">
              <div className="flex-1 w-full flex flex-col min-w-0 relative">
                {/* AI Mode Workspace */}
                <div
                  className={`${
                    showComingSoon && !isMezclaTab ? "flex" : "hidden"
                  } flex-1 min-h-0 items-center justify-center overflow-y-auto px-4 py-5 md:px-6 md:py-8`}
                  aria-hidden={!showComingSoon || isMezclaTab}
                >
                  <motion.div
                    className="flex h-full max-h-[min(42rem,100%)] min-h-[28rem] w-full max-w-2xl flex-col"
                    initial={VIEW_TRANSITION.initial}
                    animate={VIEW_TRANSITION.animate}
                    transition={VIEW_TRANSITION.transition}
                  >
                    <div
                      className="flex h-full min-h-0 flex-1 flex-col overflow-hidden rounded-3xl border shadow-2xl backdrop-blur-2xl"
                      style={{
                        background: "var(--bg-glass-elevated)",
                        borderColor: "var(--border-strong)",
                        boxShadow: "var(--shadow-card)",
                      }}
                    >
                      <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-6 py-4">
                        <div className="flex items-center gap-2">
                          <span className="size-2 rounded-full bg-[var(--accent-primary)] animate-pulse" />
                          <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                            {t("nav.chat", "Asistente IA")}
                          </h2>
                        </div>
                        <button
                          type="button"
                          onClick={() => setMasteringMode("manual")}
                          className="flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-hover)] px-3 py-1 text-xs font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)]"
                        >
                          <ChevronLeft size={13} />
                          <span>{t("common.backToMainFlow", "Volver al flujo principal")}</span>
                        </button>
                      </div>

                      <div className="flex-1 min-h-0 p-4 flex items-center justify-center">
                        <ComingSoonNotice
                          title={t("nav.chat", "Asistente IA")}
                          message={t(
                            "mastering.aiComingSoon",
                            "El asistente con recomendaciones inteligentes llega pronto. Mientras tanto, masteriza en modo Manual con las guías de género."
                          )}
                        />
                      </div>
                    </div>
                  </motion.div>
                </div>

                {/* Manual Mode Workspace */}
                <div
                  className={`${
                    showManual || isMezclaTab ? "flex" : "hidden"
                  } flex-1 w-full flex-col min-h-0 relative`}
                  aria-hidden={!showManual && !isMezclaTab}
                >
                  {isMobile === null ? (
                    /* Viewport not measured yet. Rendering either branch would
                       paint the wrong one for a frame: the desktop branch ships
                       a 614px dock that overflows a 390px screen. */
                    <div className="flex-1 w-full min-h-0" aria-hidden="true" />
                  ) : isMobile ? (
                    <>
                      <MobileMasteringView
                        session={workflow.session}
                        currentTab={currentTab}
                        sheetTab={sheetTab}
                        setCurrentTab={setCurrentTab}
                        activePresetId={workflow.activePresetId}
                        processing={workflow.processing}
                        masterBurst={workflow.masterBurst}
                        error={workflow.error}
                        isDownloading={workflow.isDownloading}
                        onPresetSelect={workflow.handlePresetSelect}
                        onProcess={workflow.handleProcess}
                        onDownload={workflow.handleDownload}
                        mixGate={mixGate}
                        previewPanel={previewPanel}
                        renderTabContent={(tab) => (
                          <MasteringCanvas
                            tab={tab}
                            session={workflow.session}
                            params={workflow.params}
                            setParams={workflow.setParams}
                            activePresetId={workflow.activePresetId}
                            onPresetSelect={workflow.handlePresetSelect}
                            onProcess={workflow.handleProcess}
                            onReset={workflow.handleReset}
                            processing={workflow.processing}
                            stemState={workflow.stemState}
                            setStemState={workflow.setStemState}
                            onStemSplit={workflow.handleStemSplit}
                            onOpenProject={user ? workflow.handleOpenProject : undefined}
                            masteringMode={masteringMode}
                            onNavigateTab={handleModuleClick}
                            onMixSettled={workflow.handleMixSettled}
                            mixGate={mixGate}
                          />
                        )}
                      />
                      {sheetTab === null && (
                        <ModuleNavigator
                          activeTab={currentTab}
                          onSelect={handleModuleClick}
                          rightPanelOpen={rightPanelOpen}
                          processingProgress={workflow.processing ? workflow.progress : 0}
                          lufs={lufsReading(workflow.session)}
                          delivery={{ params: workflow.params, onChange: workflow.setParams }}
                        />
                      )}
                    </>
                  ) : (
                    <>
                    <motion.div
                      className="flex-1 w-full flex flex-col min-h-0 relative overflow-y-auto overflow-x-hidden"
                      initial={VIEW_TRANSITION.initial}
                      animate={VIEW_TRANSITION.animate}
                      transition={VIEW_TRANSITION.transition}
                    >
                      {/* Desktop Player — margin-top prevents any collision with MasteringHeader */}
                      <div
                        className={`relative z-[1] w-full px-4 lg:px-6 mt-3 pt-2 pb-2 ${
                          currentTab === null
                            ? "shrink-0 my-auto pb-dock"
                            : "shrink-0"
                        }`}
                      >
                        {workflow.session && (
                          <div className="w-full origin-center">
                            <div className="flex w-full flex-col justify-center space-y-4">
                              <PanelErrorBoundary panel="player">
                                <Player
                                  originalUrl={playerSrc?.original ?? null}
                                  masteredUrl={playerSrc?.mastered ?? null}
                                  studio={playerSrc?.studio}
                                  disabled={workflow.processing}
                                  presetId={workflow.activePresetId ?? undefined}
                                  burstSignal={workflow.masterBurst}
                                  originalLufs={workflow.session?.analysis?.integrated_lufs ?? null}
                                  masteredLufs={
                                    workflow.session?.master_result?.integrated_lufs ??
                                    workflow.session?.mastering_report?.lufs_i ??
                                    null
                                  }
                                  compareSignal={compareSignal}
                                />
                              </PanelErrorBoundary>
                              <LoudnessShortfallNote report={workflow.session?.mastering_report ?? null} />
                              <StereoGuardNote report={workflow.session?.mastering_report ?? null} />
                              {workflow.studio && (
                                <ReferenceMatchPanel
                                  upload={workflow.studio.uploadReference}
                                  referenceFilename={workflow.session?.reference_filename ?? null}
                                  enabled={workflow.referenceMatch}
                                  disabled={workflow.processing}
                                  report={workflow.session?.mastering_report ?? null}
                                  onToggle={workflow.setReferenceMatch}
                                  onUploaded={(filename) =>
                                    workflow.setSession((current) =>
                                      current ? { ...current, reference_filename: filename } : current,
                                    )
                                  }
                                />
                              )}
                              {previewPanel}
                              {workflow.session?.mastering_report && (
                                <FloatingReportCard
                                  report={workflow.session.mastering_report}
                                  mode={workflow.session.parameters?.processing_mode ?? "master"}
                                  platform={workflow.session.parameters?.platform_target ?? null}
                                />
                              )}
                              {(currentTab === null || currentTab === "productor") &&
                                workflow.studio && (
                                  <div className="w-full pt-2">
                                    {/* The stack checks the stem manifest itself: a track
                                        that was never separated shows the "not separated
                                        yet" state and asks for no stem media. */}
                                    <PanelErrorBoundary panel="stems">
                                      <AgentStemStack
                                        studio={workflow.studio}
                                        stemNames={
                                          activeAgentStems.length > 0
                                            ? activeAgentStems
                                            : undefined
                                        }
                                        onSeparate={() => handleModuleClick("splitter")}
                                      />
                                    </PanelErrorBoundary>
                                  </div>
                                )}
                            </div>
                          </div>
                        )}
                      </div>

                      {/* Scrollable Tab Canvas */}
                      <div
                        className={`relative z-[1] w-full overflow-y-auto px-4 lg:px-6 pt-4 pb-dock ${
                          sheetTab !== null || currentTab === null
                            ? "hidden"
                            : "flex-1 min-h-[min(30rem,75dvh)]"
                        }`}
                      >
                        {workflow.error && (
                          <motion.div className="mb-4" {...fadeUp(0)}>
                            <div
                              className="p-4 rounded-2xl text-xs sm:text-sm flex items-center justify-between gap-3 shadow-lg"
                              style={{
                                background: "rgba(220, 38, 38, 0.12)",
                                border: "1px solid rgba(220, 38, 38, 0.28)",
                                color: "var(--accent-error)",
                              }}
                            >
                              <div className="flex items-center gap-2.5">
                                <AlertCircle size={17} className="shrink-0 text-red-400" />
                                <span>{workflow.error}</span>
                              </div>
                              <button
                                type="button"
                                onClick={() => workflow.setError(null)}
                                className="p-1 rounded-full hover:bg-[var(--surface-hover)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors cursor-pointer"
                                aria-label={t("common.close", "Cerrar")}
                              >
                                <X size={15} />
                              </button>
                            </div>
                          </motion.div>
                        )}

                        {/* Sin `mode="wait"`: ese modo de framer-motion borra el nodo
                            DOM saliente y reinserta el entrante. Con React 19 la
                            referencia queda stale y el commit falla con
                            "NotFoundError: insertBefore" al abrir el tab de mezcla. */}
                        <AnimatePresence>
                          {currentTab !== null && (
                            <PaintedModule key={currentTab} className="w-full">
                              <MasteringCanvas
                                tab={currentTab}
                                session={workflow.session}
                                params={workflow.params}
                                setParams={workflow.setParams}
                                activePresetId={workflow.activePresetId}
                                onPresetSelect={workflow.handlePresetSelect}
                                onProcess={workflow.handleProcess}
                                onReset={workflow.handleReset}
                                processing={workflow.processing}
                                stemState={workflow.stemState}
                                setStemState={workflow.setStemState}
                                onStemSplit={workflow.handleStemSplit}
                                onOpenProject={user ? workflow.handleOpenProject : undefined}
                                masteringMode={masteringMode}
                                onNavigateTab={handleModuleClick}
                                onMixSettled={workflow.handleMixSettled}
                                mixGate={mixGate}
                              />
                            </PaintedModule>
                          )}
                        </AnimatePresence>
                      </div>

                    </motion.div>

                    {/* Floating Bottom ModuleDock — outside the motion.div: its
                        entrance transform made this fixed dock position
                        against the container and jump to the viewport bottom
                        when the animation ended (CLS 0.125 at 768 px, Bloque 4B U3). */}
                    {sheetTab === null && (
                      <ModuleNavigator
                        activeTab={currentTab}
                        onSelect={handleModuleClick}
                        rightPanelOpen={rightPanelOpen}
                        processingProgress={workflow.processing ? workflow.progress : 0}
                        lufs={lufsReading(workflow.session)}
                        delivery={{ params: workflow.params, onChange: workflow.setParams }}
                      />
                    )}
                    </>
                  )}
                </div>

              </div>
            </div>
          </main>

          {/* Analysis Sidebar Column */}
          {showManual && isMobile === false && (
            <PanelErrorBoundary panel="analysis">
            <AnalysisSidebar
              open={rightPanelOpen}
              onClose={() => setRightPanelOpen(false)}
              currentTab={currentTab}
              onSelectTab={handleModuleClick}
              session={workflow.session}
              activePresetId={workflow.activePresetId}
              onDownload={workflow.handleDownload}
              onFileSelected={workflow.handleFileSelected}
              onError={(title, message) => workflow.setErrorModal({ title, message })}
              loading={workflow.loading}
              isDownloading={workflow.isDownloading}
            />
            </PanelErrorBoundary>
          )}
        </div>

        {/* Floating Module Sheet Panel */}
        {sheetTab !== null && (
          <ModuleSheet
            open={sheetTab !== null}
            onClose={() => setSheetTab(null)}
            title={TABS.find((t) => t.key === sheetTab)?.label ?? "Módulo"}
            subtitle={
              sheetTab === "splitter"
                ? "Separar en stems"
                : sheetTab === "songstarter"
                  ? "Generador de ideas"
                  : sheetTab === "mezcla"
                    ? "Mezclar stems en un bus"
                    : undefined
            }
          >
            <MasteringCanvas
              tab={sheetTab}
              session={workflow.session}
              params={workflow.params}
              setParams={workflow.setParams}
              activePresetId={workflow.activePresetId}
              onPresetSelect={workflow.handlePresetSelect}
              onProcess={workflow.handleProcess}
              onReset={workflow.handleReset}
              processing={workflow.processing}
              stemState={workflow.stemState}
              setStemState={workflow.setStemState}
              onStemSplit={workflow.handleStemSplit}
              onOpenProject={user ? workflow.handleOpenProject : undefined}
              masteringMode={masteringMode}
              onNavigateTab={handleModuleClick}
              onMixSettled={workflow.handleMixSettled}
              mixGate={mixGate}
            />
          </ModuleSheet>
        )}

        {/* User Songs Library / History Modal */}
        <LibraryView
          isOpen={libraryOpen}
          onClose={() => setLibraryOpen(false)}
          currentTrackId={workflow.currentTrack?.id}
          currentProjectId={workflow.session?.project_id ?? null}
          onOpenProject={
            user
              ? (projectId) => {
                  setLibraryOpen(false);
                  void workflow.handleOpenProject(projectId);
                }
              : undefined
          }
          onSelectTrack={(track) => {
            setLibraryOpen(false);
            window.open(`/mezclas?track=${track.id}`, "_blank");
          }}
          onNewUpload={handleHomeClick}
        />

        {/* Consolidate Final Master Modal */}
        <ConsolidateMasterModal
          isOpen={consolidateModalOpen}
          onClose={() => setConsolidateModalOpen(false)}
          track={workflow.currentTrack}
          params={workflow.params}
          activePresetId={workflow.activePresetId}
          isConsolidating={workflow.isConsolidating}
          onConfirm={workflow.handleConsolidateMaster}
        />

        {/* Workflow Mode Explanation & Selector Modal */}
        <SelectWorkflowModal
          isOpen={workflowModalOpen}
          trackTitle={workflow.currentTrack?.title}
          onConfirm={(mode) => {
            if (mode === "ai" && brikOn) {
              setMasteringMode("manual");
              setBrikOpen(true);
            } else {
              setMasteringMode(mode);
            }
            setWorkflowModalOpen(false);
          }}
          onClose={() => setWorkflowModalOpen(false)}
          canDismiss={true}
        />

        {/* Brik IA could not be reached: manual mode, a quiet notice, and the
            card opens by itself once the background retry gets through. */}
        {showUnavailable && (
          <p
            role="status"
            data-testid="brik-unavailable"
            className="fixed right-4 top-20 z-40 max-w-xs rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] px-3 py-2 text-[11px] text-[var(--text-secondary)] shadow-lg backdrop-blur-2xl"
          >
            {t("brik.unavailable")}
          </p>
        )}

        {/* Brik IA proposal card (Bloque 5B, R1): a side panel with its own
            scroll from tablet width up (the workspace makes room for it, so it never
            covers the player) and a bottom sheet on phones. */}
        <AnimatePresence>
          {brikOn && brikOpen && brikProjectId && (
            <div
              key="brik-card"
              data-testid="brik-card-layer"
              className="pointer-events-none fixed inset-x-0 bottom-0 z-[60] flex items-end md:inset-x-auto md:bottom-28 md:right-4 md:top-20 md:z-40 md:w-[20rem] md:items-stretch 2xl:w-[24rem]"
            >
              <BrikRecommendationCard
                record={brik.record}
                phase={brik.phase}
                progress={brik.progress}
                error={brik.error}
                onApprove={() => void brik.approve()}
                onAdjust={brik.adjust}
                onDiscard={brik.discard}
                onRefresh={() => void brik.refresh()}
                onMasterAnyway={() => void brik.approve({ masterOnly: true })}
                onCorrect={(body) => void brik.refresh(body)}
                onConfirmHeard={() => void brik.confirmHeard()}
                onUndo={() => void brik.undo()}
                onDownload={() => void workflow.handleDownload("wav")}
                mixAnalysis={workflow.session?.mix_analysis ?? null}
                mixSkipped={brik.mixSkipped}
                targetOptions={brikFeatures.master_genre_targets === true}
                onCompare={() => setCompareSignal((n) => n + 1)}
                onClose={() => setBrikOpen(false)}
              />
            </div>
          )}
          {brikOn && !brikOpen && brikProjectId && (
            <motion.button
              key="brik-open"
              type="button"
              data-testid="brik-open"
              onClick={() => setBrikOpen(true)}
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: 6 }}
              // Beta feedback 2026-12-08: at the top it sat under the sticky
              // header. Bottom-left: the bottom-right corner holds the chat
              // ghost and the delivery panel. Phones: in the row above the
              // two-row dock (bottom-48); from md: above the one-row dock and
              // the global player bar (bottom-28). Mobile shell: right above
              // the 56px bar (`.above-mobile-bar`, globals.css).
              className="above-mobile-bar fixed left-4 bottom-48 md:bottom-28 z-40 rounded-full border border-[var(--accent-primary)]/40 bg-[var(--bg-glass-elevated)] px-3 py-1.5 text-xs font-semibold text-[var(--accent-primary)] shadow-lg backdrop-blur-2xl transition-colors hover:bg-[var(--accent-primary)]/15"
            >
              {t("brik.open")}
            </motion.button>
          )}
        </AnimatePresence>

        {/* Brik chat widget — overlay independiente, fuera del flex-1.
             No afecta el canvas de la forma de onda ni el dock. Bloque 5 (R5):
             without an LLM the chat is a keyword router, so it only shows
             where BRIK_AI_LLM is on. A signed-in common user (no full access)
             still sees the entry point, locked: tapping it shows the
             admin-only notice instead of hiding the feature completely. */}
        {(brikFeatures.brik_ai_llm ||
          (Boolean(user) && !authLoading && !hasFullAccess)) && (
          <AgentSidebar
            studio={workflow.studio}
            disabled={workflow.processing}
            locked={!hasFullAccess}
          />
        )}
      </main>
    </LicenseGuard>
  );
}

export default function MezclasPage() {
  return (
    <Suspense fallback={<div className="h-[100dvh] bg-[var(--bg-app)] animate-pulse" />}>
      <MezclasContent />
    </Suspense>
  );
}
