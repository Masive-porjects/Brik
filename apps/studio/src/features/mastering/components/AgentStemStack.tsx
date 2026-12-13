"use client";

import { motion } from "framer-motion";
import { Download, Pause, Play } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";

import { useTranslation } from "@/i18n";
import { useMediaSrc, type MediaLocator } from "@/adapters/api/useMediaSrc";
import { downloadStem } from "@/lib/api";
import type { StudioBackend } from "@/features/mastering/studioBackend";
import { STEMS, type StemName } from "@/presentation/components/stemCatalog";
import { useAgentStudioStore } from "../store/agentStudioStore";
import { useAudioPlayerStore } from "@/features/audio/store/audioPlayerStore";
import { useShallow } from "zustand/react/shallow";
import { useHasFullAccess } from "@/features/auth/hooks/useHasFullAccess";
import { PremiumLock } from "@/presentation/components/ui/PremiumLock";
import { attachmentHref } from "@/adapters/api/mediaDownload";

/**
 * Las pistas separadas, pintadas con su forma de onda REAL.
 *
 * Comportamiento:
 * - Las ondas aparecen una por una (secuencia de carga), nunca las cuatro
 *   al mismo tiempo. Evita el pico de memoria en móviles.
 * - Ninguna onda reproduce automáticamente al cargarse. El usuario decide cuándo
 *   escuchar.
 * - Dos botones al final: "Reproducir mezcla" y "Reproducir máster". Estos usan
 *   los archivos de audio completos que ya trae el job (no necesita decodificar
 *   stems en el navegador).
 * - Cada stem tiene su botón de play/pause individual para aislar esa pista si
 *   el usuario quiere escuchar una sola cosa.
 *
 * Tres decisiones intencionales:
 *
 * **Carga secuencial, no paralela.** WaveSurfer calcula la forma de onda
 * decodificando el archivo. Cuatro stems de 4 min = cientos de MB de Float32 en
 * memoria si se hacen al mismo tiempo; en móvil mata la pestaña. Cargándolas en
 * secuencia, el pico de memoria es el de un solo stem y las ondas van apareciendo
 * en orden, lo que el productor lee como "el agente mostró su trabajo paso a paso".
 *
 * **Sin auto-play al cargar.** El usuario toca un botón si quiere oír. Si la
 * onda sonara sola, el sonido se mezclaría con lo que ya estaba sonando y el
 * usuario se perdería la pista. El gesto de Moises "toque para aislar" se
 * respeta dejándolo siempre en manos del usuario.
 *
 * **Botones de mezcla y máster al final.** No intenta mezclar en el navegador
 * (sería distinto en cada dispositivo y requeriría Web Audio API compleja). En
 * su lugar, usa los archivos de audio completos que ya trae el job (mix y
 * master) y los reproduce con el `<audio>` nativo del navegador. Eso suena
 * idéntico a la entrega final y no depende de la capacidad del navegador.
 *
 * **Alto fijo, chico.** `LANE_HEIGHT = 38`. El canvas no se hace gigante en
 * mobile: el ancho escala con el contenedor, pero el alto es uno solo y compacto.
 */

const LANE_HEIGHT = 38;

/** Keep the stack ordered by the canonical track layout, not event arrival. */
export function selectVisibleStems(stemNames?: readonly StemName[]) {
  return stemNames
    ? STEMS.filter((stem) => stemNames.includes(stem.name))
    : STEMS;
}

/** `m:ss`, el formato que usa cualquier reproductor. */
function formatDuration(seconds: number): string {
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

/**
 * Gestor de ondas de stems (WaveSurfer) a nivel de módulo.
 *
 * Las ondas de stems comparten un único "dueño" del audio: activar una onda
 * detiene y rebobina la que estuviera sonando. Mezcla y máster ahora usan el
 * reproductor global (Zustand + <audio> persistente en layout).
 */
let currentLaneStop: (() => void) | null = null;

function claimLane(stop: () => void): void {
  currentLaneStop?.();
  currentLaneStop = stop;
}

function releaseLane(stop: () => void): void {
  if (currentLaneStop === stop) currentLaneStop = null;
}

interface StemLaneProps {
  index: number;
  stem: (typeof STEMS)[number];
  url: MediaLocator;
  /** Carga este stem en el orden secuencial (0=first, 3=last). */
  shouldLoad: boolean;
  /** Está sonando/activo este stem en este momento. */
  isActive: boolean;
  onToggle: (name: StemName) => void;
  onLoaded: (index: number) => void;
  /** Descarga el stem individual. Sin él no hay botón. */
  onDownload?: (name: StemName) => void;
  /** Usuario sin acceso total: el botón se ve bloqueado y avisa que es premium. */
  downloadLocked: boolean;
  /** Está descargando este stem en este momento. */
  downloading: StemName | null;
}

/** Una pista individual con su forma de onda. */
function StemLane({
  index,
  stem,
  url,
  shouldLoad,
  isActive,
  onToggle,
  onLoaded,
  onDownload,
  downloadLocked,
  downloading,
}: StemLaneProps) {
  const { t } = useTranslation();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const waveRef = useRef<WaveSurfer | null>(null);
  const disposedRef = useRef(false);
  const [duration, setDuration] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  // WaveSurfer cannot send the bearer header: resolve the URL first.
  const media = useMediaSrc(shouldLoad ? url : null);
  const src = media.src;
  const onLoadError = media.onError;

  const label = t(`splitter.${stem.name}`, stem.label);

  useEffect(() => {
    // Never build a waveform while the source is still resolving.
    if (!shouldLoad || !src) return;

    const container = containerRef.current;
    if (!container) return;

    disposedRef.current = false;

    const wave = WaveSurfer.create({
      container,
      waveColor: `${stem.color}45`,
      progressColor: stem.color,
      cursorColor: stem.color,
      cursorWidth: 0,
      barWidth: 2,
      barGap: 2,
      barRadius: 2,
      height: LANE_HEIGHT,
      normalize: true,
      // Lectura sólo: el botón de play maneja la reproducción, arrastrar el
      // canvas no debería hacer nada audible.
      interact: false,
    });

    waveRef.current = wave;

    wave.on("ready", () => {
      if (disposedRef.current) return;
      setDuration(wave.getDuration());
      onLoaded(index);
    });

    // Un stem que ya no está en disco no rompe el panel: se marca y el resto
    // sigue cargando. Callarlo escondería un paso que la corrida sí dio.
    wave.on("error", () => {
      if (disposedRef.current) return;
      setFailed(true);
      onLoaded(index);
      // An expired signed URL (403) is signed again by its source.
      onLoadError();
    });

    const loading = wave.load(src);
    if (loading && typeof loading.catch === "function") loading.catch(() => {});

    return () => {
      disposedRef.current = true;
      try {
        wave.unAll();
        wave.pause();
        wave.destroy();
      } catch {
        // Un destroy sobre un canvas ya desmontado no es un error de negocio.
      }
      waveRef.current = null;
    };
  }, [shouldLoad, src, stem.color, index, onLoaded, onLoadError]);

  useEffect(() => {
    const wave = waveRef.current;
    if (!wave || duration === null) return;

    // Si el usuario tiene este stem "active", lo ponemos en play/pause.
    // Si no, lo dejamos quieto (no hay auto-play).
    if (isActive) {
      const stop = () => {
        try {
          wave.pause();
          wave.seekTo(0);
        } catch {
          // La onda pudo destruirse entre el clic y este callback.
        }
      };
      // Reclamar el audio detiene la mezcla/máster o el stem anterior.
      claimLane(stop);
      const playing = wave.play();
      if (playing && typeof playing.catch === "function") playing.catch(() => {});
      return () => releaseLane(stop);
    }

    wave.pause();
  }, [isActive, duration]);

  const handleClick = useCallback(() => {
    onToggle(stem.name);
  }, [onToggle, stem.name]);

  return (
    <motion.div
      animate={{
        backgroundColor: isActive ? `${stem.color}16` : "rgba(0, 0, 0, 0)",
      }}
      transition={{ duration: 0.2, ease: [0.25, 0.1, 0.25, 1] }}
      className="flex items-center gap-2 rounded-xl px-2 py-1.5 sm:gap-2.5 sm:px-2.5"
    >
      <motion.button
        type="button"
        onClick={handleClick}
        disabled={failed}
        whileTap={{ scale: 0.9 }}
        aria-pressed={isActive}
        aria-label={
          isActive
            ? t("productor.stemPause", { stem: label })
            : t("productor.stemPlay", { stem: label })
        }
        className="flex h-7 w-7 pointer-coarse:h-10 pointer-coarse:w-10 shrink-0 items-center justify-center rounded-full transition-opacity disabled:opacity-30"
        style={{ background: `${stem.color}1f`, color: stem.color }}
      >
        {isActive ? <Pause size={12} /> : <Play size={12} />}
      </motion.button>

      {onDownload && (
      <PremiumLock locked={downloadLocked}>
      <motion.button
        type="button"
        onClick={() => onDownload(stem.name)}
        disabled={downloading === stem.name}
        whileTap={{ scale: 0.9 }}
        aria-label={t("productor.downloadStem", { stem: label })}
        className="flex h-7 w-7 pointer-coarse:h-10 pointer-coarse:w-10 shrink-0 items-center justify-center rounded-full transition-opacity disabled:opacity-30"
        style={{ background: "rgba(0, 0, 0, 0.2)", color: "var(--text-primary)" }}
      >
        {downloading === stem.name ? (
          <svg className="animate-spin h-5 w-5" viewBox="0 0 24 24" fill="none">
            <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
            <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
          </svg>
        ) : (
          <Download size={12} />
        )}
      </motion.button>
      </PremiumLock>
      )}

      <span className="flex w-[68px] min-w-[44px] shrink items-center gap-1 sm:w-[86px] sm:shrink-0">
        <stem.icon size={12} />
        <span
          className="truncate text-[11px] font-medium"
          style={{ color: isActive ? stem.color : "var(--text-secondary)" }}
        >
          {label}
        </span>
      </span>

      <div className="relative min-w-[100px] w-full flex-1 min-h-[38px] sm:min-w-[140px]" style={{ height: LANE_HEIGHT }}>
        <div ref={containerRef} className="h-[38px] w-full" />

        {duration === null && !failed && (
          <div
            className="absolute inset-0 animate-pulse rounded-md"
            style={{ background: "var(--surface-hover)" }}
            aria-hidden
          />
        )}

        {failed && (
          <p
            className="absolute inset-0 flex items-center text-[10px]"
            style={{ color: "var(--text-muted)" }}
          >
            {t("productor.stemsUnavailable")}
          </p>
        )}
      </div>

      <span
        className="hidden w-8 shrink-0 text-right text-[10px] tabular-nums sm:block"
        style={{ color: "var(--text-muted)" }}
      >
        {duration === null ? "" : formatDuration(duration)}
      </span>
    </motion.div>
  );
}

/** Pila de cuatro stems con ondas reales + botones de mezcla/máster. */
export default function AgentStemStack({
  studio,
  stemNames,
  onSeparate,
}: {
  /** What is open: a guest's demo session or a signed-in user's project. */
  studio: StudioBackend;
  stemNames?: readonly StemName[];
  /**
   * Opens the stem splitter. When given, a track without stems shows the
   * "not separated yet" state with this action; otherwise nothing renders.
   */
  onSeparate?: () => void;
}) {
  const { t } = useTranslation();
  const [active, setActive] = useState<StemName | null>(null);
  const [loadingIndex, setLoadingIndex] = useState(0);
  const [available, setAvailable] = useState<string[] | null>(null);
  // True until the first manifest answer, so the "not separated" state never flashes.
  const [manifestLoading, setManifestLoading] = useState(true);
  const storeCompletedStems = useAgentStudioStore((state) => state.completedStems);
  const storeSessionId = useAgentStudioStore((state) => state.activeStemSessionId);
  const storeStemPresence = useAgentStudioStore((state) => state.stemPresence);

  // Consulta el manifiesto de stems para saber cuáles existen realmente,
  // evitando peticiones ciegas que causan errores 404 en red.
  const studioKey = studio.storeKey;
  const stemNamesKey = (stemNames ?? []).join(",");
  useEffect(() => {
    let cancelled = false;
    async function loadManifest() {
      setManifestLoading(true);
      try {
        // A project plays stems from storage: an agent run leaves them on
        // disk, so they are published first (no Demucs run, upload only).
        if (stemNamesKey) await studio.publishStems();
        const names = await studio.stems();
        if (!cancelled) setAvailable(names);
      } catch {
        // Si falla el manifiesto, dejamos que el store decida qué mostrar.
        if (!cancelled) setAvailable(null);
      } finally {
        if (!cancelled) setManifestLoading(false);
      }
    }
    void loadManifest();
    return () => {
      cancelled = true;
    };
    // `studio` is rebuilt per render; its key names what is open.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [studioKey, stemNamesKey]);

  const stemExists = (name: StemName): boolean => available?.includes(name) ?? false;

  const effectiveStemNames =
    stemNames && stemNames.length > 0
      ? stemNames.filter((name) => stemExists(name as StemName))
      : storeSessionId === studio.storeKey && storeCompletedStems.length > 0
        ? // Fallback desde el store: respeta la presencia medida por el backend.
          storeCompletedStems.filter(
            (name) => storeStemPresence[name] !== false && stemExists(name),
          )
        : undefined;
  // Only stems the manifest confirms exist get a lane: a lane asks for its
  // media, and a stem that was never separated answers 409.
  const visibleStems = selectVisibleStems(
    effectiveStemNames ?? ((available ?? []) as StemName[]),
  );

  const handleToggle = useCallback((name: StemName) => {
    // Activar un stem detiene la mezcla/máster que estuviera sonando (lo hace
    // el manager al reclamar el audio desde el efecto de la pista).
    setActive((current) => (current === name ? null : name));
  }, []);

  const handleLoaded = useCallback((index: number) => {
    setLoadingIndex((current) => Math.max(current, index + 1));
  }, []);

  const {
    load: loadGlobalAudio,
    togglePlay: toggleGlobalPlay,
    playing: isGlobalPlaying,
    src: globalSrc,
  } = useAudioPlayerStore(
    // useShallow: zustand 5 compares snapshots by reference, so a selector
    // that builds a new object every call loops forever (React #185).
    useShallow((state) => ({
      load: state.load,
      togglePlay: state.togglePlay,
      playing: state.playing,
      src: state.src,
    })),
  );

  /**
   * Reproduce un archivo completo (mezcla o máster del job) usando el
   * reproductor global (Zustand + <audio> persistente en layout). Sobrevive
   * a cambios de ruta y no se corta al navegar entre módulos.
   */
  const playGlobalAudio = useCallback(
    (url: string, kind: "master" | "stem", title: string) => {
      setActive(null);
      loadGlobalAudio(url, kind, title);
    },
    [loadGlobalAudio],
  );

  /** Reproduce el archivo de mezcla completo (viene del job). */
  const playMix = useCallback(() => {
    void studio
      .playableUrl(studio.media("mix"))
      .then((url) => playGlobalAudio(url, "master", "Mezcla"))
      .catch((err) => console.error("Failed to play the mix:", err));
  }, [playGlobalAudio, studio]);

  /** Reproduce el archivo master completo (viene del job). */
  const playMaster = useCallback(() => {
    void studio
      .playableUrl(studio.media("mastered"))
      .then((url) => playGlobalAudio(url, "master", "Máster"))
      .catch((err) => console.error("Failed to play the master:", err));
  }, [playGlobalAudio, studio]);

  const [downloading, setDownloading] = useState<StemName | null>(null);
  // Downloads are for admins only (role gating S3): a common user sees them
  // locked, with a "premium users only" note. Playback stays for everyone.
  const canDownload = useHasFullAccess();

  const handleDownload = useCallback(
    async (name: StemName) => {
      setDownloading(name);
      try {
        // A download only saves the file: it never loads the stem into the
        // global player, which would open its bar as if playback started.
        const a = document.createElement("a");
        a.download = `${name}.wav`;
        let blobUrl: string | null = null;
        if (studio.target.mode === "demo") {
          // A demo stem needs the bearer: download it as a blob. This blob
          // URL belongs to the download alone and is released after the click.
          blobUrl = URL.createObjectURL(await downloadStem(studio.target.sessionId, name));
          a.href = blobUrl;
        } else {
          // A project stem plays from a cross-origin signed URL, where the
          // browser ignores `download`: save it from an attachment URL.
          a.href =
            (await attachmentHref(studio.stemMedia(name))) ??
            (await studio.playableUrl(studio.stemMedia(name)));
        }
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        if (blobUrl) URL.revokeObjectURL(blobUrl);
      } catch (err) {
        console.error(`Failed to download stem ${name}:`, err);
      } finally {
        setDownloading(null);
      }
    },
    [studio],
  );

  if (visibleStems.length === 0) {
    // Not separated yet: mount no player. While the manifest loads, the same
    // card is laid out invisibly so its answer does not move the centred
    // Player (Bloque 4B U3, CLS).
    if (!onSeparate) return null;
    const placeholder = manifestLoading;
    return (
      <div
        data-testid={placeholder ? "stem-stack-placeholder" : undefined}
        aria-hidden={placeholder ? "true" : undefined}
        className={`w-full flex flex-col items-center gap-2 rounded-2xl p-3 text-center backdrop-blur-2xl ${
          placeholder ? "invisible" : ""
        }`}
        style={{
          background: "var(--bg-glass-elevated)",
          border: "1px solid var(--border-subtle)",
        }}
      >
        <p className="text-[11px]" style={{ color: "var(--text-secondary)" }}>
          {t("productor.stemsNotSeparated")}
        </p>
        <button
          type="button"
          onClick={onSeparate}
          className="rounded-md px-3 py-1.5 text-[10px] font-semibold transition-colors hover:bg-[var(--accent-primary)] hover:text-[var(--bg-base)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
          style={{
            background: "var(--surface-elevated)",
            border: "1px solid var(--accent-primary)",
            color: "var(--accent-primary)",
          }}
        >
          {t("productor.separateStems")}
        </button>
      </div>
    );
  }

  return (
    <div className="w-full">
      <div
        className="w-full space-y-0.5 rounded-2xl p-1.5 backdrop-blur-2xl"
        style={{
          background: "var(--bg-glass-elevated)",
          border: "1px solid var(--border-subtle)",
        }}
      >
        {visibleStems.map((stem, index) => (
          <StemLane
            key={stem.name}
            index={index}
            stem={stem}
            url={studio.stemMedia(stem.name)}
            shouldLoad={index <= loadingIndex}
            isActive={active === stem.name}
            onToggle={handleToggle}
            onLoaded={handleLoaded}
            onDownload={handleDownload}
            downloadLocked={!canDownload}
            downloading={downloading === stem.name ? stem.name : null}
          />
        ))}
      </div>

      <div className="space-y-1.5">
        <button
          onClick={playMix}
          className="w-full flex items-center justify-center rounded-md px-3 py-2 text-[10px] font-semibold transition-colors hover:bg-[var(--accent-primary)] hover:text-[var(--bg-base)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
          style={{
            background: "var(--surface-elevated)",
            border: "1px solid var(--accent-primary)",
            color: "var(--accent-primary)",
          }}
          aria-label={t("productor.playMix")}
        >
          <Play size={14} className="mr-2" />
          {t("productor.playMix")}
        </button>

        <button
          onClick={playMaster}
          className="w-full flex items-center justify-center rounded-md px-3 py-2 text-[10px] font-semibold transition-colors hover:bg-[var(--accent-warning)] hover:text-[var(--bg-base)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-warning)]"
          style={{
            background: "var(--surface-elevated)",
            border: "1px solid var(--accent-warning)",
            color: "var(--accent-warning)",
          }}
          aria-label={t("productor.playMaster")}
        >
          <Play size={14} className="mr-2" />
          {t("productor.playMaster")}
        </button>
      </div>

      <p className="mt-1.5 px-1 text-[10px]" style={{ color: "var(--text-muted)" }}>
        {t("productor.stemsHint")}
      </p>
    </div>
  );
}
