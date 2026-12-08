/**
 * The concrete changes an approved plan made (Bloque 5C, C3): per track (the
 * mix's level and EQ moves, from the mix report) and on the master (loudness,
 * brightness, compression, transients, ceiling, from the values that ran).
 * Pure: the card renders the items with i18n, in neutral Spanish. With the
 * engineer mix on (Bloque 6 Q2), each decision of the mix arrives with its own
 * Spanish reason and is listed with it.
 */
import type { BrikRecommendation, BrikRecommendationResult } from "./api";
import { brikMasterParams } from "./applyRecommendation";

export type ChangeStem = "vocals" | "drums" | "bass" | "other";
const STEMS: readonly ChangeStem[] = ["vocals", "drums", "bass", "other"];
/** Who an engineer decision touched: a stem or the whole mix bus. */
export type EngineerStem = ChangeStem | "mix";
const ENGINEER_STEMS: readonly string[] = [...STEMS, "mix"];

/** The master's clarity shelf sits at 8 kHz (``processing/engine.py``). */
export const CLARITY_SHELF_HZ = 8000;
/** Smaller moves are not worth listing. */
const MIN_DB = 0.1;

export type ChangeItem =
  | { scope: "track"; stem: ChangeStem; key: "level"; params: { db: number } }
  | { scope: "track"; stem: ChangeStem; key: "eq"; params: { db: number; hz: number } }
  | { scope: "track"; stem: EngineerStem; key: "engineer"; params: { action: string; db: number | null; reason: string } }
  | { scope: "master"; key: "loudness"; params: { target: number; reached: number | null; peak: number | null } }
  | { scope: "master"; key: "brightness" | "transients" | "ceiling"; params: { db: number; hz?: number } }
  | { scope: "master"; key: "compression"; params: { ratio: number } };

const round1 = (v: number) => Math.round(v * 10) / 10;

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

function gains(report: unknown): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [key, value] of Object.entries(record(record(report).gains))) {
    if (typeof value === "number" && Number.isFinite(value)) out[key] = value;
  }
  return out;
}

function trackItems(mix: unknown): ChangeItem[] {
  const m = record(mix);
  const balance = gains(m.balance_report);
  const trim = gains(m.trim_report);
  const eq = record(m.eq_profiles_applied);
  const items: ChangeItem[] = [];
  for (const stem of STEMS) {
    const level = round1((balance[`${stem}_db`] ?? 0) + (trim[`${stem}_db`] ?? 0));
    if (Math.abs(level) >= MIN_DB) {
      items.push({ scope: "track", stem, key: "level", params: { db: level } });
    }
    const bands = Array.isArray(eq[stem]) ? (eq[stem] as unknown[]) : [];
    for (const band of bands) {
      const b = record(band);
      const db = Number(b.gain_db);
      const hz = Number(b.freq_hz);
      if (Number.isFinite(db) && Number.isFinite(hz) && Math.abs(db) >= MIN_DB) {
        items.push({ scope: "track", stem, key: "eq", params: { db: round1(db), hz: Math.round(hz) } });
      }
    }
  }
  return items;
}

/** The engineer mix's decisions (`engineer_decisions`), each with its reason. */
function engineerItems(mix: unknown): ChangeItem[] {
  const decisions = record(mix).engineer_decisions;
  if (!Array.isArray(decisions)) return [];
  const items: ChangeItem[] = [];
  for (const raw of decisions) {
    const d = record(raw);
    const { stem, action, reason } = d;
    if (typeof stem !== "string" || !ENGINEER_STEMS.includes(stem)) continue;
    if (typeof action !== "string" || typeof reason !== "string" || !reason) continue;
    const db = typeof d.amount_db === "number" && Number.isFinite(d.amount_db) ? round1(d.amount_db) : null;
    items.push({ scope: "track", stem: stem as EngineerStem, key: "engineer", params: { action, db, reason } });
  }
  return items;
}

function masterItems(rec: BrikRecommendation, result: BrikRecommendationResult): ChangeItem[] {
  const params = brikMasterParams(rec);
  const items: ChangeItem[] = [
    {
      scope: "master",
      key: "loudness",
      params: { target: rec.master.target_lufs_db, reached: result.integrated_lufs ?? null, peak: result.true_peak_db ?? null },
    },
  ];
  const brightness = Number(params.clarity_brightness_db ?? 0);
  if (Math.abs(brightness) >= MIN_DB) {
    items.push({ scope: "master", key: "brightness", params: { db: round1(brightness), hz: CLARITY_SHELF_HZ } });
  }
  const ratio = Number(params.compression_ratio ?? 0);
  if (ratio > 1) items.push({ scope: "master", key: "compression", params: { ratio: round1(ratio) } });
  const transients = Number(params.transient_boost_db ?? 0);
  if (Math.abs(transients) >= MIN_DB) {
    items.push({ scope: "master", key: "transients", params: { db: round1(transients) } });
  }
  // The ceiling that ran: the codec-safe rule can lower the proposed one.
  const ceiling = result.limiter_ceiling_db ?? rec.master.limiter_ceiling_db;
  items.push({ scope: "master", key: "ceiling", params: { db: ceiling } });
  return items;
}

export function buildChangeList(
  rec: BrikRecommendation,
  result: BrikRecommendationResult,
  mixAnalysis: unknown,
): ChangeItem[] {
  const tracks = result.source === "mix" ? [...trackItems(mixAnalysis), ...engineerItems(mixAnalysis)] : [];
  return [...tracks, ...masterItems(rec, result)];
}
