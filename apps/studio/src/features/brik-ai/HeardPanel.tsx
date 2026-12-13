"use client";

import { useState } from "react";
import { Check, Ear, Pencil } from "lucide-react";
import { useTranslation } from "@/i18n/useTranslation";
import {
  BRIK_GENRES,
  BRIK_MIX_STATES,
  type BrikCreateBody,
  type BrikGenreChoice,
  type BrikMixState,
  type BrikRecommendationInput,
} from "./api";

export interface HeardPanelProps {
  input: BrikRecommendationInput;
  /** The user already confirmed or corrected it. */
  confirmed: boolean;
  /** False while a plan runs or once the proposal was decided. */
  editable: boolean;
  onConfirm: () => void;
  onCorrect: (body: BrikCreateBody) => void;
}

/**
 * "Lo que escuché" (Bloque 5C, C1): what Brik measured, shown BEFORE the
 * proposal, so the user confirms it or corrects it and the proposal is
 * computed from what the user confirmed.
 */
export default function HeardPanel({ input, confirmed, editable, onConfirm, onCorrect }: HeardPanelProps) {
  const { t, locale } = useTranslation();
  const [fixing, setFixing] = useState(false);
  const [genre, setGenre] = useState<BrikGenreChoice>(
    input.genre_source === "user" ? (input.genre as BrikGenreChoice) : "auto",
  );
  const [mixState, setMixState] = useState<BrikMixState | "auto">(
    input.mix_state_source === "user" && input.mix_state ? input.mix_state : "auto",
  );
  const pct = (v: number) => `${Math.round(v * 100)} %`;
  const bpm = Number.isFinite(input.tempo_bpm)
    ? Math.round(input.tempo_bpm).toLocaleString(locale === "en" ? "en-US" : "es-419")
    : "—";
  const state = input.mix_state ?? (input.already_mastered ? "mastered" : "mixed");

  const genreText =
    input.genre_source === "user"
      ? t("brik.heard.genreChosen", { genre: t(`brik.genres.${input.genre}`) })
      : t("brik.heard.genreDetected", {
          genre: t(`brik.genres.${input.genre}`),
          confidence: pct(input.genre_confidence),
        });

  const rows: Array<[string, string]> = [
    [t("brik.heard.genre"), genreText],
    [t("brik.heard.bpm"), bpm],
    [
      t("brik.heard.key"),
      input.key_tonic && input.key_mode
        ? t("brik.heard.keyValue", {
            key: t(`brik.keys.${input.key_tonic}`),
            mode: t(`brik.keyMode.${input.key_mode}`),
          })
        : t("brik.heard.keyUnknown"),
    ],
    [
      t("brik.heard.instruments"),
      input.instruments && input.instruments.length > 0
        ? input.instruments.map((i) => t(`brik.instruments.${i}`)).join(", ")
        : t("brik.heard.instrumentsAfterSplit"),
    ],
    [
      t("brik.heard.quality"),
      input.recording_quality === "limited"
        ? `${t("brik.heard.qualityLimited")}: ${(input.recording_issues ?? []).join("; ")}`
        : t("brik.heard.qualityGood"),
    ],
    [
      t("brik.heard.state"),
      input.mix_state_source === "user"
        ? t("brik.heard.stateChosen", { state: t(`brik.mixState.${state}`) })
        : t(`brik.mixState.${state}`),
    ],
  ];

  return (
    <section
      aria-labelledby="brik-heard-title"
      className="space-y-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] px-3 py-2.5"
    >
      <h3 id="brik-heard-title" className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--text-primary)]">
        <Ear size={14} className="shrink-0 text-[var(--accent-primary)]" />
        {t("brik.heard.title")}
        {confirmed && (
          <span className="ml-auto inline-flex items-center gap-1 text-[10px] font-medium text-[var(--accent-success)]">
            <Check size={11} aria-hidden />
            {t("brik.heard.confirmed")}
          </span>
        )}
      </h3>

      <dl data-testid="brik-heard" className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-[var(--text-muted)]">{label}</dt>
            <dd className="text-[var(--text-primary)]">{value}</dd>
          </div>
        ))}
      </dl>

      {editable && fixing && (
        <form
          className="space-y-2 border-t border-[var(--border-subtle)] pt-2"
          onSubmit={(e) => {
            e.preventDefault();
            setFixing(false);
            onCorrect({ genre, mix_state: mixState, confirmed: true });
          }}
        >
          <label className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-secondary)]">
            <span>{t("brik.genreLabel")}</span>
            <select
              aria-label={t("brik.genreLabel")}
              value={genre}
              onChange={(e) => setGenre(e.target.value as BrikGenreChoice)}
              className="min-w-0 flex-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-elevated)] px-2 py-1 text-[11px] text-[var(--text-primary)]"
            >
              <option value="auto">
                {t("brik.genreAuto", { genre: t(`brik.genres.${input.detected_genre ?? input.genre}`) })}
              </option>
              {BRIK_GENRES.map((g) => (
                <option key={g} value={g}>
                  {t(`brik.genres.${g}`)}
                </option>
              ))}
            </select>
          </label>
          <fieldset className="space-y-1">
            <legend className="text-[11px] text-[var(--text-secondary)]">{t("brik.heard.state")}</legend>
            {(["auto", ...BRIK_MIX_STATES] as const).map((value) => (
              <label key={value} className="flex items-center gap-2 text-[11px] text-[var(--text-primary)]">
                <input
                  type="radio"
                  name="brik-mix-state"
                  value={value}
                  checked={mixState === value}
                  onChange={() => setMixState(value)}
                  aria-label={
                    value === "auto"
                      ? t("brik.heard.stateAuto", {
                          state: t(`brik.mixState.${input.detected_mix_state ?? state}`),
                        })
                      : t(`brik.mixState.${value}`)
                  }
                />
                <span>
                  {value === "auto"
                    ? t("brik.heard.stateAuto", {
                        state: t(`brik.mixState.${input.detected_mix_state ?? state}`),
                      })
                    : t(`brik.mixState.${value}`)}
                </span>
              </label>
            ))}
          </fieldset>
          <button
            type="submit"
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-3 py-1.5 text-xs font-bold text-[var(--text-on-accent)] transition-colors hover:bg-[var(--accent-hover)]"
          >
            {t("brik.heard.recalculate")}
          </button>
        </form>
      )}

      {editable && !fixing && (
        <div className="flex flex-wrap gap-2">
          {!confirmed && (
            <button
              type="button"
              onClick={onConfirm}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-3 py-1.5 text-xs font-bold text-[var(--text-on-accent)] transition-colors hover:bg-[var(--accent-hover)]"
            >
              <Check size={13} aria-hidden />
              {t("brik.heard.correct")}
            </button>
          )}
          <button
            type="button"
            onClick={() => setFixing(true)}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-[var(--border-strong)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] transition-colors hover:bg-[var(--surface-hover)]"
          >
            <Pencil size={13} aria-hidden />
            {t("brik.heard.fix")}
          </button>
        </div>
      )}
    </section>
  );
}
