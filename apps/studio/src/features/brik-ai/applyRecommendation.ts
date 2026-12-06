/**
 * Turn a Brik IA proposal into the studio's own inputs, without running
 * anything: the mastering parameters (the preset plus the proposed deltas)
 * and the mix job options (auto balance plus stem trims).
 *
 * Pure: the studio calls these when the user approves (runs them) or adjusts
 * (loads them into the controls).
 */

import type { MasteringParameters, MixJobOptions } from "@/adapters/api/client";
import { PRESETS } from "@/presentation/components/ModulePanel";
import type {
  BrikAdjustableParam,
  BrikRecommendation,
} from "./api";

/** The knob ranges of `MasteringParameters` (backend `models/audio.py`). */
export const BRIK_PARAM_RANGE: Record<BrikAdjustableParam, [number, number]> = {
  clarity_brightness_db: [-6, 6],
  compression_ratio: [1, 10],
  transient_boost_db: [0, 6],
};

const clamp = (value: number, [min, max]: [number, number]): number =>
  Math.min(max, Math.max(min, value));

const round1 = (value: number): number => Math.round(value * 10) / 10;

/** The preset's parameters with every proposed delta applied and clamped. */
export function brikMasterParams(rec: BrikRecommendation): MasteringParameters {
  const preset = PRESETS.find((p) => p.id === rec.master.preset_id);
  if (!preset) {
    throw new Error(`Unknown preset ${rec.master.preset_id}`);
  }
  const params: MasteringParameters = {
    ...preset.params,
    target_lufs_db: rec.master.target_lufs_db,
  };
  for (const adjustment of rec.master.adjustments) {
    const base = Number(params[adjustment.param] ?? 0);
    params[adjustment.param] = round1(
      clamp(base + adjustment.delta, BRIK_PARAM_RANGE[adjustment.param]),
    );
  }
  return params;
}

/** The mix job options of the proposal, or null when it does not mix first. */
export function brikMixOptions(rec: BrikRecommendation): MixJobOptions | null {
  if (rec.route !== "mix_then_master" || !rec.mix) return null;
  const stemTrims: Record<string, number> = {};
  for (const trim of rec.mix.stem_trims) {
    // Same keys as the mix faders (`drums_db`, …), sent as `stem_trims`.
    if (trim.db !== 0) stemTrims[trim.stem] = trim.db;
  }
  return {
    dimensionEnabled: false,
    autoBalance: rec.mix.auto_balance,
    stemTrims,
  };
}
