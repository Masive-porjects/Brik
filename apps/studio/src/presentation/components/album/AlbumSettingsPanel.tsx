"use client";

import { Settings2 } from "lucide-react";

import { useTranslation } from "@/i18n/useTranslation";

import type { GuestAlbumSettings } from "./types";

interface AlbumSettingsPanelProps {
  /** The album's target; `null` follows the median of the tracks. */
  targetLufs: number | null;
  onTargetLufsChange: (value: number | null) => void;
  /** Guests only: the project route ignores these, so signed-in users don't see them. */
  guest: { value: GuestAlbumSettings; onChange: (change: Partial<GuestAlbumSettings>) => void } | null;
  disabled: boolean;
}

const PLATFORMS: GuestAlbumSettings["platformTarget"][] = ["spotify", "apple_music", "youtube", "tidal", "custom"];
const MODES: GuestAlbumSettings["processingMode"][] = ["master", "transparent"];
const SAMPLE_RATES: GuestAlbumSettings["outputSr"][] = ["same_as_input", "44100", "48000", "96000"];
const BIT_DEPTHS: GuestAlbumSettings["outputBitDepth"][] = [16, 24, 32];

const label = "mb-1 block text-[10px] font-medium uppercase tracking-wide text-[var(--text-muted)]";
const field =
  "w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-elevated)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none disabled:opacity-60";

export default function AlbumSettingsPanel({
  targetLufs,
  onTargetLufsChange,
  guest,
  disabled,
}: AlbumSettingsPanelProps) {
  const { t } = useTranslation();

  return (
    <section className="space-y-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-3 backdrop-blur-2xl">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
        <Settings2 size={16} className="text-[var(--accent-primary)]" aria-hidden="true" />
        {t("album.settingsTitle")}
      </h3>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <label htmlFor="album-target-lufs" className={label}>
            {t("album.targetLufs")}
          </label>
          <input
            id="album-target-lufs"
            type="number"
            step="0.5"
            min="-24"
            max="-6"
            value={targetLufs ?? ""}
            disabled={disabled}
            onChange={(e) => onTargetLufsChange(e.target.value ? parseFloat(e.target.value) : null)}
            placeholder={t("album.targetAuto")}
            className={field}
          />
        </div>

        {guest && (
          <>
            <div>
              <label htmlFor="album-platform" className={label}>
                {t("album.platform")}
              </label>
              <select
                id="album-platform"
                value={guest.value.platformTarget}
                disabled={disabled}
                onChange={(e) =>
                  guest.onChange({ platformTarget: e.target.value as GuestAlbumSettings["platformTarget"] })
                }
                className={field}
              >
                {PLATFORMS.map((p) => (
                  <option key={p} value={p}>
                    {t(`album.platforms.${p}`)}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="album-max-gain" className={label}>
                {t("album.maxGain")}
              </label>
              <input
                id="album-max-gain"
                type="number"
                step="0.5"
                min="0"
                max="6"
                value={guest.value.maxGainAdjustment}
                disabled={disabled}
                onChange={(e) => guest.onChange({ maxGainAdjustment: parseFloat(e.target.value) || 0 })}
                className={field}
              />
            </div>

            <div>
              <label htmlFor="album-mode" className={label}>
                {t("album.processingMode")}
              </label>
              <select
                id="album-mode"
                value={guest.value.processingMode}
                disabled={disabled}
                onChange={(e) =>
                  guest.onChange({ processingMode: e.target.value as GuestAlbumSettings["processingMode"] })
                }
                className={field}
              >
                {MODES.map((m) => (
                  <option key={m} value={m}>
                    {t(`album.modes.${m}`)}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="album-sample-rate" className={label}>
                {t("album.sampleRate")}
              </label>
              <select
                id="album-sample-rate"
                value={guest.value.outputSr}
                disabled={disabled}
                onChange={(e) => guest.onChange({ outputSr: e.target.value as GuestAlbumSettings["outputSr"] })}
                className={field}
              >
                {SAMPLE_RATES.map((sr) => (
                  <option key={sr} value={sr}>
                    {t(`album.sampleRates.${sr}`)}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="album-bit-depth" className={label}>
                {t("album.bitDepth")}
              </label>
              <select
                id="album-bit-depth"
                value={guest.value.outputBitDepth}
                disabled={disabled}
                onChange={(e) =>
                  guest.onChange({ outputBitDepth: parseInt(e.target.value, 10) as GuestAlbumSettings["outputBitDepth"] })
                }
                className={field}
              >
                {BIT_DEPTHS.map((b) => (
                  <option key={b} value={b}>
                    {t(`album.bitDepths.b${b}`)}
                  </option>
                ))}
              </select>
            </div>

            <label className="flex items-center gap-2 text-xs text-[var(--text-primary)] sm:col-span-2 lg:col-span-1">
              <input
                type="checkbox"
                checked={guest.value.preserveDynamics}
                disabled={disabled}
                onChange={(e) => guest.onChange({ preserveDynamics: e.target.checked })}
                className="size-4 accent-[var(--accent-primary)]"
              />
              {t("album.preserveDynamics")}
            </label>

            <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] sm:col-span-2">
              <input
                type="checkbox"
                checked={guest.value.strictMode}
                disabled={disabled}
                onChange={(e) => guest.onChange({ strictMode: e.target.checked })}
                className="size-4 accent-[var(--accent-primary)]"
              />
              {t("album.strictMode")}
            </label>
          </>
        )}
      </div>
    </section>
  );
}
