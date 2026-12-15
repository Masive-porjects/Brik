import { PLATFORM_DEFAULTS } from "@/components/DeliveryPanel";
import type { MasteringParameters } from "@/lib/api";

/**
 * The parameters a preset is mastered with: the preset's sound, plus the
 * delivery settings the user chose (mode, sample rate, strict mode, platform
 * loudness and ceiling, reference match).
 *
 * `/process` and the 30 s preview warm-up both send this, so a previewed
 * preset is rendered with exactly the parameters its download gets
 * (preview-30s S4).
 */
export function mergePresetParams(
  presetParams: MasteringParameters,
  current: MasteringParameters,
  referenceMatchActive: boolean,
): MasteringParameters {
  const platform = current.platform_target;
  const platformDelivery =
    platform && platform !== "custom" ? PLATFORM_DEFAULTS[platform] : undefined;

  return {
    ...presetParams,
    processing_mode: current.processing_mode,
    output_sr: current.output_sr,
    strict_mode: current.strict_mode,
    ...(platform !== undefined ? { platform_target: platform } : {}),
    ...(platformDelivery
      ? {
          target_lufs_db: platformDelivery.lufs,
          limiter_ceiling_db: platformDelivery.ceiling,
        }
      : {}),
    ...(referenceMatchActive ? { reference_match_enabled: true } : {}),
  };
}
