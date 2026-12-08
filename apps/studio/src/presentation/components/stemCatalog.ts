/**
 * The four stems, without the splitter's player code (wavesurfer.js), so a
 * component that only needs their names, labels or icons does not pull the
 * whole StemSplitter into its bundle (Bloque 5C F).
 *
 * Bloque 6 Q1: a six-stem separation (flag DEMUCS_6S) adds guitar, piano and
 * the rest of "other" (synths, keys, effects). They are PART of "other", so
 * the panel shows them INSTEAD of it, never next to it.
 */
import type { ComponentType } from "react";
import { Drum, Guitar, Mic2, Music, Piano, Waves } from "lucide-react";

export type StemName = "vocals" | "drums" | "bass" | "other";
/** Six-stem instruments as the stems API names them. */
export type InstrumentStemName = "guitar" | "piano" | "rest";
export type PanelStemName = StemName | InstrumentStemName;

export interface StemInfo {
  name: StemName;
  label: string;
  icon: ComponentType<{ size?: number }>;
  color: string;
}

export interface PanelStemInfo extends Omit<StemInfo, "name"> {
  name: PanelStemName;
}

export const STEMS: StemInfo[] = [
  { name: "vocals", label: "Voz", icon: Mic2, color: "#ff3b30" },
  { name: "drums", label: "Batería", icon: Drum, color: "#ff9f0a" },
  { name: "bass", label: "Bajo", icon: Music, color: "#30d158" },
  { name: "other", label: "Otros", icon: Waves, color: "#5e5ce6" },
];

export const INSTRUMENT_STEMS: PanelStemInfo[] = [
  { name: "guitar", label: "Guitarra", icon: Guitar, color: "#64d2ff" },
  { name: "piano", label: "Piano", icon: Piano, color: "#bf5af2" },
  { name: "rest", label: "Otros (sintes, teclados, efectos)", icon: Waves, color: "#5e5ce6" },
];

/** The panel's rows: the four stems, or the six when all instruments exist. */
export function panelStems(instruments: readonly string[] | undefined): PanelStemInfo[] {
  const six = INSTRUMENT_STEMS.every((s) => instruments?.includes(s.name));
  if (!six) return STEMS;
  return [...STEMS.filter((s) => s.name !== "other"), ...INSTRUMENT_STEMS];
}
