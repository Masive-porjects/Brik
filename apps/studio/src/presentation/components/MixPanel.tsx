"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  Download,
  Eye,
  EyeOff,
  Info,
  Loader2,
  Music2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { type MixResult } from "@/lib/api";
import { useMediaSrc, type MediaLocator } from "@/adapters/api/useMediaSrc";
import { saveMedia } from "@/adapters/api/mediaDownload";
import type { StudioBackend } from "@/features/mastering/studioBackend";
import { genreDisplayLabel } from "@/lib/audioUtils";
import MixWaveformAB from "@/presentation/components/MixWaveformAB";
import MixStatusStream from "@/presentation/components/MixStatusStream";
import { MIX_STATUS_STAGES } from "@/presentation/components/mixI18n";
import AgentStemStack from "@/features/mastering/components/AgentStemStack";
import { useAgentStudioStore } from "@/features/mastering/store/agentStudioStore";
import { useTranslation } from "@/i18n";
import { useHasFullAccess } from "@/features/auth/hooks/useHasFullAccess";

/* ── Módulo: tokens semánticos de globals.css (dark por defecto,
   light con html[data-theme="light"]). Los acentos de marca (verde
   #00d4aa/#10b981, rojo de error, gradiente del ring) quedan fijos:
   funcionan en ambos temas. ──────────────────────────────── */

interface MixPanelProps {
  /** What is open: a guest's demo session or a signed-in user's project. */
  studio: StudioBackend | null;
  /** ``session.mix_path`` de una sesión recargada con mix ya generado. */
  sessionMixPath?: string | null;
  /** ``session.mix_analysis`` persistido (espejo del header X-Mix-Result). */
  sessionMixAnalysis?: MixResult | null;
  disabled?: boolean;
  /** ``session.analysis.detected_genre`` — alimenta el mini-panel IA. */
  genreHint?: string | null;
  /** ``hasMix`` del backend (``session.mix_status === "completed"``, T2):
   *  hay una mezcla ENTREGADA y masterizable. Etiqueta la tarjeta del
   *  resultado; el master usa el mismo booleano como ``source=mix``. */
  hasMix: boolean;
  /** Notifica que el POST /mix terminó (éxito o fallo) para que el padre
   *  relea la sesión y sincronice ``mix_status``. */
  onMixSettled?: () => void;
  /** Modo global Manual/Asistente IA (switch del navbar). Gobierna el
   *  mini-panel de recomendaciones IA del módulo. */
  mode: "manual" | "ai";
  /** Acción "Masterizar": carga la vista de mastering (tab "modules")
   *  para continuar el proceso. Habilitado solo con mix terminado. */
  onMasterize?: () => void;
}

/**
 * Etapas del progreso mientras corre el POST /mix.
 * Honestidad: la cadena DSP (``MIX_STATUS_STAGES``) es SIEMPRE cierta
 * (existe en ``mix_engine.build_mix``) y el engine reporta cada
 * ``(percent, stage)`` real. La UI no interpola nada: muestra el número y la
 * etapa que el backend midió, y mientras no hay número (Demucs no expone
 * callback) el anillo gira indeterminado.
 */

/**
 * Formatea segundos como mm:ss (o segundos con decimal si es corto).
 */
function formatDuration(seconds: number): string {
  if (seconds >= 60) {
    const m = Math.floor(seconds / 60);
    const s = Math.round(seconds % 60);
    return `${m}:${String(s).padStart(2, "0")}`;
  }
  return `${seconds.toFixed(1)} s`;
}

/* ── Grilla de análisis (tokens semánticos) ──────────────
   Renderiza SOLO los campos presentes en el payload — nunca
   inventa datos que el backend no midió. */
function MixAnalysisGrid({ result }: { result: MixResult }) {
  const { t } = useTranslation();
  const cells: { label: string; value: string }[] = [];

  if (typeof result.tempo_bpm === "number") {
    cells.push({ label: "BPM", value: String(Math.round(result.tempo_bpm)) });
  }
  if (typeof result.genre === "string" && result.genre && result.genre !== "other") {
    cells.push({ label: t("mezcla.genre"), value: genreDisplayLabel(result.genre) });
  }
  if (typeof result.genre_confidence === "number") {
    cells.push({
      label: t("mezcla.confidence"),
      value: `${Math.round(result.genre_confidence * 100)}%`,
    });
  }
  if (typeof result.sample_rate === "number") {
    cells.push({ label: t("mezcla.sampleRate"), value: `${result.sample_rate} Hz` });
  }
  if (typeof result.duration_seconds === "number") {
    cells.push({ label: t("mezcla.duration"), value: formatDuration(result.duration_seconds) });
  }

  const qc = result.qc_report as
    | { summary?: { all_ok?: boolean; flagged?: unknown[] } }
    | null
    | undefined;

  // T6 — celdas honestas de balance: SOLO cuando el payload las trae.
  // ``trim_report`` = faders manuales aplicados; ``balance_report`` = lo
  // que el auto-balance midió/corrigió. Nunca se inventan datos.
  const stemLabel: Record<string, string> = {
    drums_db: t("mezcla.stemDrums"),
    bass_db: t("mezcla.stemBass"),
    other_db: t("mezcla.stemOther"),
    vocals_db: t("mezcla.stemVocals"),
  };
  const fmtGains = (gains?: Record<string, number>) =>
    (gains ? Object.entries(gains) : [])
      .filter(([, db]) => db !== 0)
      .map(
        ([key, db]) =>
          `${stemLabel[key] ?? key} ${db > 0 ? "+" : ""}${db.toFixed(1)} dB`,
      )
      .join(" · ");
  const trimReport = result.trim_report as
    | { gains?: Record<string, number> }
    | null
    | undefined;
  const balanceReport = result.balance_report as
    | { gains?: Record<string, number> }
    | null
    | undefined;
  const trimGainsText = fmtGains(trimReport?.gains);
  const balanceGainsText = fmtGains(balanceReport?.gains);
  if (trimGainsText) cells.push({ label: t("mezcla.balance"), value: trimGainsText });
  if (balanceGainsText)
    cells.push({ label: t("mezcla.autoBalance"), value: balanceGainsText });

  // P5 — carácter: solo se reporta cuando el stage corrió. El badge muestra
  // el perfil que el backend aplicó (commercial_alt_pop hoy); el seed queda
  // fuera de la UI (default determinístico).
  const characterReport = result.character_report as
    | { profile?: string | null }
    | null
    | undefined;
  if (characterReport?.profile) {
    cells.push({
      label: t("mezcla.characterReport"),
      value: characterReport.profile,
    });
  }

  if (cells.length === 0 && !qc) return null;

  return (
    <div className="mt-4 border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
      <p
        className="mb-2.5 text-[10px] font-bold uppercase tracking-[0.16em]"
        style={{ color: "var(--text-secondary)" }}
      >
        {t("mezcla.mixAnalysisTitle")}
      </p>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
        {cells.map((cell) => (
          <div key={cell.label} className="min-w-0 text-center">
            <p
              className="truncate font-mono text-sm font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              {cell.value}
            </p>
            <p
              className="mt-0.5 text-[9px] uppercase tracking-wider"
              style={{ color: "var(--text-muted)" }}
            >
              {cell.label}
            </p>
          </div>
        ))}
        {qc && (
          <div
            className="flex min-w-0 items-center justify-center gap-1.5 text-sm font-semibold"
            style={{
              color: qc.summary?.all_ok === false ? "#b45309" : "#10b981",
            }}
            title={
              qc.summary?.all_ok === false &&
              Array.isArray(qc.summary.flagged) &&
              qc.summary.flagged.length > 0
                ? t("mezcla.qcFlagged", { checks: qc.summary.flagged.join(", ") })
                : undefined
            }
          >
            <ShieldCheck size={13} />
            QC: {qc.summary?.all_ok === false ? t("mezcla.qcReview") : t("mezcla.qcOk")}
          </div>
        )}
      </div>
    </div>
  );
}

/* ── Faders de Balance (T6) ────────────────────────────────
   Contrato del backend (T5): claves ``*_db`` de los 4 stems, rango
   ±6 dB, 0 = neutral (sin ``trim_report``). El valor mostrado se clampa
   a la banda y el estado se commitea AL SOLTAR el fader (el arrastre vive
   solo en el draft local — el mix lee faders commiteados). */
const STEM_FADERS: { key: string; labelKey: string }[] = [
  { key: "drums_db", labelKey: "stemDrums" },
  { key: "bass_db", labelKey: "stemBass" },
  { key: "other_db", labelKey: "stemOther" },
  { key: "vocals_db", labelKey: "stemVocals" },
];
const FADER_DEFAULTS: Record<string, number> = {
  drums_db: 0,
  bass_db: 0,
  other_db: 0,
  vocals_db: 0,
};
const FADER_BAND = 6.0;

/* ── Watchdog del submit del job de mezcla ──────────────────────────
    El submit devuelve un 202 con un ``job_id`` en milisegundos, así que
    este timeout ya NO protege la request: protege el POLLING. Si el job
    nunca resuelve, el cliente deja de preguntar en vez de quedarse colgado
    para siempre. Alineado con ``PROCESS_TIMEOUT_MS`` de
    ``useMasteringWorkflow``: la mezcla nunca debe bloquear la UI más
    tiempo que el master. */
const MIX_TIMEOUT_MS = 600_000;

/* ── Intervalo de polling del job ────────────────────────────────────
    2 s es un balance entre timely UI feedback y no martillar el backend
    con una request cada frame. El backend responde con el estado real
    (incluido "el worker murió"), así que no hace falta backoff: no
    estamos midiendo nada aquí, solo preguntando. */
const MIX_POLL_MS = 2_000;


function FaderControl({
  label,
  value,
  disabled,
  onCommit,
}: {
  label: string;
  value: number;
  disabled: boolean;
  onCommit: (db: number) => void;
}) {
  const [draft, setDraft] = useState<number | null>(null);
  const shown = draft ?? value;
  const clamp = Math.max(-FADER_BAND, Math.min(FADER_BAND, shown));
  const commit = useCallback(() => {
    if (draft !== null && draft !== value) onCommit(draft);
    setDraft(null);
  }, [draft, value, onCommit]);
  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between gap-2">
        <span
          className="truncate text-[10px] font-semibold uppercase tracking-wider"
          style={{ color: "var(--text-secondary)" }}
        >
          {label}
        </span>
        <span
          className="font-mono text-xs font-bold tabular-nums"
          style={{
            color: clamp === 0 ? "var(--text-muted)" : "var(--text-primary)",
          }}
        >
          {clamp === 0 ? "0 dB" : `${clamp > 0 ? "+" : ""}${clamp.toFixed(1)} dB`}
        </span>
      </div>
      <input
        type="range"
        min={-FADER_BAND}
        max={FADER_BAND}
        step={0.5}
        value={shown}
        disabled={disabled}
        aria-label={`${label} (dB)`}
        onChange={(e) => setDraft(Number(e.currentTarget.value))}
        onPointerUp={commit}
        onKeyUp={commit}
        onBlur={commit}
        className="mt-2 w-full cursor-pointer accent-[var(--accent-primary)] disabled:cursor-not-allowed disabled:opacity-40"
      />
      <p className="mt-0.5 text-[9px]" style={{ color: "var(--text-muted)" }}>
        Rango ±6 dB
      </p>
    </div>
  );
}

export default function MixPanel({
  studio,
  sessionMixPath,
  sessionMixAnalysis,
  disabled,
  genreHint,
  hasMix,
  onMixSettled,
  mode,
  onMasterize,
}: MixPanelProps) {
  const { t } = useTranslation();
  const studioKey = studio?.storeKey ?? null;
  const storeCompletedStems = useAgentStudioStore((state) => state.completedStems);
  const storeStemSessionId = useAgentStudioStore((state) => state.activeStemSessionId);
  const storeStemPresence = useAgentStudioStore((state) => state.stemPresence);
  const activeSessionStems =
    studioKey && storeStemSessionId === studioKey
      ? storeCompletedStems.filter((name) => storeStemPresence[name] !== false)
      : [];
  const [mixing, setMixing] = useState(false);
  const [mixUrl, setMixUrl] = useState<string | null>(null);
  const [mixResult, setMixResult] = useState<MixResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cancelled, setCancelled] = useState(false);
  // Progreso REAL del job: lo reporta el backend, no lo simula la UI. Antes
  // esto avanzaba con un ticker de etapas por segundo (``stageMsForDuration``)
  // que llegaba a 95% sin que nadie hubiera medido nada. Ahora solo sube a 100
  // cuando el WAV está de verdad en R2.
  const [progressPct, setProgressPct] = useState(0);
  // Etapa REAL que el engine reporta junto al porcentaje (``split``, ``pan``,
  // ``eq``…). Mientras el % es 0 (Demucs, que no expone callback) el anillo
  // gira indeterminado y esta etapa es la única señal de avance verdadera.
  const [mixStage, setMixStage] = useState<string | null>(null);

  // Sesión restaurada con mix ya hecho → el resultado se muestra al abrir;
  // la pill permite ocultarlo/mostrarlo.
  const [showResult, setShowResult] = useState(() => Boolean(sessionMixPath));
  // Valor previo de sessionMixPath para el ajuste en render (evita
  // setState-in-effect): cuando la sesión llega con mix ya generado DESPUÉS
  // del mount (restauración asíncrona), mostramos el resultado.
  const [prevSessionMixPath, setPrevSessionMixPath] = useState(sessionMixPath);
  // v6 — dimensión espacial (Delay + Reverb): elección POR MEZCLA, no
  // persistida. ON por defecto (comportamiento actual); OFF = routing
  // Paso 03 (el backend omite dimension_report y la etapa "dimension" no
  // aparece). Se deshabilita mientras corre el POST /mix.
  const [dimensionEnabled, setDimensionEnabled] = useState(true);
  // T6 — Balance: auto-balance opcional (default OFF = neutral) + faders
  // manuales por stem (±6 dB, contrato T1/T5). Elección POR MEZCLA, no
  // persistida. Se deshabilitan mientras corre el POST /mix.
  const [autoBalance, setAutoBalance] = useState(false);
  const [faderValues, setFaderValues] =
    useState<Record<string, number>>(FADER_DEFAULTS);
  // P5 — carácter analógico (textura commercial_alt_pop). Elección por
  // mezcla, no persistida (igual que dimensión/auto-balance). Apagado =
  // render neutral (sin character_report). Solo el render principal se
  // texturiza; las versiones alternativas y variantes creativas quedan
  // limpias por construcción.
  const [characterEnabled, setCharacterEnabled] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  // Watchdog del submit + polling: si el job nunca resuelve en
  // MIX_TIMEOUT_MS, dejamos de preguntar en vez de quedarnos colgados.
  // ``timedOutRef`` distingue el timeout del cancel explícito del usuario
  // (ambos llegan como AbortError).
  const watchdogRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const timedOutRef = useRef(false);
  // Controller del polling, aparte del submit: cancelar tiene que abortar
  // las DOS requests, no solo la que ya terminó. No es estado de render
  // porque el abort necesita leerlo sin re-suscribirse.
  const pollAbortRef = useRef<AbortController | null>(null);

  // Limpia el polling al desmontar: sin esto, un mix en vuelo seguiría
  // golpeando el backend y, peor, haría setState sobre un componente
  // desmontado (el warning de React 18+ y una fuga de memoria real).
  useEffect(() => {
    return () => {
      if (watchdogRef.current) {
        clearTimeout(watchdogRef.current);
        watchdogRef.current = null;
      }
      abortRef.current?.abort();
      pollAbortRef.current?.abort();
    };
  }, []);

  // La sesión puede llegar con mix ya generado después del mount
  // (restauración asíncrona): ajuste de estado durante el render cuando
  // cambia sessionMixPath (patrón recomendado: nunca setState-in-effect).
  if (prevSessionMixPath !== sessionMixPath) {
    setPrevSessionMixPath(sessionMixPath);
    if (sessionMixPath) setShowResult(true);
  }

  const clearWatchdog = useCallback(() => {
    if (watchdogRef.current) {
      clearTimeout(watchdogRef.current);
      watchdogRef.current = null;
    }
  }, []);

  const sleep = (ms: number, signal: AbortSignal) =>
    new Promise<void>((resolve, reject) => {
      if (signal.aborted) {
        reject(new DOMException("Aborted", "AbortError"));
        return;
      }
      const timer = setTimeout(resolve, ms);
      signal.addEventListener(
        "abort",
        () => {
          clearTimeout(timer);
          reject(new DOMException("Aborted", "AbortError"));
        },
        { once: true },
      );
    });

  const handleMix = useCallback(async () => {
    if (!studio || mixing) return;
    // Re-mezcla: aborta el submit/poll anterior si quedó en vuelo.
    abortRef.current?.abort();
    pollAbortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const pollController = new AbortController();
    pollAbortRef.current = pollController;

    // Watchdog del submit + polling: si el job no resuelve en
    // MIX_TIMEOUT_MS, dejamos de preguntar en vez de quedar colgados.
    timedOutRef.current = false;
    clearWatchdog();
    watchdogRef.current = setTimeout(() => {
      timedOutRef.current = true;
      controller.abort();
      pollController.abort();
    }, MIX_TIMEOUT_MS);

    setMixing(true);
    setError(null);
    setCancelled(false);
    // Re-mezcla: ocultar el resultado previo mientras procesa.
    setShowResult(false);
    setProgressPct(0);
    setMixStage(null);

    try {
      // Paso 1 — submit: 202 + job_id en milisegundos. El audio ya está
      // subido, así que no hay transferencia en vuelo: la UI queda libre
      // desde este punto, que es justo lo que mata el 502/504 del edge.
      const stemTrims = Object.fromEntries(
        Object.entries(faderValues).filter(([, db]) => db !== 0),
      );
      const accepted = await studio.submitMix(
        { dimensionEnabled, autoBalance, stemTrims, character: characterEnabled ? "commercial_alt_pop" : undefined },
        controller.signal,
      );

      // Paso 2 — polling. El backend reporta el estado real del job
      // (incluido "el worker murió"), así que cada tick es un dato
      // verdadeiro, no una interpolación.
      let terminal = false;
      while (!terminal) {
        await sleep(MIX_POLL_MS, pollController.signal);
        const state = await studio.mixJobState(accepted.job_id, pollController.signal);
        setProgressPct(state.progress ?? 0);
        setMixStage(state.stage ?? null);
        if (state.status === "completed") {
          terminal = true;
          clearWatchdog();
          setProgressPct(100);
          const downloadUrl = state.result?.download_url;
          if (downloadUrl) {
            // El WAV vive en R2, no en un blob local: por eso ya NO
            // revocamos nada aquí. La URL presignada caduca, y por eso el
            // backend la regenera al leer el job (no se persiste muerta).
            setMixUrl(downloadUrl);
            setMixResult(state.result?.analysis ?? null);
            setShowResult(true);
          } else {
            // Job completado sin URL utilizable: no fingimos éxito.
            setError(t("mezcla.jobInterrupted"));
          }
        } else if (state.status === "error") {
          terminal = true;
          clearWatchdog();
          setError(
            state.error || t("mezcla.jobInterrupted"),
          );
        }
      }
      onMixSettled?.();
    } catch (e) {
      const isAbort = (e as { name?: string })?.name === "AbortError";
      // El estado de mezcla cambió igual (failed / processing tras abort):
      // sincronizamos para no arrastrar un `hasMix` viejo.
      onMixSettled?.();
      if (isAbort && timedOutRef.current) {
        setCancelled(false);
        setError(t("mezcla.jobTimeout"));
      } else if (isAbort) {
        // Cancelación explícita del usuario: estado informativo, NO un fallo.
        // (El backend puede seguir procesando server-side; el cliente deja
        // de esperar y no marca done.)
        setCancelled(true);
      } else {
        setError(
          e instanceof Error ? e.message : t("mezcla.mixFailed"),
        );
      }
    } finally {
      clearWatchdog();
      if (abortRef.current === controller) abortRef.current = null;
      if (pollAbortRef.current === pollController) pollAbortRef.current = null;
      setMixing(false);
    }
  }, [studio, mixing, clearWatchdog, dimensionEnabled, autoBalance, faderValues, characterEnabled, onMixSettled, t]);

  const handleCancel = useCallback(() => {
    abortRef.current?.abort();
    pollAbortRef.current?.abort();
    // El catch hace el resto: marca `cancelled` y baja `mixing`.
  }, []);

  // Sesión recargada con mix ya hecho: el player usa la URL estable del
  // backend (nunca se re-mezcla automáticamente).
  const hasMixed = Boolean(mixUrl || sessionMixPath);
  const audioSrc: MediaLocator | null = studio
    ? mixUrl ?? (sessionMixPath ? studio.media("mix") : null)
    : null;
  // The file behind the download button: a blob (guest) or a signed URL.
  const mixDownloadHref = useMediaSrc(audioSrc).src;
  // Downloads are for admins only (role gating S3); playback stays.
  const canDownload = useHasFullAccess();
  const analysis = mixResult ?? sessionMixAnalysis ?? null;

  // Etapas del feed de progreso: la cadena DSP real de ``build_mix``,
  // filtrada por dimensionEnabled (OFF = la etapa "dimension" no se aplica
  // en el backend y no aparece en la UI). El orden es el de la cadena.
  const stages = useMemo(
    () =>
      MIX_STATUS_STAGES.filter(
        (stage) => dimensionEnabled || stage.id !== "dimension",
      ).map((stage) => ({
        ...stage,
        label: t(`mezcla.stages.${stage.id}`),
      })),
    [dimensionEnabled, t],
  );

  // Etapa actual del engine traducida al índice de `stages` (-1 = todavía no
  // sabemos). Con ``dimension_enabled: false`` el backend nunca reporta
  // "dimension", así que el índice no se corre: se busca por id.
  const activeStageIndex = useMemo(() => {
    if (!mixStage) return -1;
    return stages.findIndex((stage) => stage.id === mixStage);
  }, [mixStage, stages]);

  // Género real del análisis (chip + panel IA). "other" se normaliza a "Otro".
  const rawGenre =
    genreHint && genreHint !== "other"
      ? genreHint
      : analysis?.genre && analysis.genre !== "other"
        ? analysis.genre
        : null;
  const genreLabel = genreDisplayLabel(rawGenre);

  // Recomendaciones del modo IA — SOLO datos reales ya disponibles
  // (análisis de sesión vía genreHint + mixResult/sessionMixAnalysis).
  const qc = analysis?.qc_report as
    | { summary?: { all_ok?: boolean; flagged?: unknown[] } }
    | null
    | undefined;
  const aiCells: { label: string; value: string }[] = [];
  if (rawGenre) aiCells.push({ label: t("mezcla.genre"), value: genreLabel });
  if (typeof analysis?.tempo_bpm === "number") {
    aiCells.push({ label: t("mezcla.tempo"), value: `${Math.round(analysis.tempo_bpm)} BPM` });
  }
  if (typeof analysis?.genre_confidence === "number") {
    aiCells.push({
      label: t("mezcla.confidence"),
      value: `${Math.round(analysis.genre_confidence * 100)}%`,
    });
  }
  if (qc) {
    aiCells.push({
      label: t("mezcla.qc"),
      value: qc.summary?.all_ok === false ? t("mezcla.qcReview") : t("mezcla.qcOk"),
    });
  }

  return (
    <div className="relative w-full">
      {/* ── Mini-panel del Asistente IA (datos reales del análisis) ── */}
      {mode === "ai" && (
        <motion.div
          initial={{ opacity: 0, height: 0 }}
          animate={{ opacity: 1, height: "auto" }}
          transition={{ duration: 0.25 }}
          className="overflow-hidden border-b"
          style={{ borderColor: "var(--border-subtle)", background: "var(--surface-hover)" }}
        >
          <div className="px-4 py-3">
            <p
              className="mb-2 text-[10px] font-bold uppercase tracking-[0.16em]"
              style={{ color: "var(--text-secondary)" }}
            >
              {t("mezcla.analysisRecommendations")}
            </p>
            {aiCells.length > 0 ? (
              <div className="flex flex-wrap items-center gap-2">
                {aiCells.map((cell) => (
                  <span
                    key={cell.label}
                    className="rounded-full px-3 py-1 text-xs font-semibold"
                    style={{
                      background: "var(--bg-elevated)",
                      border: "1px solid var(--border-subtle)",
                      color: "var(--text-primary)",
                    }}
                  >
                    {cell.value}{" "}
                    <span
                      className="text-[10px] font-medium normal-case"
                      style={{ color: "var(--text-muted)" }}
                    >
                      {cell.label}
                    </span>
                  </span>
                ))}
              </div>
            ) : (
              <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                {t("mezcla.analysisPending")}
              </p>
            )}
          </div>
        </motion.div>
      )}

      {/* ── Título de sección + badges / acción primaria ── */}
      <div className="flex flex-wrap items-start justify-between gap-3 px-4 pt-4">
        <div>
          <h2
            className="text-lg font-bold"
            style={{ color: "var(--text-primary)", letterSpacing: "-0.02em" }}
          >
            {t("mezcla.panelTitle")}
          </h2>
          <p className="mt-0.5 text-xs" style={{ color: "var(--text-secondary)" }}>
            {t("mezcla.panelSubtitle")}
          </p>
        </div>

        <div className="flex items-center gap-2">
          {hasMixed ? (
            <>
              {/* Pill de acción: muestra/oculta el panel de resultado.
                  Ojo = toggle de visibilidad, NO badge de estado. */}
              <button
                onClick={() => setShowResult((v) => !v)}
                disabled={!hasMixed || mixing}
                aria-pressed={hasMixed && showResult}
                title={
                  hasMixed
                    ? t("mezcla.showHideResultTitle")
                    : t("mezcla.noMixYet")
                }
                className="flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition-all duration-300 hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
                style={{
                  background: "var(--surface-hover)",
                  borderColor: "var(--border-subtle)",
                  color: "var(--text-primary)",
                }}
              >
                {showResult ? <EyeOff size={13} /> : <Eye size={13} />}
                {t("mezcla.showPanel")}
              </button>
              {/* Pill "Volver a Mezclar": re-procesa el mix (mismo click que
                  el botón primario de v1, ahora como pill verde). */}
              <button
                onClick={handleMix}
                disabled={disabled || mixing}
                title={t("mezcla.remixTitle")}
                className="flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold transition-all duration-300 hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
                style={{
                  background: "rgba(48, 209, 88, 0.12)",
                  border: "1px solid rgba(48, 209, 88, 0.2)",
                  color: "#30d158",
                }}
              >
                {mixing ? (
                  <>
                    <Loader2 size={13} className="animate-spin" />
                    {t("mezcla.mixing")}
                  </>
                ) : (
                  <>
                    <RefreshCw size={13} />
                    {t("mezcla.remix")}
                  </>
                )}
              </button>
            </>
          ) : (
            <button
              onClick={handleMix}
              disabled={disabled || mixing || !studio}
              className="flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold text-white transition-all duration-300 hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
              style={{
                background: "linear-gradient(135deg, #10b981, #00d4aa)",
                boxShadow: "0 4px 12px rgba(16, 185, 129, 0.25)",
              }}
            >
              {mixing ? (
                <>
                  <Loader2 size={16} className="animate-spin" /> {t("mezcla.mixing")}
                </>
              ) : (
                <>
                  <Music2 size={16} /> {t("mezcla.mixAudio")}
                </>
              )}
            </button>
          )}
        </div>
      </div>

      {/* ── Opciones de la mezcla: dimensión espacial (Delay + Reverb).
          v6 — elección por mezcla (no persistida), default ON; se
          deshabilita mientras corre el POST /mix. OFF = routing Paso 03
          (backend omite dimension_report). */}
      <div className="flex w-full flex-wrap items-center gap-2.5 border-t border-[var(--border-subtle)] py-5">
        <button
          type="button"
          role="switch"
          aria-checked={dimensionEnabled}
          aria-label={t("mezcla.spatialDimension")}
          onClick={() => setDimensionEnabled((v) => !v)}
          disabled={mixing}
          className="relative h-5 w-9 shrink-0 rounded-full transition-colors duration-200 disabled:cursor-not-allowed disabled:opacity-40"
          style={{
            background: dimensionEnabled
              ? "var(--accent-primary)"
              : "var(--surface-active)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          <span
            className="absolute left-0.5 top-0.5 h-3.5 w-3.5 rounded-full bg-white shadow transition-transform duration-200"
            style={{
              transform: dimensionEnabled ? "translateX(1rem)" : "translateX(0)",
            }}
          />
        </button>
        <div className="min-w-0">
          <p
            className="text-xs font-medium"
            style={{ color: "var(--text-primary)" }}
          >
            {t("mezcla.spatialDimension")}
          </p>
          <p
            className="text-[10px] leading-relaxed"
            style={{ color: "var(--text-muted)" }}
            title={t("mezcla.spatialDimensionTooltip")}
          >
            {t("mezcla.spatialDimensionHint")}
          </p>
        </div>
      </div>

      {/* ── Balance: auto-balance opcional + faders manuales por stem (T6).
          Elección por mezcla (no persistida); apagado = neutral (payload
          previo exacto). El fader del usuario queda SIEMPRE visible y
          relativo al resultado del motor (spec: el motor propone, el humano
          decide). Se deshabilita mientras corre el POST /mix. */}
      <div className="w-full border-t border-[var(--border-subtle)] py-5">
        <p
          className="mb-2 text-[10px] font-bold uppercase tracking-[0.16em]"
          style={{ color: "var(--text-secondary)" }}
        >
          {t("mezcla.balance")}
        </p>
        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            role="switch"
            aria-checked={autoBalance}
            aria-label={t("mezcla.autoBalance")}
            onClick={() => setAutoBalance((v) => !v)}
            disabled={mixing}
            className="relative h-5 w-9 shrink-0 rounded-full transition-colors duration-200 disabled:cursor-not-allowed disabled:opacity-40"
            style={{
              background: autoBalance
                ? "var(--accent-primary)"
                : "var(--surface-active)",
              border: "1px solid var(--border-subtle)",
            }}
          >
            <span
              className="absolute left-0.5 top-0.5 h-3.5 w-3.5 rounded-full bg-white shadow transition-transform duration-200"
              style={{
                transform: autoBalance ? "translateX(1rem)" : "translateX(0)",
              }}
            />
          </button>
          <div className="min-w-0">
            <p
              className="text-xs font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              {t("mezcla.autoBalance")}
            </p>
            <p
              className="text-[10px] leading-relaxed"
              style={{ color: "var(--text-muted)" }}
              title={t("mezcla.autoBalanceTooltip")}
            >
              {t("mezcla.autoBalanceHint")}
            </p>
          </div>
        </div>
        <div className="mt-3 grid grid-cols-2 md:grid-cols-4 gap-4">
          {STEM_FADERS.map(({ key, labelKey }) => (
            <FaderControl
              key={key}
              label={t(`mezcla.${labelKey}`)}
              value={faderValues[key] ?? 0}
              disabled={mixing}
              onCommit={(db) =>
                setFaderValues((prev) =>
                  prev[key] === db ? prev : { ...prev, [key]: db },
                )
              }
            />
          ))}
        </div>
        {studio && (activeSessionStems.length > 0 || hasMixed) && (
          <div className="mt-4 w-full">
            <AgentStemStack
              studio={studio}
              stemNames={activeSessionStems.length > 0 ? activeSessionStems : undefined}
            />
          </div>
        )}
      </div>

      {/* ── Círculo de carga por etapas — solo mientras corre el /mix ──
          El anillo avanza con `progressPct` (reportado por el engine; nunca
          llega a 100 hasta la respuesta real del backend). El feed
          secuencial de etapas DSP (MixStatusStream) vive debajo del anillo. */}
      {/* ── Carácter: textura analógica (P5). Elección por mezcla (no
          persistida); apagado = render neutral (sin character_report). El
          perfil soportado hoy es commercial_alt_pop (Twenty One Pilots /
          post-punk moderno); el seed queda oculto (default determinístico
          del backend). Se deshabilita mientras corre el POST /mix. */}
      <div className="w-full border-t border-[var(--border-subtle)] py-5">
        <p
          className="mb-2 text-[10px] font-bold uppercase tracking-[0.16em]"
          style={{ color: "var(--text-secondary)" }}
        >
          {t("mezcla.characterLabel")}
        </p>
        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            role="switch"
            aria-checked={characterEnabled}
            aria-label={t("mezcla.characterLabel")}
            onClick={() => setCharacterEnabled((v) => !v)}
            disabled={mixing}
            className="relative h-5 w-9 shrink-0 rounded-full transition-colors duration-200 disabled:cursor-not-allowed disabled:opacity-40"
            style={{
              background: characterEnabled
                ? "var(--accent-primary)"
                : "var(--surface-active)",
              border: "1px solid var(--border-subtle)",
            }}
          >
            <span
              className="absolute left-0.5 top-0.5 h-3.5 w-3.5 rounded-full bg-white shadow transition-transform duration-200"
              style={{
                transform: characterEnabled ? "translateX(1rem)" : "translateX(0)",
              }}
            />
          </button>
          <div className="min-w-0">
            <p
              className="text-xs font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              {t("mezcla.characterLabel")}
            </p>
            <p
              className="text-[10px] leading-relaxed"
              style={{ color: "var(--text-muted)" }}
              title={t("mezcla.characterHint")}
            >
              {t("mezcla.characterHint")}
            </p>
          </div>
        </div>
      </div>

      {mixing && (
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.25 }}
          className="flex flex-col items-center gap-3 px-4 pt-6"
        >
          <div className="relative flex items-center justify-center">
            {/* Halo suave detrás del anillo */}
            <div
              className="absolute rounded-full"
              style={{
                width: 168,
                height: 168,
                background:
                  "radial-gradient(circle, rgba(0, 212, 170, 0.08) 0%, transparent 70%)",
              }}
              aria-hidden="true"
            />

            {/* Anillo de progreso */}
            <div className="relative">
              <svg width={128} height={128} className="-rotate-90">
                <defs>
                  <linearGradient
                    id="mix-ring-gradient"
                    x1="0%"
                    y1="0%"
                    x2="100%"
                    y2="100%"
                  >
                    <stop offset="0%" stopColor="#00d4aa" />
                    <stop offset="100%" stopColor="#5e5ce6" />
                  </linearGradient>
                </defs>
                {/* Track de fondo */}
                <circle
                  cx={64}
                  cy={64}
                  r={58}
                  fill="none"
                  stroke="var(--border)"
                  strokeWidth={6}
                />
                {/* Arco de progreso. Con un % medido: dashoffset real. Con
                    0 % todavía no hay número (Demucs no expone callback, así
                    que el engine reporta 0 hasta terminar la separación):
                    un arco corto girando dice "trabajando" en vez de un 0 %
                    congelado. */}
                {progressPct === 0 ? (
                  <g
                    className="animate-spin"
                    style={{ transformOrigin: "64px 64px" }}
                  >
                    <circle
                      cx={64}
                      cy={64}
                      r={58}
                      fill="none"
                      stroke="url(#mix-ring-gradient)"
                      strokeWidth={6}
                      strokeLinecap="round"
                      strokeDasharray={`${2 * Math.PI * 58 * 0.22} ${
                        2 * Math.PI * 58
                      }`}
                    />
                  </g>
                ) : (
                  <motion.circle
                    cx={64}
                    cy={64}
                    r={58}
                    fill="none"
                    stroke="url(#mix-ring-gradient)"
                    strokeWidth={6}
                    strokeLinecap="round"
                    strokeDasharray={2 * Math.PI * 58}
                    initial={false}
                    animate={{
                      strokeDashoffset: 2 * Math.PI * 58 * (1 - progressPct / 100),
                    }}
                    transition={{ duration: 0.4, ease: "easeOut" }}
                  />
                )}
              </svg>
            </div>

            {/* % real: nunca 100 hasta la respuesta del backend. Mientras no
                hay número (0 %) se muestra un spinner: el anillo y la etapa
                del feed son la señal de avance. */}
            <span
              className="absolute flex items-center justify-center"
              aria-live="polite"
              role="progressbar"
              aria-label={t("mezcla.processingLabel")}
              aria-valuemin={0}
              aria-valuemax={100}
              {...(progressPct === 0
                ? { "aria-busy": true }
                : { "aria-valuenow": progressPct })}
            >
              {progressPct === 0 ? (
                <Loader2
                  className="h-6 w-6 animate-spin"
                  style={{ color: "var(--accent-primary)" }}
                  aria-hidden="true"
                />
              ) : (
                <span
                  className="font-mono text-lg font-bold"
                  style={{ color: "var(--text-primary)" }}
                >
                  {progressPct}%
                </span>
              )}
            </span>
          </div>

          {/* Feed de etapas DSP: la etapa activa es la que el engine reporta
              junto al %. Antes iba indeterminado porque el job async no
              exponía la etapa; eso ya no es cierto (``stage`` viaja en el
              job y el poll lo lee). */}
          <MixStatusStream
            stages={stages}
            activeIndex={activeStageIndex}
            percent={progressPct}
            doneLabel={t("mezcla.jobDone")}
          />
        </motion.div>
      )}

      {/* ── Error banner ── */}
      {error && (
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.2 }}
          className="px-4 pt-4"
        >
          <div
            className="rounded-xl p-3 text-xs font-medium"
            style={{
              background: "rgba(239, 68, 68, 0.06)",
              border: "1px solid rgba(239, 68, 68, 0.2)",
              color: "#dc2626",
            }}
          >
            {error}
          </div>
        </motion.div>
      )}

      {/* ── Cancelación informativa (NO es un fallo) ── */}
      {cancelled && (
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.2 }}
          className="px-4 pt-4"
        >
          <div
            className="flex items-center gap-2 rounded-xl p-3 text-xs font-medium"
            style={{
              background: "rgba(245, 158, 11, 0.08)",
              border: "1px solid rgba(245, 158, 11, 0.25)",
              color: "#b45309",
            }}
          >
            <Info size={14} />
            {t("mezcla.cancelled")}
          </div>
        </motion.div>
      )}

      {/* ── Vista A/B dual + análisis ──
          Solo con mix real (nunca mientras procesa) y cuando la pill
          "Mostrar / Ocultar Panel" lo tiene visible. La fila de acciones vive
          aparte, permanente bajo el módulo. */}
      {hasMixed && studio && audioSrc && !mixing && showResult && (
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.3 }}
          className="px-4 pt-4"
        >
          <MixWaveformAB
            originalUrl={studio.media("original")}
            mixedUrl={audioSrc}
            mixedDuration={analysis?.duration_seconds ?? null}
            /* La insignia "Audio mezclado" se muestra SOLO con una mezcla
               entregada por el backend (mix_status completed), no con un
               WAV local en vuelo o fallido. */
            hasMix={hasMix}
          />

          {analysis && <MixAnalysisGrid result={analysis} />}
        </motion.div>
      )}

      {/* ── Hint inicial ── */}
      {studio && !hasMixed && !mixing && !error && !cancelled && (
        <p
          className="px-4 pt-3 text-center text-xs"
          style={{ color: "var(--text-muted)" }}
        >
          {t("mezcla.initialHint")}
        </p>
      )}
      {!hasMixed && !mixing && !studio && (
        <p className="px-4 pt-3 text-sm" style={{ color: "var(--text-secondary)" }}>
          {t("mezcla.loadAudioPrompt")}
        </p>
      )}

      {/* ── Fila de acciones (permanente bajo el módulo) ──
          Masterizar: primaria verde, habilitada solo con mix terminado
          (onMasterize → vista de mastering). Cancelar mezcla: SIEMPRE
          presente; habilitado solo mientras corre el POST /mix (aborta
          el fetch vía AbortController). Descargar WAV: solo con resultado. */}
      <div
        className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t px-4 pt-3"
        style={{ borderColor: "var(--border-subtle)" }}
      >
        <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
          {t("mezcla.generatedHint")}
        </span>
        <div className="flex items-center gap-2">
          <button
            onClick={onMasterize}
            disabled={!hasMixed || mixing}
            title={
              hasMixed
                ? t("mezcla.masterizeReady")
                : t("mezcla.masterizeNeedsMix")
            }
            className="flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-bold uppercase tracking-wide text-white transition-all duration-200 hover:brightness-110 active:scale-95 disabled:cursor-not-allowed disabled:opacity-40"
            style={{
              background: "linear-gradient(135deg, #10b981, #00d4aa)",
              boxShadow: "0 4px 12px rgba(16, 185, 129, 0.3)",
            }}
          >
            <Sparkles size={13} />
            {t("mezcla.masterizeLabel")}
          </button>
          <button
            onClick={handleCancel}
            disabled={!mixing}
            title={
              mixing
                ? t("mezcla.cancelMixActive")
                : t("mezcla.cancelMixIdle")
            }
            className="flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-bold uppercase tracking-wide text-white transition-all duration-200 hover:brightness-110 active:scale-95 disabled:cursor-not-allowed disabled:opacity-40"
            style={{
              background: "#ef4444",
              boxShadow: "0 4px 12px rgba(239, 68, 68, 0.3)",
            }}
          >
            <X size={13} strokeWidth={2.5} />
            {t("mezcla.cancelMixLabel")}
          </button>
          {canDownload && hasMixed && mixDownloadHref && studioKey && (
            <a
              href={mixDownloadHref}
              download="mix.wav"
              onClick={(event) => {
                // A project's mix plays from a cross-origin signed URL, where
                // `download` is ignored: save it from an attachment URL.
                if (!audioSrc || typeof audioSrc === "string") return;
                event.preventDefault();
                saveMedia(audioSrc, mixDownloadHref, "mix.wav").catch((err: unknown) =>
                  console.error("Failed to download the mix:", err),
                );
              }}
              className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition-all hover:brightness-105"
              style={{
                background: "var(--surface-hover)",
                borderColor: "var(--border-subtle)",
                color: "var(--text-primary)",
                boxShadow: "0 1px 2px rgba(15,23,42,0.05)",
              }}
            >
              <Download size={13} />
              {t("mezcla.downloadWav")}
            </a>
          )}
        </div>
      </div>

      {/* Air inferior de la tarjeta */}
      <div className="h-4" />
    </div>
  );
}
