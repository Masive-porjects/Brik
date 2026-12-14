"use client";

import { useState, useCallback, useEffect, useRef, useMemo } from "react";
import {
  Music2, Play, Pause, Loader2, CheckCircle2,
  Trash2, Download, Volume2, VolumeX,
} from "lucide-react";
import {
  ApiError,
  createSession,
  deleteBeat,
  fetchBeatAudioBlob,
  getSavedBeatAudioUrl,
  generateBeat,
  listBeats,
  saveBeat,
  type BeatParams,
  type BeatResponse,
  type SavedBeat,
} from "@/lib/api";
import { createBlobUrlCache } from "@/adapters/api/blobCache";
import GrooveSequencer from "@/components/audio/GrooveSequencer";
import { useTranslation } from "@/i18n";
import Link from "next/link";
import AttachBeatToProject from "@/features/projects/components/AttachBeatToProject";

/* ── Constants ─────────────────────────────────────── */

/* `key` names the i18n label (songstarter.scales.*); several labels share a
   backend `value` (Eólico/Menor Natural, Locrio/Disminuido), so the label
   key cannot be derived from the value. */
const SCALES: { key: string; label: string; value: string }[] = [
  { key: "major", label: "Mayor", value: "major" },
  { key: "naturalMinor", label: "Menor Natural", value: "natural_minor" },
  { key: "dorian", label: "Dórico", value: "dorian" },
  { key: "phrygian", label: "Frigio", value: "phrygian" },
  { key: "lydian", label: "Lidio", value: "lydian" },
  { key: "mixolydian", label: "Mixolidio", value: "mixolydian" },
  { key: "aeolian", label: "Eólico", value: "natural_minor" },
  { key: "locrian", label: "Locrio", value: "locrian" },
  { key: "pentatonicMajor", label: "Pentatónica Mayor", value: "pentatonic_major" },
  { key: "pentatonicMinor", label: "Pentatónica Menor", value: "pentatonic_minor" },
  { key: "harmonicMinor", label: "Armónica Menor", value: "harmonic_minor" },
  { key: "diminished", label: "Disminuido", value: "locrian" },
];

const ROOT_NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];

const STEM_LABELS: Record<string, string> = {
  mix: "Mezcla",
  kick: "Kick",
  snare: "Snare",
  hihat_closed: "Hi-Hat Closed",
  hihat_open: "Hi-Hat Open",
  clap: "Clap",
  bass: "Bajo",
  chords: "Acordes",
};

const STEM_COLORS: Record<string, string> = {
  mix: "#f59e0b",
  kick: "#ff3b30",
  snare: "#ff9f0a",
  hihat_closed: "#30d158",
  hihat_open: "#34c759",
  clap: "#5e5ce6",
  bass: "#007aff",
  chords: "#ff6488",
};

const DEFAULT_BEAT_PARAMS: BeatParams = {
  bpm: 120,
  scale: "major",
  root_note: "C",
  swing_amount: 0.3,
};

/* ── Stem row ──────────────────────────────────────── */

function StemRow({
  name,
  label,
  color,
  url,
  disabled,
  playing,
  onToggle,
  onVolumeChange,
}: {
  name: string;
  label: string;
  color: string;
  url?: string;
  disabled?: boolean;
  playing: boolean;
  onToggle: () => void;
  onVolumeChange: (name: string, vol: number) => void;
}) {
  const { t } = useTranslation();
  const [gain, setGain] = useState(0);
  const [muted, setMuted] = useState(false);
  const pct = ((gain + 60) / 66) * 100;

  // Sync volume when gain or mute changes
  useEffect(() => {
    const vol = muted ? 0 : Math.min(1, Math.pow(10, Math.max(-60, gain) / 20));
    onVolumeChange(name, vol);
  }, [gain, muted, name, onVolumeChange]);

  return (
    <div
      className="flex items-center gap-3 rounded-xl px-3 py-2 transition-all"
      style={{
        background: muted ? "rgba(60,60,60,0.08)" : "var(--surface-hover)",
        border: `1px solid ${muted ? "var(--border-subtle)" : `${color}18`}`,
        opacity: muted ? 0.5 : 1,
      }}
    >
      {/* Play button */}
      {url && (
        <button
          onClick={onToggle}
          disabled={disabled || muted}
          className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0 transition-all hover:brightness-110"
          style={{ background: `${color}18`, color }}
          title={playing ? t("player.pause") : t("player.play")}
        >
          {playing ? <Pause size={14} /> : <Play size={14} />}
        </button>
      )}

      {/* Stem name */}
      <div className="w-28 shrink-0">
        <p className="text-sm font-medium text-[var(--text-primary)] truncate">{label}</p>
        <p className="text-[10px] text-[var(--text-muted)] font-mono">
          {gain <= -60 ? "-∞" : `${gain > 0 ? "+" : ""}${gain.toFixed(1)} dB`}
        </p>
      </div>

      {/* Fader */}
      <div className="flex-1 relative h-1.5 rounded-full min-w-[60px]" style={{ background: "var(--border-subtle)" }}>
        <div
          className="h-full rounded-full transition-all duration-100"
          style={{
            width: `${pct}%`,
            background: `linear-gradient(90deg, ${color}60, ${color})`,
          }}
        />
        <input
          type="range"
          min={-60}
          max={6}
          step={0.5}
          value={gain}
          onChange={(e) => setGain(parseFloat(e.target.value))}
          disabled={disabled || muted}
          className="absolute inset-0 w-full h-full opacity-0 cursor-pointer"
        />
      </div>

      {/* Mute */}
      <button
        onClick={() => setMuted(!muted)}
        disabled={disabled}
        className={`w-7 h-7 rounded-lg flex items-center justify-center transition-all shrink-0 ${
          muted
            ? "bg-[color-mix(in_srgb,var(--text-danger)_20%,transparent)] text-[var(--text-danger)]"
            : "bg-[var(--surface-hover)] text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-active)]"
        }`}
        title="Mute"
      >
        {muted ? <VolumeX size={12} /> : <Volume2 size={12} />}
      </button>
    </div>
  );
}

/* ── Main Component ────────────────────────────────── */

interface SongStarterProps {
  sessionId: string | null;
  disabled?: boolean;
  /** Signed-in only ("Mis beats", Bloque 3B S6): open the project a saved
   *  beat was attached to. A guest has no project and no "Mis beats". */
  onOpenProject?: (projectId: string, assetId?: string) => void;
}

export default function SongStarter({
  sessionId: sessionIdProp,
  disabled,
  onOpenProject,
}: SongStarterProps) {
  const signedIn = Boolean(onOpenProject);
  const { t } = useTranslation();
  const [params, setParams] = useState<BeatParams>(DEFAULT_BEAT_PARAMS);
  const [generating, setGenerating] = useState(false);
  const [generateError, setGenerateError] = useState(false);
  const [beat, setBeat] = useState<BeatResponse | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [savedBeats, setSavedBeats] = useState<SavedBeat[]>([]);
  const [loadingBeats, setLoadingBeats] = useState(false);

  // Sesión real registrada en el backend. Cuando el padre no provee una
  // (sesión nula), SongStarter la crea vía /api/session/new en lugar de
  // inventar un id local que el backend nunca vio.
  const [sessionId, setSessionId] = useState<string | null>(sessionIdProp ?? null);
  const [identityError, setIdentityError] = useState(false);

  // Origen del audio del beat actual: "outputs" para beats recién generados,
  // "projects" para beats cargados de la librería guardada. Cada origen usa un
  // endpoint distinto, y ambos exigen autenticación (no se puede poner
  // Authorization en <audio src>, de ahí el fetch + blob URL).
  const [audioMode, setAudioMode] = useState<"outputs" | "projects">("outputs");

  // Caché de URLs de objeto (blob:...) para el audio. Cada entrada es un blob
  // obtenido con fetch autenticado; al cambiar de beat se invalida todo para
  // que ningún <audio> siga referenciando un blob ajeno o del beat previo.
  const cacheRef = useRef(createBlobUrlCache());
  const [blobUrls, setBlobUrls] = useState<Record<string, string>>({});

  useEffect(() => {
    if (sessionId) return;
    (async () => {
      try {
        const { session_id } = await createSession();
        setSessionId(session_id);
      } catch (err) {
        // A signed-in user whose session could not be read is told so,
        // instead of silently working in an anonymous session.
        if (err instanceof ApiError && err.status === 401) setIdentityError(true);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* ── Shared audio transport ─────────────────────────
     One Audio element per stem (plus one for the mix),
     created lazily and keyed by stem name. All stems
     start from beat 0 so they stay in sync. */
  const audioEls = useRef<Record<string, HTMLAudioElement>>({});
  const volumesRef = useRef<Record<string, number>>({});
  const [activeStems, setActiveStems] = useState<Set<string>>(new Set());
  const [mixPlaying, setMixPlaying] = useState(false);

  // URL de objeto (blob:...) por stem/mix del beat actual.
  const beatUrls = blobUrls;

  // Cuando aparece un beat nuevo: se limpian los src de los <audio>, se
  // revocan las URLs de objeto del beat anterior (bump de generación) y se
  // obtienen nuevas URLs autenticadas para el mix y cada stem.
  useEffect(() => {
    if (!sessionId || !beat) {
      if (!beat) {
        cacheRef.current.revokeAll();
      }
      return;
    }

    // 1. Revocar todas las URLs de objeto del beat anterior. Los <audio> ya
    //    tendrán su src sobrescrito por ensureAudio cuando se reanude la
    //    reproducción; revocar antes es seguro porque el blob ya se cargó.
    cacheRef.current.bumpGeneration();

    // 2. Obtener (fetch autenticado + blob URL) para mix y cada stem.

    // 3. Obtener (fetch autenticado + blob URL) para mix y cada stem.
    const fetchOne = async (key: string) => {
      // A saved beat ("Mis beats") plays from its signed R2 URL directly; it
      // keeps only the mix, so a saved beat has no stems to fetch.
      if (audioMode === "projects") {
        const { url } = await getSavedBeatAudioUrl(beat.beat_id);
        return { key, url };
      }
      const blob =
        key === "mix"
          ? await fetchBeatAudioBlob(sessionId, beat.beat_id)
          : await fetchBeatAudioBlob(sessionId, beat.beat_id, key);
      const url = await cacheRef.current.get(key, () => Promise.resolve(blob));
      return { key, url };
    };
    Promise.all(
      ["mix", ...Object.keys(beat.stems)].map(fetchOne),
    ).then((results) => {
      const next: Record<string, string> = {};
      results.forEach(({ key, url }) => {
        next[key] = url;
      });
      setBlobUrls(next);
    });

    return () => {
      // Cleanup si el componente se desmonta antes de terminar: revocar todo.
      cacheRef.current.revokeAll();
    };
  }, [sessionId, beat, audioMode]);

  const handleAudioEnded = useCallback((key: string) => {
    if (key === "mix") {
      setMixPlaying(false);
      return;
    }
    setActiveStems((prev) => {
      const next = new Set(prev);
      next.delete(key);
      return next;
    });
  }, []);

  const ensureAudio = useCallback(
    (key: string, url: string): HTMLAudioElement => {
      let el = audioEls.current[key];
      if (!el) {
        el = new Audio();
        el.preload = "none";
        el.addEventListener("ended", () => handleAudioEnded(key));
        el.volume = volumesRef.current[key] ?? 1;
        audioEls.current[key] = el;
      }
      if (el.getAttribute("data-src") !== url) {
        el.pause();
        el.src = url;
        el.load();
        el.setAttribute("data-src", url);
      }
      return el;
    },
    [handleAudioEnded],
  );

  const stopMix = useCallback(() => {
    const mix = audioEls.current["mix"];
    if (mix) {
      mix.pause();
      mix.currentTime = 0;
    }
    setMixPlaying(false);
  }, []);

  const stopAllStems = useCallback(() => {
    Object.entries(audioEls.current).forEach(([key, el]) => {
      if (key === "mix") return;
      el.pause();
      el.currentTime = 0;
    });
    setActiveStems(new Set());
  }, []);

  const playStems = useCallback(
    (targetKey: string) => {
      if (!beat) return;
      stopMix();
      // Pause every stem and rewind to beat 0 so the pressed
      // stem joins the already-active ones on the same downbeat.
      const toPlay = new Set(activeStems);
      toPlay.add(targetKey);
      Object.entries(audioEls.current).forEach(([key, el]) => {
        if (key === "mix") return;
        el.pause();
        el.currentTime = 0;
      });
      toPlay.forEach((key) => {
        const url = beatUrls[key];
        if (!url) return;
        const el = ensureAudio(key, url);
        el.currentTime = 0;
        el.play().catch(() => {});
      });
      setActiveStems(toPlay);
    },
    [beat, activeStems, beatUrls, ensureAudio, stopMix],
  );

  const pauseStem = useCallback((key: string) => {
    audioEls.current[key]?.pause();
    setActiveStems((prev) => {
      const next = new Set(prev);
      next.delete(key);
      return next;
    });
  }, []);

  const handleStemToggle = useCallback(
    (key: string) => {
      if (!beat) return;
      if (activeStems.has(key)) pauseStem(key);
      else playStems(key);
    },
    [beat, activeStems, pauseStem, playStems],
  );

  const handleStemVolume = useCallback((key: string, vol: number) => {
    volumesRef.current[key] = vol;
    const el = audioEls.current[key];
    if (el) el.volume = vol;
  }, []);

  const handleMixToggle = useCallback(() => {
    if (!beat) return;
    if (mixPlaying) {
      stopMix();
      return;
    }
    stopAllStems();
    const url = beatUrls["mix"];
    if (!url) return;
    const mix = ensureAudio("mix", url);
    mix.currentTime = 0;
    mix
      .play()
      .then(() => setMixPlaying(true))
      .catch(() => {});
  }, [beat, mixPlaying, beatUrls, ensureAudio, stopMix, stopAllStems]);

  // Stop + reset the transport whenever the beat changes
  useEffect(() => {
    Object.values(audioEls.current).forEach((el) => {
      el.pause();
      el.currentTime = 0;
    });
    audioEls.current = {};
    const resetTimer = setTimeout(() => {
      setActiveStems(new Set());
      setMixPlaying(false);
    }, 0);
    return () => clearTimeout(resetTimer);
  }, [beat?.beat_id]);

  // When no stems remain active, rewind them to beat 0
  useEffect(() => {
    if (activeStems.size === 0) {
      Object.entries(audioEls.current).forEach(([key, el]) => {
        if (key !== "mix") el.currentTime = 0;
      });
    }
  }, [activeStems]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      Object.values(audioEls.current).forEach((el) => {
        el.pause();
        el.src = "";
      });
      audioEls.current = {};
    };
  }, []);

  // Load saved beats on mount
  const refreshBeats = useCallback(async () => {
    setLoadingBeats(true);
    try {
      const beats = await listBeats();
      setSavedBeats(beats);
    } catch {
      // Best-effort library, but never keep a list we could not confirm
      // belongs to the current user (beats are a per-user collection).
      setSavedBeats([]);
    } finally {
      setLoadingBeats(false);
    }
  }, []);

  useEffect(() => {
    // "Mis beats" belongs to an account: a guest has none to read, and a
    // signed-out screen keeps nothing of the previous user's list.
    const t = setTimeout(() => (signedIn ? refreshBeats() : setSavedBeats([])), 0);
    return () => clearTimeout(t);
  }, [refreshBeats, signedIn]);

  // Generate a beat
  const handleGenerate = useCallback(async () => {
    if (disabled || !sessionId) return;
    setGenerating(true);
    setSaved(false);
    setGenerateError(false);
    try {
      const result = await generateBeat(sessionId, params);
      setAudioMode("outputs");
      setBeat(result);
    } catch {
      setBeat(null);
      // QA-06: say it failed instead of silently going back to the start.
      setGenerateError(true);
    } finally {
      setGenerating(false);
    }
  }, [sessionId, params, disabled]);

  // Save the current beat
  const handleSave = useCallback(async () => {
    if (!beat || saving) return;
    setSaving(true);
    try {
      await saveBeat(sessionId!, beat.beat_id, undefined, {
        bpm: beat.bpm,
        scale: beat.scale,
        root_note: beat.root_note,
        swing_amount: beat.swing_amount,
      });
      setSaved(true);
      await refreshBeats();
    } catch {
      // Error handled silently
    } finally {
      setSaving(false);
    }
  }, [beat, saving, sessionId, refreshBeats]);

  // Load a saved beat
  const handleLoadBeat = useCallback((saved: SavedBeat) => {
    setParams({
      bpm: saved.bpm,
      scale: saved.scale,
      root_note: saved.root_note,
      swing_amount: saved.swing_amount,
    });
    setAudioMode("projects");
    // Construct a beat from the saved data for playback
    setBeat({
      beat_id: saved.id,
      bpm: saved.bpm,
      scale: saved.scale,
      root_note: saved.root_note,
      swing_amount: saved.swing_amount,
      duration: saved.duration,
      output_path: "",
      stems: {},
    });
    setSaved(false);
  }, []);

  // Delete a saved beat
  const handleDeleteBeat = useCallback(async (beatId: string) => {
    try {
      await deleteBeat(beatId);
      await refreshBeats();
    } catch {
      // Error handled silently
    }
  }, [refreshBeats]);

  // Derive stem list from the beat's stems
  const stemEntries = beat
    ? [
        { name: "mix", label: t("songstarter.tracks.mix", STEM_LABELS.mix), color: STEM_COLORS.mix },
        ...Object.keys(beat.stems).map((name) => ({
          name,
          label: t(`songstarter.tracks.${name}`, STEM_LABELS[name] ?? name),
          color: STEM_COLORS[name] ?? "#888",
        })),
      ]
    : [];

  return (
    <div className="space-y-5">
      {/* ═══════════════════════════════════════════════
           Header
           ═══════════════════════════════════════════════ */}
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-[var(--text-primary)]" style={{ letterSpacing: "-0.02em" }}>
            SongStarter
          </h2>
          <p className="text-xs text-[var(--text-muted)] mt-0.5">
            {t("songstarter.subtitle", "Genera bases rítmicas y armónicas al instante")}
          </p>
        </div>
      </div>

      {generateError && (
        <div
          role="alert"
          className="rounded-xl px-4 py-3 text-sm text-[var(--text-primary)] backdrop-blur-2xl"
          style={{
            background: "var(--bg-glass-elevated)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          {t("songstarter.generateError")}
        </div>
      )}

      {identityError && (
        <div
          role="alert"
          className="rounded-xl px-4 py-3 text-sm text-[var(--text-primary)] backdrop-blur-2xl"
          style={{
            background: "var(--bg-glass-elevated)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          {t("songstarter.identityError")}
        </div>
      )}

      {/* ═══════════════════════════════════════════════
           Controls Rack
           ═══════════════════════════════════════════════ */}
      <div
        className="rounded-2xl p-5 md:p-6"
        style={{
          background: "linear-gradient(180deg, var(--bg-tertiary), var(--bg-secondary))",
          border: "1px solid var(--border-subtle)",
          boxShadow: "inset 0 1px 0 var(--border-subtle), var(--shadow-card)",
        }}
      >
        {/* Rack ears */}
        <div className="flex items-center justify-center mb-5">
          <div className="flex items-center gap-3">
            <Music2 size={16} className="text-[var(--accent-amber)]" />
            <span className="text-[10px] font-semibold text-[var(--text-muted)] tracking-[0.2em] uppercase">
              SongStarter — WaveEngine
            </span>
            <Music2 size={16} className="text-[var(--accent-amber)]" />
          </div>
        </div>

        {/* Controls grid */}
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
          {/* BPM */}
          <div className="flex flex-col gap-2">
            <label className="text-xs text-[var(--text-secondary)] font-medium tracking-wide">
              {t("songstarter.bpm", "BPM")} <span className="text-[var(--accent-amber)] font-bold">{params.bpm}</span>
            </label>
            <input
              type="range"
              min={60}
              max={180}
              step={1}
              value={params.bpm}
              onChange={(e) => setParams({ ...params, bpm: parseInt(e.target.value) })}
              disabled={disabled}
              className="w-full accent-[var(--accent-amber)]"
              style={{ height: 6, borderRadius: 3, background: "var(--border-subtle)" }}
            />
            <div className="flex justify-between text-[9px] text-[var(--text-muted)]">
              <span>60</span>
              <span>120</span>
              <span>180</span>
            </div>
          </div>

          {/* Scale */}
          <div className="flex flex-col gap-2">
            <label className="text-xs text-[var(--text-secondary)] font-medium tracking-wide">
              {t("songstarter.scale", "Modo")}
            </label>
            <select
              value={params.scale}
              onChange={(e) => setParams({ ...params, scale: e.target.value })}
              disabled={disabled}
              className="w-full rounded-lg px-3 py-2 text-sm text-[var(--text-primary)] bg-[var(--surface-hover)] border border-[var(--border-subtle)] focus:border-[var(--accent-amber)] outline-none transition-all"
              style={{ appearance: "auto" }}
            >
              {SCALES.map((s) => (
                <option key={`${s.value}-${s.label}`} value={s.value} className="bg-[var(--bg-secondary)] text-[var(--text-primary)]">
                  {t(`songstarter.scales.${s.key}`, s.label)}
                </option>
              ))}
            </select>
          </div>

          {/* Root note */}
          <div className="flex flex-col gap-2">
            <label className="text-xs text-[var(--text-secondary)] font-medium tracking-wide">
              {t("songstarter.rootNote", "Tónica")}
            </label>
            <div className="flex flex-wrap gap-1">
              {ROOT_NOTES.map((note) => (
                <button
                  key={note}
                  onClick={() => setParams({ ...params, root_note: note })}
                  disabled={disabled}
                  className={`w-8 h-8 rounded-lg text-xs font-bold transition-all ${
                    params.root_note === note
                      ? "bg-[var(--accent-amber)] text-[var(--text-on-amber)] shadow-lg shadow-[color-mix(in_srgb,var(--accent-amber)_30%,transparent)]"
                      : "bg-[var(--surface-hover)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-active)]"
                  }`}
                >
                  {note}
                </button>
              ))}
            </div>
          </div>

          {/* Swing */}
          <div className="flex flex-col gap-2">
            <label className="text-xs text-[var(--text-secondary)] font-medium tracking-wide">
              {t("songstarter.swing", "Swing")} <span className="text-[var(--accent-amber)] font-bold">{Math.round((params.swing_amount ?? 0) * 100)}%</span>
            </label>
            <input
              type="range"
              min={0}
              max={0.8}
              step={0.05}
              value={params.swing_amount ?? 0.3}
              onChange={(e) => setParams({ ...params, swing_amount: parseFloat(e.target.value) })}
              disabled={disabled}
              className="w-full accent-[var(--accent-amber)]"
              style={{ height: 6, borderRadius: 3, background: "var(--border-subtle)" }}
            />
            <div className="flex justify-between text-[9px] text-[var(--text-muted)]">
              <span>0%</span>
              <span>40%</span>
              <span>80%</span>
            </div>
          </div>
        </div>

        {/* Generate button */}
        <div className="flex justify-center mt-5">
          <button
            onClick={handleGenerate}
            disabled={disabled || generating}
            className="flex items-center gap-2 px-6 py-2.5 rounded-xl text-sm font-semibold transition-all duration-300 disabled:opacity-40 disabled:cursor-not-allowed hover:brightness-110"
            style={{
              background: beat
                ? "color-mix(in srgb, var(--accent-amber) 12%, transparent)"
                : "linear-gradient(135deg, color-mix(in srgb, var(--accent-amber) 15%, transparent), color-mix(in srgb, var(--accent-amber) 6%, transparent))",
              border: `1px solid ${
                beat ? "color-mix(in srgb, var(--accent-amber) 20%, transparent)" : "color-mix(in srgb, var(--accent-amber) 15%, transparent)"
              }`,
              color: "var(--accent-amber)",
            }}
          >
            {generating ? (
              <><Loader2 size={16} className="animate-spin" /> {t("songstarter.generating", "Generando...")}</>
            ) : beat ? (
              <><Music2 size={16} /> {t("songstarter.regenerate", "Regenerar Beat")}</>
            ) : (
              <><Music2 size={16} /> {t("songstarter.generateBeat", "Generar Beat")}</>
            )}
          </button>
        </div>
      </div>

      {/* ═══════════════════════════════════════════════
           Prueba el groove — secuenciador interactivo
           ═══════════════════════════════════════════════ */}
      <GrooveSequencer />

      {/* ═══════════════════════════════════════════════
           Player Section
           ═══════════════════════════════════════════════ */}
      {beat && (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-[var(--text-primary)]">
              {t("songstarter.stemsTitle", "Stems")}
            </h3>
            <div className="flex items-center gap-2">
              <span className="text-[10px] text-[var(--text-muted)]">
                {beat.bpm} BPM · {beat.scale} · {beat.root_note} · {beat.duration.toFixed(1)}s
              </span>
              {/* Save button: saving goes to "Mis beats", an account's collection. */}
              {signedIn && (
              <button
                onClick={handleSave}
                disabled={disabled || saving || saved}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-all disabled:opacity-40 disabled:cursor-not-allowed hover:brightness-110"
                style={{
                  background: saved
                    ? "color-mix(in srgb, var(--accent-success) 12%, transparent)"
                    : "var(--surface-hover)",
                  border: `1px solid ${
                    saved ? "color-mix(in srgb, var(--accent-success) 20%, transparent)" : "var(--border-subtle)"
                  }`,
                  color: saved ? "var(--accent-success)" : "var(--accent-amber)",
                }}
              >
                {saving ? (
                  <Loader2 size={12} className="animate-spin" />
                ) : saved ? (
                  <CheckCircle2 size={12} />
                ) : (
                  <Download size={12} />
                )}
                {saving
                  ? t("common.saving", "Guardando...")
                  : saved
                    ? t("songstarter.saved", "Guardado")
                    : t("songstarter.saveBeat", "Guardar")}
              </button>
              )}
            </div>
          </div>

          {/* Escuchar todo — main transport for the full mix */}
          <button
            onClick={handleMixToggle}
            disabled={disabled}
            className="flex items-center justify-center gap-2 w-full px-4 py-2.5 rounded-xl text-sm font-semibold transition-all duration-300 hover:brightness-110 disabled:opacity-40 disabled:cursor-not-allowed"
            style={{
              background: mixPlaying
                ? "color-mix(in srgb, var(--accent-amber) 15%, transparent)"
                : "linear-gradient(135deg, color-mix(in srgb, var(--accent-amber) 15%, transparent), color-mix(in srgb, var(--accent-amber) 6%, transparent))",
              border: "1px solid color-mix(in srgb, var(--accent-amber) 20%, transparent)",
              color: "var(--accent-amber)",
              boxShadow: mixPlaying
                ? "0 0 24px color-mix(in srgb, var(--accent-amber) 12%, transparent)"
                : "none",
            }}
          >
            {mixPlaying ? <Pause size={16} /> : <Play size={16} />}
            {mixPlaying ? t("player.pause", "Pausar") : t("songstarter.listenAll", "Escuchar todo")}
          </button>

          <div className="space-y-1.5">
            {stemEntries.map((stem) => (
              <StemRow
                key={stem.name}
                name={stem.name}
                label={stem.label}
                color={stem.color}
                url={beatUrls[stem.name]}
                disabled={disabled}
                playing={
                  stem.name === "mix" ? mixPlaying : activeStems.has(stem.name)
                }
                onToggle={
                  stem.name === "mix"
                    ? handleMixToggle
                    : () => handleStemToggle(stem.name)
                }
                onVolumeChange={handleStemVolume}
              />
            ))}
          </div>
        </div>
      )}

      {/* ═══════════════════════════════════════════════
           Library Panel
           ═══════════════════════════════════════════════ */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-[var(--text-primary)]">
            {t("songstarter.myBeats", "Mis beats")}
          </h3>
          {signedIn && (
          <button
            onClick={refreshBeats}
            disabled={loadingBeats}
            className="text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors"
          >
            {loadingBeats ? t("common.loading", "Cargando...") : t("common.refresh", "Actualizar")}
          </button>
          )}
        </div>

        {!signedIn && (
          <div
            className="rounded-xl p-4 text-center"
            style={{ background: "var(--surface-hover)", border: "1px solid var(--border-subtle)" }}
          >
            <p className="text-xs text-[var(--text-muted)]">
              {t(
                "songstarter.myBeatsSignIn",
                "Crea una cuenta para guardar tus beats en Mis beats y usarlos en tus proyectos.",
              )}
            </p>
            <Link
              href="/register"
              className="mt-2 inline-block text-xs font-semibold text-[var(--accent-primary)] hover:underline"
            >
              {t("songstarter.myBeatsSignInCta", "Crear cuenta")}
            </Link>
          </div>
        )}

        {signedIn && savedBeats.length === 0 && !loadingBeats && (
          <div
            className="rounded-xl p-4 text-center"
            style={{ background: "var(--surface-hover)", border: "1px solid var(--border-subtle)" }}
          >
            <p className="text-xs text-[var(--text-muted)]">
              {t("songstarter.noSavedBeats", "No hay beats guardados todavía. Genera uno y presiona Guardar.")}
            </p>
          </div>
        )}

        {loadingBeats && (
          <div className="flex items-center justify-center py-4">
            <Loader2 size={16} className="animate-spin text-[var(--accent-amber)]" />
          </div>
        )}

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {signedIn && savedBeats.map((saved) => (
            <div
              key={saved.id}
              className="rounded-xl p-4 transition-all hover:brightness-110"
              style={{
                background: "var(--surface-hover)",
                border: "1px solid var(--border-subtle)",
              }}
            >
              <div className="flex items-start justify-between mb-2">
                <div>
                  <p className="text-sm font-medium text-[var(--text-primary)] truncate max-w-[120px]">
                    {saved.name ?? `Beat ${saved.id.slice(0, 8)}`}
                  </p>
                  <p className="text-[10px] text-[var(--text-muted)] mt-0.5">
                    {new Date(saved.created_at).toLocaleDateString(undefined, {
                      day: "numeric",
                      month: "short",
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </p>
                </div>
                <Music2 size={14} className="text-[var(--accent-amber)] shrink-0" />
              </div>

              <div className="flex gap-2 text-[10px] text-[var(--text-secondary)] mb-3">
                <span className="bg-[color-mix(in_srgb,var(--accent-amber)_10%,transparent)] text-[var(--accent-amber)] px-2 py-0.5 rounded-md font-medium">
                  {saved.bpm} BPM
                </span>
                <span className="bg-[var(--surface-hover)] px-2 py-0.5 rounded-md">
                  {saved.scale}
                </span>
                <span className="bg-[var(--surface-hover)] px-2 py-0.5 rounded-md">
                  {saved.root_note}
                </span>
              </div>

              <div className="flex items-center gap-2">
                <button
                  onClick={() => handleLoadBeat(saved)}
                  className="flex-1 py-1.5 rounded-lg text-xs font-medium transition-all bg-[color-mix(in_srgb,var(--accent-amber)_10%,transparent)] text-[var(--accent-amber)] hover:brightness-110"
                >
                  {t("songstarter.load", "Cargar")}
                </button>
                <button
                  onClick={() => handleDeleteBeat(saved.id)}
                  className="p-1.5 rounded-lg text-[var(--text-muted)] hover:text-[var(--text-danger)] hover:bg-[color-mix(in_srgb,var(--text-danger)_10%,transparent)] transition-all"
                  title={t("common.delete", "Eliminar")}
                >
                  <Trash2 size={14} />
                </button>
              </div>
              <div className="mt-2">
                <AttachBeatToProject
                  beat={{ id: saved.id, name: saved.name }}
                  onAttached={(projectId, assetId) => onOpenProject?.(projectId, assetId)}
                />
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* ═══════════════════════════════════════════════
           Status messages
           ═══════════════════════════════════════════════ */}
      {!beat && !generating && (
        <p className="text-xs text-[var(--text-muted)] text-center">
          {t("songstarter.startPrompt", "Ajusta los parámetros y presiona \"Generar Beat\" para empezar.")}
        </p>
      )}
      {generating && (
        <div className="flex items-center justify-center gap-2">
          <Loader2 size={14} className="animate-spin text-[var(--accent-amber)]" />
          <span className="text-xs text-[var(--text-secondary)]">
            {t("songstarter.generatingBeat", "Generando beat...")}
          </span>
        </div>
      )}
    </div>
  );
}
