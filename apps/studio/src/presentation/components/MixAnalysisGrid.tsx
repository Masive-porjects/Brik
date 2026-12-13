"use client";

import { ShieldCheck } from "lucide-react";

import { useTranslation } from "@/i18n";
import { type MixResult } from "@/lib/api";
import { genreDisplayLabel } from "@/lib/audioUtils";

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
export default function MixAnalysisGrid({ result }: { result: MixResult }) {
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
