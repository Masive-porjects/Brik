"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  type SessionData,
  type MasteringParameters,
  type MixStatus,
  DEFAULT_PARAMS,
  uploadAudio,
  getSession,
  ApiError,
  type SessionIdentity,
} from "@/lib/api";
import {
  chooseMaster,
  setProjectGenre,
  loadProjectMasterIntent,
  openProject,
  saveProjectMasterIntent,
  uploadOriginalToProject,
} from "@/adapters/api/projects";
import {
  projectStateToSession,
  studioBackend,
  studioForSession,
  type StudioBackend,
} from "@/features/mastering/studioBackend";
import { PLATFORM_DEFAULTS } from "@/components/DeliveryPanel";
import { type StemSplitterState, createDefaultStemState } from "@/components/StemSplitter";
import { genreToParams, getMixGate, hasCompletedMix, isPresetCompleted } from "@/lib/audioUtils";
import { useProcessingProgress } from "./useProcessingProgress";
import { useTranslation } from "@/i18n/useTranslation";
import { useAuth } from "@/features/auth/hooks/useAuth";
import {
  extractAudioMetadata,
  R2_PATH_PREFIX,
  type Track,
} from "@/features/tracks";
import { MAX_UPLOAD_MB } from "@/shared/config/upload";
import { useAutosaveDraft, type AutosaveStatus } from "./useAutosaveDraft";
import {
  idbGetSession,
  idbSetSession,
  idbDelSession,
  idbMigrateFromLocalStorage,
} from "@/lib/idbStore";


export const ANALYSIS_TIMEOUT_MS = 180_000;
export const PROCESS_TIMEOUT_MS = 600_000;


export async function waitForAnalysis(
  sessionId: string,
  timeoutMs: number,
  identity: SessionIdentity = "authenticated",
): Promise<SessionData | null> {
  return pollForAnalysis(() => getSession(sessionId, identity), timeoutMs);
}

/** Polls `read` until the state carries the analysis (null on 404 or timeout). */
export async function pollForAnalysis(
  read: () => Promise<SessionData>,
  timeoutMs: number,
): Promise<SessionData | null> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const s = await read();
      if (s.analysis) return s;
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) return null;
      // An identity failure is not a slow analysis: retrying cannot fix it,
      // so it reaches the caller now instead of ending as a timeout.
      if (err instanceof ApiError && err.status === 401) throw err;
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  return null;
}

interface UseMasteringWorkflowOptions {
  onSessionLoaded?: (s: SessionData) => void;
}

export function useMasteringWorkflow(
  optionsOrCallback?: UseMasteringWorkflowOptions | ((s: SessionData) => void),
) {
  const onSessionLoaded =
    typeof optionsOrCallback === "function"
      ? optionsOrCallback
      : optionsOrCallback?.onSessionLoaded;

  const { t } = useTranslation();
  const { user, isLoading: authLoading, isAdmin } = useAuth();
  // Downloads are for admins only (role gating S3).
  const canDownload = isAdmin === true;
  // Guest (anonymous-demo) reads are chosen only after Auth has settled and
  // found no user. While Auth loads, reads stay authenticated, and a token
  // failure never selects the demo identity.
  const sessionIdentity: SessionIdentity =
    !authLoading && !user ? "anonymous-demo" : "authenticated";

  const [session, setSession] = useState<SessionData | null>(null);
  const [currentTrack, setCurrentTrack] = useState<Track | null>(null);
  const [isUploadingToCloud, setIsUploadingToCloud] = useState(false);
  const [cloudUploadError, setCloudUploadError] = useState<string | null>(null);
  const currentTrackIdRef = useRef<string | null>(null);

  const [loading, setLoading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadBurst, setUploadBurst] = useState(0);
  const [masterBurst, setMasterBurst] = useState(0);
  const [isDownloading, setIsDownloading] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [isRestoring, setIsRestoring] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [errorModal, setErrorModal] = useState<{ title: string; message: string } | null>(null);
  const [overMasterWarning, setOverMasterWarning] = useState<{
    open: boolean;
    confidence: number;
    analyzedSession: SessionData;
    mappedParams: MasteringParameters;
  } | null>(null);

  const [params, setParams] = useState<MasteringParameters>(DEFAULT_PARAMS);
  const [activePresetId, setActivePresetId] = useState<string | null>(null);
  /* Master against the uploaded reference (master-quality-pass S4). Only
     meaningful while the open track has a reference; a track without one
     turns it off (the backend would answer 400). */
  const [referenceMatch, setReferenceMatch] = useState(false);

  /* The backend of what is open: a signed-in user's project (no session id
     in the client) or a guest's demo session (Bloque 3B S3). */
  const projectId = session?.project_id ?? null;
  const demoSessionId = session?.session_id || null;
  const sessionKey = projectId ?? demoSessionId;
  const studio = useMemo<StudioBackend | null>(
    () =>
      projectId
        ? studioBackend({ mode: "project", projectId })
        : demoSessionId
          ? studioBackend({ mode: "demo", sessionId: demoSessionId }, sessionIdentity)
          : null,
    [projectId, demoSessionId, sessionIdentity],
  );

  // Non-destructive realtime autosave: the open project keeps its knobs and
  // preset in its document (master_intent). A guest has no project.
  const saveIntent = useCallback(
    (toSave: MasteringParameters, presetId: string | null) =>
      projectId ? saveProjectMasterIntent(projectId, toSave, presetId) : Promise.resolve(),
    [projectId],
  );
  const { autosaveStatus, forceSave } = useAutosaveDraft({
    saveKey: projectId,
    save: saveIntent,
    params,
    activePresetId,
    enabled: !!user && !!projectId,
  });

  // Stem splitter state

  const [stemState, setStemState] = useState<StemSplitterState>(createDefaultStemState());

  // Abort controller for in-flight processing requests
  const abortRef = useRef<AbortController | null>(null);
  const presetCacheRef = useRef<Map<string, SessionData>>(new Map());

  /* ── Mix state (T2/T3) ───────────────────────────────
     ``hasMix`` is DERIVED from the backend-owned ``session.mix_status``,
     never from a local mix blob: the master tab and the mix tab read the
     same boolean, and the next tasks (mix/original toggle, gating the
     download) can branch on it. */
  const hasMix = hasCompletedMix(session);

  /** Re-read the session so the client sees the backend mix lifecycle
   *  (``mix_status``) that POST /mix just published. Called by the mix tab
   *  when a run settles — the mix response itself is a WAV blob + header,
   *  never the session state. */
  const handleMixSettled = useCallback(async () => {
    if (!studio) return;
    try {
      setSession(await studio.read());
    } catch {
      // Backend best-effort: a lost refresh only means the tab keeps
      // rendering the mix it already has; the next poll corrects it.
    }
  }, [studio]);

  /* ── Mix gate (T4) ───────────────────────────────────────
     Gate NO-bloqueante hacia el master: nunca mezcló (`none`) o la
     mezcla se entregó (`completed`) → el master está libre. Si el
     usuario inició una mezcla y no hay audio mezclado entregado
     (`processing` / `failed`) → el master NO arranca: se muestra el
     aviso y el CTA lleva al tab de mezcla. El veredicto viene de
     `getMixGate` (función pura, testeada en audioUtils.test.ts), nunca
     de un flag local de la UI. */
  const mixGate = getMixGate(session);
  const mixStatus: MixStatus = mixGate.mixStatus;
  const isMixGateBlocked: boolean = mixGate.blocked;

  /* Último intento de master con el gate bloqueado. Se guarda la sesión y
     el estado para que el aviso solo se "acredite" mientras sigue vigente:
     al cambiar de estado (o de sesión) el énfasis se limpia solo, sin
     efectos. */
  const [mixGateAttempt, setMixGateAttempt] = useState<{
    sessionId: string;
    status: MixStatus;
  } | null>(null);
  const mixGateAttempted =
    isMixGateBlocked &&
    mixGateAttempt?.sessionId === sessionKey &&
    mixGateAttempt?.status === mixStatus;

  /** Aviso i18n del bloqueo (null = master libre). */
  const mixGateNotice: string | null = !isMixGateBlocked
    ? null
    : mixStatus === "processing"
      ? t("mezcla.gateProcessingNotice", "Termina tu mezcla antes de masterizar.")
      : t(
          "mezcla.gateFailedNotice",
          "Tu mezcla falló. Reintenta la mezcla para continuar al master.",
        );

  /** CTA del aviso: en ambos casos lleva al tab de mezcla; cambia el verbo
   *  porque `failed` es una mezcla entregable que hay que reintentar. */
  const mixGateCtaLabel: string | null = !isMixGateBlocked
    ? null
    : mixStatus === "processing"
      ? t("mezcla.gateProcessingCta", "Ir a la mezcla")
      : t("mezcla.gateFailedCta", "Reintentar la mezcla");

  /** Guarda el intento bloqueado. Se usa como guarda al inicio de todo
   *  trigger que masteriza (procesar con parámetros y aplicar preset). */
  const blockMasterRun = useCallback(() => {
    if (!sessionKey) return;
    setMixGateAttempt({ sessionId: sessionKey, status: mixStatus });
  }, [sessionKey, mixStatus]);

  // Real progress polled from the backend for the ProcessingOverlay
  const { progress, completeProgress } = useProcessingProgress({
    enabled: processing,
    sessionId: sessionKey,
    identity: sessionIdentity,
    poll: studio?.progress ?? null,
    onComplete: () => setProcessing(false),
    onError: (failure) => {
      setProcessing(false);
      if (failure.kind === "auth_failed") {
        // Identity failed: the session may still exist, so this must not be
        // reported as a lost session or a processing failure.
        setErrorModal({
          title: t("common.error", "Error"),
          message: t(
            "errors.authenticationRequired",
            "Tu sesión de autenticación expiró o no se pudo recuperar. Inicia sesión nuevamente para continuar.",
          ),
        });
        return;
      }
      if (failure.kind === "session_lost") {
        setErrorModal({
          title: t("errors.serverRestartTitle", "El servidor se reinició"),
          message: t(
            "errors.serverRestartMessage",
            "La sesión se perdió mientras se procesaba. Recarga la página: si la sesión no se recupera sola, sube el audio de nuevo.",
          ),
        });
        return;
      }
      // Falla del motor o del sondeo: la sesión sigue viva, así que el
      // mensaje de "reinicio" sería mentira. Se muestra el motivo real que
      // reportó el backend cuando existe.
      setErrorModal({
        title: t("errors.processingFailedTitle", "El procesamiento falló"),
        message:
          failure.message ??
          t(
            "errors.processingFailedMessage",
            "El motor no pudo terminar el proceso. Revisa el audio y vuelve a intentarlo.",
          ),
      });
    },
  });

  // Burst on master landed
  const wasProcessingRef = useRef(false);
  useEffect(() => {
    if (wasProcessingRef.current && !processing && session?.mastered_path) {
      setMasterBurst((n) => n + 1);
    }
    wasProcessingRef.current = processing;
  }, [processing, session?.mastered_path]);

  // Persist session association across page reloads.
  // sessionStorage = disponible inmediatamente en este tab (no bloquea).
  // IndexedDB = persistencia entre recargas y pestañas (asíncrono, fire-and-forget).
  // Only a guest's demo session is remembered here: a signed-in user's work
  // is a project, found again from the URL (`?project=`) and the library.
  useEffect(() => {
    if (typeof window === "undefined" || user || authLoading) return;
    if (demoSessionId) {
      sessionStorage.setItem("waveai-active-session", demoSessionId);
      void idbSetSession("waveai-active-session", demoSessionId);
      localStorage.setItem("waveai-session", demoSessionId);
      void idbSetSession("waveai-session", demoSessionId);
    }
  }, [demoSessionId, user, authLoading]);

  // Restore saved session on mount for guest users or fallback active session.
  // Lectura asíncrona de IndexedDB con fallback inmediato a sessionStorage.
  // `isRestoring` se mantiene true mientras se migra y se lee, para que la UI
  // pueda mostrar un esqueleto sin parpadeos.
  useEffect(() => {
    let cancelled = false;

    async function restore() {
      if (typeof window === "undefined" || session) return;
      // Auth must settle first: "no user yet" while it loads is not a guest.
      if (authLoading) return;
      if (user) return; // Authenticated users restore via handleLoadTrackProject

      await idbMigrateFromLocalStorage();

      if (cancelled) return;

      // Lectura inmediata de sessionStorage (síncrono, no bloquea).
      const savedId =
        sessionStorage.getItem("waveai-active-session") ||
        (await idbGetSession<string>("waveai-active-session")) ||
        undefined;

      if (cancelled || !savedId) {
        setIsRestoring(false);
        return;
      }

      try {
        // Explicit guest identity: this branch exists only for a settled
        // "no user" state, so the demo mode is selected here on purpose.
        const s = await getSession(savedId, "anonymous-demo");
        if (cancelled) return;
        setSession(s);
        onSessionLoaded?.(s);
      } catch (err) {
        // An identity failure says nothing about the guest pointer. Keep it,
        // so a transient auth problem never discards the saved session.
        if (err instanceof ApiError && err.status === 401) return;
        await idbDelSession("waveai-active-session");
        sessionStorage.removeItem("waveai-active-session");
      } finally {
        if (!cancelled) setIsRestoring(false);
      }
    }

    void restore();
    return () => {
      cancelled = true;
    };
  }, [authLoading, onSessionLoaded, session, user]);

  /* ── Upload Handler ────────────────────────────────── */
  const handleFileSelected = useCallback(
    async (file: File) => {
      abortRef.current?.abort();
      abortRef.current = null;

      setLoading(true);
      setUploadProgress(0);
      setError(null);
      setCloudUploadError(null);

      try {
        // A signed-in user's audio becomes a project (original asset in R2,
        // project session on the backend); a guest's stays a demo session.
        let backend: StudioBackend;
        if (user) {
          setIsUploadingToCloud(true);
          try {
            const meta = await extractAudioMetadata(file).catch(() => undefined);
            const { projectId: newProjectId, assetId } = await uploadOriginalToProject(file, {
              meta,
              onProgress: setUploadProgress,
            });
            await openProject(newProjectId, assetId);
            backend = studioBackend({ mode: "project", projectId: newProjectId });
          } finally {
            setIsUploadingToCloud(false);
          }
          currentTrackIdRef.current = null;
          setCurrentTrack(null);
          const first = await backend.read().catch(() => null);
          if (first) {
            setSession(first);
            onSessionLoaded?.(first);
          }
        } else {
          const result = await uploadAudio(file, setUploadProgress);
          setSession(result);
          onSessionLoaded?.(result);
          backend = studioBackend({ mode: "demo", sessionId: result.session_id }, sessionIdentity);
        }
        setUploadBurst((n) => n + 1);
        presetCacheRef.current.clear();

        // Audio uploaded: transition from upload to processing phase
        setLoading(false);
        setProcessing(true);

        await new Promise((r) => setTimeout(r, 400));

        const analyzed = await pollForAnalysis(() => backend.read(), ANALYSIS_TIMEOUT_MS);
        if (!analyzed?.analysis) {
          setProcessing(false);
          const timeoutMsg = t(
            "errors.analysisTimeout",
            "El análisis del audio tardó demasiado. Vuelve a subir el track.",
          );
          setError(timeoutMsg);
          setErrorModal({
            title: t("common.error", "Error"),
            message: timeoutMsg,
          });
          return;
        }
        setSession(analyzed);

        const genre = analyzed.analysis.detected_genre ?? null;
        const mapped = genreToParams(genre);

        if (analyzed.analysis.is_already_mastered) {
          setProcessing(false);
          setOverMasterWarning({
            open: true,
            confidence: analyzed.analysis.mastering_confidence ?? 0.8,
            analyzedSession: analyzed,
            mappedParams: mapped,
          });
          return;
        }

        setParams(mapped);
        completeProgress();
        setProcessing(false);
        onSessionLoaded?.(analyzed);
      } catch (err) {
        let errMsg = t("errors.uploadFailed", "Error al subir el archivo");
        if (err instanceof ApiError && err.status === 413) {
          if (err.message.includes("AUDIO_TOO_LONG")) {
            errMsg = t(
              "errors.audioTooLong",
              "El audio es demasiado largo. El límite para masterizar es de 10 minutos por track.",
            );
          } else {
            errMsg = t(
              "errors.fileTooLarge",
              { maxMb: MAX_UPLOAD_MB },
            );
          }
        } else if (err instanceof ApiError && !err.hasDetail) {
          // Transport failure: CORS rejection, engine unreachable, or a proxy
          // error page instead of JSON. The raw ApiError message is technical,
          // so the user gets a translated, actionable one.
          errMsg = t(
            "errors.engineUnreachable",
            "No se pudo conectar con el motor de audio. Verifica tu conexión o intenta más tarde.",
          );
        } else if (err instanceof ApiError && err.status === 401) {
          errMsg = t(
            "errors.authenticationRequired",
            "Tu sesión de autenticación expiró o no se pudo recuperar. Inicia sesión nuevamente para continuar.",
          );
        } else if (err instanceof Error) {
          errMsg = err.message;
        }
        setError(errMsg);
        setErrorModal({
          title: t("common.error", "Error"),
          message: errMsg,
        });
      } finally {
        setLoading(false);
        setProcessing(false);
      }
    },
    [completeProgress, onSessionLoaded, sessionIdentity, t, user],
  );

  /* ── Reprocess ─────────────────────────────────────── */
  // A track without an uploaded reference cannot be matched to one: the
  // switch only counts while the open track has a reference.
  const referenceMatchActive = referenceMatch && Boolean(session?.reference_filename);

  const handleProcess = useCallback(async () => {
    if (!session || !studio) return;

    // Gate de mezcla (T4): con una mezcla iniciada y NO entregada no se
    // masteriza. Se registra el intento (el aviso se acredita) y se
    // retorna SIN llamar a processAudio: ni source=mix (400 del backend)
    // ni un master silencioso del original por detrás de la pantalla.
    if (isMixGateBlocked) {
      blockMasterRun();
      return;
    }

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setProcessing(true);
    setError(null);
    const watchdog = setTimeout(() => controller.abort(), PROCESS_TIMEOUT_MS);

    try {
      // Explicit source (T2/T3): a delivered mix IS the input to master.
      // Sending it instead of relying on the backend's smart default makes
      // the client's intent auditable in the request and keeps the neutral
      // parameters bit-exact against the SELECTED file (bypass unchanged).
      // The preset path (handlePresetSelect) keeps the smart default, which
      // resolves to the same file.
      const result = await studio.process(
        referenceMatchActive ? { ...params, reference_match_enabled: true } : params,
        {
          signal: controller.signal,
          presetId: activePresetId ?? undefined,
          source: hasMix ? "mix" : "original",
        },
      );
      completeProgress();
      await new Promise((r) => setTimeout(r, 600));
      setSession(result);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setError(
          t(
            "errors.processTimeout",
            "El procesamiento tardó demasiado y se canceló. Prueba de nuevo.",
          ),
        );
        return;
      }
      setError(err instanceof Error ? err.message : t("common.error", "Processing failed"));
    } finally {
      clearTimeout(watchdog);
      setProcessing(false);
      if (abortRef.current === controller) abortRef.current = null;
    }
  }, [session, studio, params, activePresetId, completeProgress, t, hasMix, isMixGateBlocked, blockMasterRun, referenceMatchActive]);


  /* ── Preset Select ─────────────────────────────────── */
  const handlePresetSelect = useCallback(
    async (presetParams: MasteringParameters, presetId?: string) => {
      if (!session || !studio) return;

      // Mismo gate (T4) que `handleProcess`: aplicar un preset TAMBIÉN es una
      // corrida de master. Sin audio mezclado entregado, el backend resolvería
      // el original por su cuenta — el usuario masterizaría en silencio lo
      // equivocado mientras su mezcla sigue viva.
      if (isMixGateBlocked) {
        blockMasterRun();
        return;
      }

      const platform = params.platform_target;
      const platformDelivery =
        platform && platform !== "custom" ? PLATFORM_DEFAULTS[platform] : undefined;

      const merged: MasteringParameters = {
        ...presetParams,
        processing_mode: params.processing_mode,
        output_sr: params.output_sr,
        strict_mode: params.strict_mode,
        ...(platform !== undefined ? { platform_target: platform } : {}),
        ...(platformDelivery
          ? {
              target_lufs_db: platformDelivery.lufs,
              limiter_ceiling_db: platformDelivery.ceiling,
            }
          : {}),
        ...(referenceMatchActive ? { reference_match_enabled: true } : {}),
      };

      setParams(merged);
      setActivePresetId(presetId ?? null);
      setError(null);

      const cached =
        presetId && params.processing_mode !== "transparent" && !referenceMatchActive
          ? presetCacheRef.current.get(presetId)
          : undefined;
      if (cached) {
        abortRef.current?.abort();
        abortRef.current = null;
        setSession(cached);
        return;
      }

      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      setProcessing(true);
      const watchdog = setTimeout(() => controller.abort(), PROCESS_TIMEOUT_MS);

      try {
        const result = await studio.process(merged, {
          signal: controller.signal,
          presetId,
        });
        completeProgress();
        // A reference-matched render is not the preset's own master: never
        // cached under the preset id.
        if (presetId && params.processing_mode !== "transparent" && !referenceMatchActive) {
          presetCacheRef.current.set(presetId, result);
        }
        await new Promise((r) => setTimeout(r, 600));
        setSession(result);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          setError(
            t(
              "errors.processTimeoutPreset",
              "El procesamiento del preset tardó demasiado y se canceló.",
            ),
          );
          return;
        }
        setError(err instanceof Error ? err.message : t("common.error", "Processing failed"));
      } finally {
        clearTimeout(watchdog);
        setProcessing(false);
        if (abortRef.current === controller) abortRef.current = null;
      }
    },
    [session, studio, params, completeProgress, t, isMixGateBlocked, blockMasterRun, referenceMatchActive],
  );

  /* ── Brik IA approved master (Bloque 5) ───────────── */
  /** Master with the parameters of an approved Brik IA proposal. Unlike
   *  `handlePresetSelect` it never answers from the preset cache (the
   *  proposal moves knobs the cached master did not have) and it names the
   *  source, so a proposal that mixed first masters that mix. Returns the
   *  new session, or null when it could not run. */
  const runBrikMaster = useCallback(
    async (
      brikParams: MasteringParameters,
      presetId: string,
      source: "original" | "mix",
    ): Promise<SessionData | null> => {
      if (!studio) return null;
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      // The proposal decides the sound and the loudness target; the user's
      // delivery format (sample rate, strict mode) is kept.
      const merged: MasteringParameters = {
        ...brikParams,
        output_sr: params.output_sr,
        strict_mode: params.strict_mode,
      };
      setParams(merged);
      setActivePresetId(presetId);
      setProcessing(true);
      setError(null);
      const watchdog = setTimeout(() => controller.abort(), PROCESS_TIMEOUT_MS);
      try {
        const result = await studio.process(merged, {
          signal: controller.signal,
          presetId,
          source,
        });
        completeProgress();
        // Not kept in the preset cache: this master carries the proposal's
        // deltas, so picking the plain preset later must render it again.
        presetCacheRef.current.delete(presetId);
        setSession(result);
        return result;
      } catch (err) {
        setError(err instanceof Error ? err.message : t("common.error", "Processing failed"));
        return null;
      } finally {
        clearTimeout(watchdog);
        setProcessing(false);
        if (abortRef.current === controller) abortRef.current = null;
      }
    },
    [studio, completeProgress, t, params.output_sr, params.strict_mode],
  );

  /* ── Reset to Original ─────────────────────────────── */
  const handleReset = useCallback(async () => {
    if (!studio) return;
    try {
      const reset = await studio.reset();
      // The backend's `reset_session_master` clears mastered_path and
      // preset_masters alongside mix_status, so the local session must
      // mirror all three: stale master pointers make isPresetCompleted()
      // report a preset as ready and the UI then requests a preset that
      // no longer exists → 404.
      // The readings of the discarded master go too: left behind, the pill
      // and the dock kept showing a master that no longer exists.
      setSession((prev) =>
        prev
          ? {
              ...prev,
              mix_status: reset.mix_status ?? "none",
              mastered_path: null,
              preset_masters: {},
              master_result: null,
              mastering_report: null,
              validation: null,
            }
          : prev,
      );
      presetCacheRef.current.clear();
    } catch (err) {
      // Nothing was discarded: keep the knobs and the master, and say so.
      setError(err instanceof Error ? err.message : t("mastering.resetFailed"));
      return;
    }
    setError(null);
    setParams(DEFAULT_PARAMS);
    setActivePresetId(null);
  }, [studio, t]);

  /* ── Restore a previous version ("Deshacer", Bloque 5C C2) ──
     The backend put the mix and master pointers back; the studio takes the
     state it answered with, drops cached presets (they belonged to the
     version being undone) and shows the restored knobs. */
  const restoreSession = useCallback((restored: SessionData) => {
    setSession((prev) =>
      prev
        ? {
            ...prev,
            status: restored.status,
            mix_status: restored.mix_status,
            mix_path: restored.mix_path,
            mix_analysis: restored.mix_analysis,
            mastered_path: restored.mastered_path,
            preset_masters: restored.preset_masters,
            master_result: restored.master_result,
            mastering_report: restored.mastering_report,
            validation: restored.validation,
            parameters: restored.parameters,
          }
        : prev,
    );
    presetCacheRef.current.clear();
    if (restored.parameters) setParams(restored.parameters);
    setError(null);
  }, []);

  /* ── Reset Workflow / Back to Upload ───────────────── */
  const handleBackToUpload = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    if (typeof window !== "undefined") {
      localStorage.removeItem("waveai-session");
      sessionStorage.removeItem("waveai-active-session");
      void idbDelSession("waveai-session");
      void idbDelSession("waveai-active-session");
    }
    setSession(null);
    setCurrentTrack(null);
    currentTrackIdRef.current = null;
    setProcessing(false);
    setError(null);
    setOverMasterWarning(null);
    setParams(DEFAULT_PARAMS);
    setStemState(createDefaultStemState());
    presetCacheRef.current.clear();
  }, []);


  /* ── Stem split ────────────────────────────────────── */
  const handleStemSplit = useCallback(async () => {
    if (!session || !studio) throw new Error("No session");
    // A project splits by project and names its stems only (Bloque 3B S5).
    return await studio.splitStems();
  }, [session, studio]);

  /* ── Download ──────────────────────────────────────── */
  const handleDownload = useCallback(
    async (format: "wav" | "mp3") => {
      if (!session || !studio) return;
      if (!session.mastered_path) {
        setError(t("errors.noMasterAvailable", "No hay master disponible para descargar. Procesá el track primero."));
        return;
      }
      setIsDownloading(true);
      setError(null);
      try {
        const blob = await studio.download(format, activePresetId ?? undefined);
        if (!blob || blob.size === 0) {
          setError(t("errors.emptyMaster", "El master descargado está vacío. Prueba de nuevo o vuelve a procesar el track."));
          setIsDownloading(false);
          return;
        }
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        const stem = (session.original_filename ?? "master").replace(/\.[^/.]+$/, "");
        const suffix = activePresetId ? `_${activePresetId}` : "_master";
        a.download = `${stem}${suffix}.${format}`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);

        setIsDownloading(false);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Download failed");
        setIsDownloading(false);
      }
    },
    [session, studio, activePresetId, t],
  );

  /* ── Keep the master in the project (Explicit) ──────── */
  const [isConsolidating, setIsConsolidating] = useState(false);

  /**
   * Keeps the active preset's master as the project's master (decision 3:
   * only the chosen master is durable) and, for an admin, downloads it (a
   * common user keeps it without a download, role gating S3). Resolves true
   * once the master is kept; failures throw with a user-facing message.
   */
  const handleConsolidateMaster = useCallback(
    async (options?: { name?: string; format?: "wav" | "mp3" }): Promise<boolean> => {
      if (!session?.project_id || !studio) return false;
      const format = options?.format ?? "wav";
      if (!activePresetId) {
        const msg = t(
          "mastering.choosePresetToKeep",
          "Elige un preset para guardar el master en tu proyecto.",
        );
        setError(msg);
        throw new Error(msg);
      }
      setIsConsolidating(true);
      setError(null);
      try {
        await chooseMaster(session.project_id, activePresetId, hasMix ? "mix" : "original");
        if (!canDownload) return true;
        const blob = await studio.download(format, activePresetId);
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        const base =
          options?.name?.trim() ||
          `${(session.original_filename ?? "master").replace(/\.[^/.]+$/, "")}_${activePresetId}`;
        const stem = base.replace(/[^a-zA-Z0-9_\-\s]/g, "").trim().replace(/\s+/g, "_");
        a.download = `${stem}.${format}`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
        return true;
      } catch (err) {
        console.error("[Mastering Consolidation Error]", err);
        const userMsg = t(
          "mastering.consolidateError",
          "No se pudo guardar el master en tu proyecto. Revisa tu conexión o intenta nuevamente.",
        );
        setError(userMsg);
        throw new Error(userMsg);
      } finally {
        setIsConsolidating(false);
      }
    },
    [session, studio, activePresetId, hasMix, canDownload, t],
  );

  /**
   * The user edits the track's genre (the detector can mislabel it). Kept on
   * the project and applied to the session's analysis, so the DSP follows it;
   * `"auto"` goes back to the detected genre. Project sessions only.
   */
  const handleGenreChange = useCallback(
    async (genre: string): Promise<void> => {
      const projectId = session?.project_id;
      if (!projectId) return;
      const state = await setProjectGenre(projectId, genre);
      setSession((prev) =>
        prev && prev.project_id === projectId
          ? { ...prev, analysis: projectStateToSession(state).analysis }
          : prev,
      );
    },
    [session?.project_id],
  );

  /* ── Open a project (URL `?project=`, library) ─────── */
  const [isLoadingTrackProject, setIsLoadingTrackProject] = useState(false);

  const handleOpenProject = useCallback(
    async (openProjectId: string, assetId?: string) => {
      abortRef.current?.abort();
      abortRef.current = null;
      setLoading(true);
      setIsLoadingTrackProject(true);
      setError(null);
      try {
        await openProject(openProjectId, assetId);
        const backend = studioBackend({ mode: "project", projectId: openProjectId });
        const state = await pollForAnalysis(() => backend.read(), ANALYSIS_TIMEOUT_MS);
        if (!state) {
          throw new Error(
            t("errors.projectOpenFailed", "No se pudo abrir el proyecto. Prueba de nuevo."),
          );
        }
        // What the last visit kept outlives the session (a restart reopens
        // it with default knobs): the project document wins when it has them.
        const intent = await loadProjectMasterIntent(openProjectId).catch(() => null);
        presetCacheRef.current.clear();
        setSession(state);
        onSessionLoaded?.(state);
        const saved = (intent?.parameters ?? state.parameters) as
          | Partial<MasteringParameters>
          | undefined;
        setParams(
          saved && Object.keys(saved).length > 0
            ? ({ ...DEFAULT_PARAMS, ...saved } as MasteringParameters)
            : genreToParams(state.analysis?.detected_genre ?? null),
        );
        if (intent?.presetId && isPresetCompleted(state, intent.presetId)) {
          setActivePresetId(intent.presetId);
        }
      } catch (err) {
        const msg =
          err instanceof ApiError && err.status === 401
            ? t(
                "errors.authenticationRequired",
                "Tu sesión de autenticación expiró o no se pudo recuperar. Inicia sesión nuevamente para continuar.",
              )
            : err instanceof ApiError
              ? t("errors.projectOpenFailed", "No se pudo abrir el proyecto. Prueba de nuevo.")
              : err instanceof Error
                ? err.message
                : t("errors.projectOpenFailed", "No se pudo abrir el proyecto. Prueba de nuevo.");
        setError(msg);
        setErrorModal({ title: t("common.error", "Error"), message: msg });
      } finally {
        setLoading(false);
        setIsLoadingTrackProject(false);
      }
    },
    [onSessionLoaded, t],
  );

  /** A library track opens its project; an older track (before projects) is listen-only. */
  const handleLoadTrackProject = useCallback(
    async (track: Track) => {
      // A track never opens by its storage key (Bloque 3B S7): an R2 original
      // already is a project in the list, anything older is read-only.
      const msg = track.storage_path?.startsWith(R2_PATH_PREFIX)
        ? t(
            "library.legacyInProjects",
            "Esta canción ya está en tus proyectos: ábrela desde la lista de proyectos.",
          )
        : t(
            "library.legacyReadOnly",
            "Esta canción es anterior a los proyectos: puedes escucharla y descargarla, pero no editarla.",
          );
      setError(msg);
      setErrorModal({ title: t("common.error", "Error"), message: msg });
    },
    [t],
  );

  /* ── Over-master confirmations ─────────────────────── */
  const handleOverMasterConfirm = useCallback(async () => {
    if (!overMasterWarning) return;
    const { analyzedSession, mappedParams } = overMasterWarning;
    setOverMasterWarning(null);
    const backend = studioForSession(analyzedSession, sessionIdentity);
    if (!backend) return;

    setProcessing(true);
    const controller = new AbortController();
    abortRef.current = controller;
    const watchdog = setTimeout(() => controller.abort(), PROCESS_TIMEOUT_MS);

    try {
      const processed = await backend.process(mappedParams, { signal: controller.signal });
      completeProgress();
      await new Promise((r) => setTimeout(r, 300));
      setSession(processed);
      onSessionLoaded?.(processed);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setError(
          t(
            "errors.processTimeoutRetry",
            'El procesamiento tardó demasiado y se canceló. Apretá "Procesar con estos parámetros" para reintentar.',
          ),
        );
        return;
      }
      setError(err instanceof Error ? err.message : "Processing failed");
    } finally {
      clearTimeout(watchdog);
      setProcessing(false);
      if (abortRef.current === controller) abortRef.current = null;
    }
  }, [overMasterWarning, completeProgress, onSessionLoaded, sessionIdentity, t]);

  const handleOverMasterCancel = useCallback(() => {
    setOverMasterWarning(null);
  }, []);

  return {
    session,
    setSession,
    handleGenreChange,
    hasMix,
    handleMixSettled,
    /* ── Mix gate (T4) ── */
    mixStatus,
    isMixGateBlocked,
    mixGateAttempted,
    mixGateNotice,
    mixGateCtaLabel,
    currentTrack,
    setCurrentTrack,
    isUploadingToCloud,
    cloudUploadError,
    loading,
    uploadProgress,
    uploadBurst,
    masterBurst,
    processing,
    progress,
    error,
    setError,
    errorModal,
    setErrorModal,
    overMasterWarning,
    params,
    setParams,
    referenceMatch: referenceMatchActive,
    setReferenceMatch,
    activePresetId,
    setActivePresetId,
    autosaveStatus,
    forceSave,
    stemState,
    setStemState,
    isConsolidating,
    isLoadingTrackProject,
    handleFileSelected,
    handleProcess,
    handlePresetSelect,
    runBrikMaster,
    handleReset,
    restoreSession,
    handleBackToUpload,
    handleStemSplit,
    isDownloading,
    isRestoring,
    handleDownload,
    handleConsolidateMaster,
    handleLoadTrackProject,
    handleOpenProject,
    studio,
    handleOverMasterConfirm,
    handleOverMasterCancel,
  };
}

