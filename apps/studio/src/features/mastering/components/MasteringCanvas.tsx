"use client";

import { useOptionalMastering } from "../context/MasteringContext";
import dynamic from "next/dynamic";

import ModulePanel from "@/presentation/components/ModulePanel";
import AgentPanel from "@/features/mastering/components/AgentPanel";
import type { StemSplitterState } from "@/presentation/components/StemSplitter";
import MixPanel from "@/presentation/components/MixPanel";
import MixGateNotice, {
  type MixGateState,
} from "@/presentation/components/MixGateNotice";
import SongStarter from "@/presentation/components/SongStarter";
import StereoField from "@/presentation/components/StereoField";
import type { MasteringTab } from "@/presentation/components/dock/types";
import type { MasteringParameters, SessionData, StemSplitResult } from "@/lib/api";
import { hasCompletedMix, isPresetCompleted } from "@/lib/audioUtils";
import { playerSources, studioForSession } from "@/features/mastering/studioBackend";
import { useTranslation } from "@/i18n/useTranslation";
import { useHasFullAccess } from "@/features/auth/hooks/useHasFullAccess";
import { DiscardMastersButton } from "./DiscardMastersButton";
import PanelErrorBoundary from "@/presentation/components/PanelErrorBoundary";

// Heavy panels load on demand (Bloque 5C F): only the open tab's code is
// downloaded. The placeholder keeps the panel's footprint while it loads.
const panelLoading = () => <div className="min-h-[240px]" aria-busy="true" />;
const StemSplitter = dynamic(() => import("@/presentation/components/StemSplitter"), { loading: panelLoading });
const AlbumMastering = dynamic(() => import("@/presentation/components/AlbumMastering"), { loading: panelLoading });
const AnalysisPanel = dynamic(() => import("@/presentation/components/AnalysisPanel"), { loading: panelLoading });

interface MasteringCanvasProps {
  tab: MasteringTab;
  session: SessionData | null;
  params: MasteringParameters;
  setParams: (p: MasteringParameters) => void;
  processing: boolean;
  activePresetId: string | null;
  onPresetSelect: (p: MasteringParameters, id?: string) => Promise<void>;
  onProcess: () => Promise<void>;
  onReset: () => Promise<void>;
  stemState: StemSplitterState;
  setStemState: React.Dispatch<React.SetStateAction<StemSplitterState>>;
  onStemSplit: () => Promise<StemSplitResult>;
  masteringMode: "manual" | "ai";
  onNavigateTab: (tab: MasteringTab) => void;
  /** El mix terminó (éxito o fallo): el padre relee la sesión para
   *  sincronizar `session.mix_status` (T2) → `hasMix`. */
  onMixSettled?: () => void;
  /** Gate de mezcla (T4): solo se renderiza en el tab de master y solo
   *  bloquea cuando hay una mezcla iniciada sin audio entregado. */
  mixGate?: MixGateState;
  /** Signed-in only: open a project (a beat attached from "Mis beats"). */
  onOpenProject?: (projectId: string, assetId?: string) => void;
}

function MasteringCanvasContent({
  tab,
  session,
  params,
  setParams,
  processing,
  activePresetId,
  onPresetSelect,
  onProcess,
  onReset,
  stemState,
  setStemState,
  onStemSplit,
  masteringMode,
  onNavigateTab,
  onMixSettled,
  mixGate,
  onOpenProject,
}: MasteringCanvasProps) {
  const { t } = useTranslation();
  // The genre is editable on a project session only (the change is kept on the project).
  const mastering = useOptionalMastering();
  const onGenreChange = session?.project_id ? mastering?.handleGenreChange : undefined;
  const hasFullAccess = useHasFullAccess();

  switch (tab) {
    case "modules":
      if (!session) {
        return (
          <p className="text-[var(--text-muted)] text-sm">
            {t("mastering.loadAudioPrompt", "Carga un audio para empezar.")}
          </p>
        );
      }
      return (
        <div className="w-full">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h2
                className="text-lg font-semibold text-[var(--text-primary)]"
                style={{ letterSpacing: "-0.02em" }}
              >
                {t("nav.modules", "Masterizar Audio")}{" "}
                <span className="serif-accent">{t("common.pro", "Pro")}</span>
              </h2>
              <p className="text-xs text-[var(--text-muted)] mt-0.5">
                {t("mastering.selectOrTweak", "Selecciona un perfil o ajusta fino abajo")}
              </p>
            </div>
            <DiscardMastersButton onConfirm={onReset} disabled={processing} />
          </div>

          <ModulePanel
            params={params}
            onChange={setParams}
            disabled={processing}
            activePresetId={activePresetId}
            onPresetSelect={onPresetSelect}
          />

          {/* Gate de mezcla (T4): el botón queda habilitado a propósito —
              apretarlo muestra el aviso y lleva al tab de mezcla, en vez de
              masterizar en silencio o dejar el usuario sin explicación. */}
          <MixGateNotice gate={mixGate} className="mt-4" />

          <button
            onClick={onProcess}
            disabled={processing}
            className="w-full mt-4 py-3 rounded-2xl text-sm font-semibold
              transition-all duration-300 ease-out
              disabled:opacity-40 disabled:cursor-not-allowed
              hover:brightness-110"
            style={{
              background: processing
                ? "rgba(98, 126, 132, 0.06)"
                : "linear-gradient(135deg, rgba(98,126,132,0.15), rgba(98,126,132,0.06))",
              border: "1px solid rgba(98,126,132,0.2)",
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
              t("mastering.processButton", "Procesar con estos parámetros")
            )}
          </button>
        </div>
      );

    case "splitter":
      if (!session) {
        return (
          <p className="text-[var(--text-muted)] text-sm">
            {t("splitter.loadAudioPrompt", "Carga un audio para usar el Splitter.")}
          </p>
        );
      }
      return (
        <div className="w-full">
          <StemSplitter
            state={stemState}
            onChange={setStemState}
            onSplit={onStemSplit}
            studio={studioForSession(session)}
            disabled={processing}
          />
        </div>
      );

    case "mezcla":
      if (!session) {
        return (
          <p className="text-[var(--text-muted)] text-sm">
            {t("mezcla.loadAudioPrompt", "Carga un audio para usar la Mezcla de Audio.")}
          </p>
        );
      }
      return (
        <div className="w-full">
          <MixPanel
            studio={studioForSession(session)}
            sessionMixPath={session.mix_path ?? null}
            sessionMixAnalysis={session.mix_analysis ?? null}
            genreHint={session.analysis?.detected_genre ?? null}
            disabled={processing}
            mode={masteringMode}
            /* Estado de mezcla del backend, no un flag local (T2/T3). */
            hasMix={hasCompletedMix(session)}
            onMixSettled={onMixSettled}
            onMasterize={() => onNavigateTab("modules")}
          />
        </div>
      );

    case "songstarter":
      return (
        <div className="w-full">
          <SongStarter
            sessionId={session?.session_id ?? null}
            onOpenProject={onOpenProject}
            disabled={processing}
          />
        </div>
      );

    case "album":
      return (
        <div className="w-full">
          <AlbumMastering signedIn={Boolean(onOpenProject)} />
        </div>
      );

    case "analysis":
      return (
        <div className="w-full">
          <AnalysisPanel
            analysis={session?.analysis ?? null}
            presetId={activePresetId ?? undefined}
            masterResult={session?.master_result ?? null}
            validation={session?.validation ?? null}
            onGenreChange={onGenreChange}
          />
        </div>
      );

    case "stereo":
      return (
        <div className="w-full">
          {session && isPresetCompleted(session, activePresetId) ? (
            <StereoField audioUrl={playerSources(session, activePresetId).mastered} />
          ) : (
            <div className="rounded-xl border border-dashed border-[var(--border-subtle)] p-6 text-center">
              <p className="text-xs leading-relaxed text-[var(--text-muted)]">
                {t(
                  "stereo.needMasteredFirst",
                  "Primero necesitas masterizar un track para ver el campo estéreo.",
                )}
              </p>
            </div>
          )}
        </div>
      );

    case "productor":
      // The agent is AI: admins only (role gating S2).
      if (!hasFullAccess) {
        return (
          <p className="text-[var(--text-muted)] text-sm" data-testid="ai-admin-only">
            {t("access.aiAdminOnly")}
          </p>
        );
      }
      if (!session) {
        return (
          <p className="text-[var(--text-muted)] text-sm">
            {t("productor.loadAudioPrompt")}
          </p>
        );
      }
      return (
        <div className="w-full">
          {/* `key` por sesión: al cargar otro track el panel se remonta y el
              cleanup aborta el polling del anterior, en vez de dejar que un
              resultado viejo caiga sobre la sesión nueva. */}
          <AgentPanel
            key={studioForSession(session)?.storeKey}
            studio={studioForSession(session)}
            disabled={processing}
          />
        </div>
      );

    default:
      return null;
  }
}

/** A tab panel of the studio; an error inside it stays inside it. */
export default function MasteringCanvas(props: MasteringCanvasProps) {
  return (
    <PanelErrorBoundary key={props.tab} panel={`tab:${props.tab}`}>
      <MasteringCanvasContent {...props} />
    </PanelErrorBoundary>
  );
}
