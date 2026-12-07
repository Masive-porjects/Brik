/**
 * The four stems, without the splitter's player code (wavesurfer.js), so a
 * component that only needs their names, labels or icons does not pull the
 * whole StemSplitter into its bundle (Bloque 5C F).
 */
import type { ComponentType } from "react";
import { Drum, Mic2, Music, Waves } from "lucide-react";

export type StemName = "vocals" | "drums" | "bass" | "other";

export interface StemInfo {
  name: StemName;
  label: string;
  icon: ComponentType<{ size?: number }>;
  color: string;
}

export const STEMS: StemInfo[] = [
  { name: "vocals", label: "Voz", icon: Mic2, color: "#ff3b30" },
  { name: "drums", label: "Batería", icon: Drum, color: "#ff9f0a" },
  { name: "bass", label: "Bajo", icon: Music, color: "#30d158" },
  { name: "other", label: "Melodías", icon: Waves, color: "#5e5ce6" },
];
