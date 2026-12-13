"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "@/i18n";
import { BRIK_GENRES } from "@/features/brik-ai/api";

interface GenreSelectProps {
  /** The genre in charge: the user's pick, or the detector's guess. */
  genre: string;
  /** Whether `genre` is the user's pick (otherwise "auto" is selected). */
  chosen: boolean;
  /** The detector's own guess, shown in the "auto" option. */
  autoGenre: string | null;
  /** Whether the detector's guess is trustworthy enough to name. */
  autoIdentified: boolean;
  /** Keep the pick: a genre id, or "auto" to follow the detector again. */
  onChange: (genre: string) => Promise<void>;
}

/**
 * The analysis' genre row as a picker: the detector can mislabel a track, so
 * the user corrects it here and the DSP follows the correction.
 */
export default function GenreSelect({
  genre,
  chosen,
  autoGenre,
  autoIdentified,
  onChange,
}: GenreSelectProps) {
  const { t } = useTranslation();
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const value = chosen ? genre : "auto";
  const autoLabel =
    autoIdentified && autoGenre
      ? t("brik.genreAuto", { genre: t(`brik.genres.${autoGenre}`) })
      : t("brik.genreUnsure");

  const pick = async (next: string) => {
    if (next === value) return;
    setSaving(true);
    setFailed(false);
    try {
      await onChange(next);
    } catch {
      setFailed(true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="py-1">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] text-[var(--text-muted)]">{t("analysis.genre")}</span>
        <span className="flex min-w-0 items-center gap-1.5">
          {saving && (
            <Loader2 size={11} className="animate-spin text-[var(--text-muted)]" aria-hidden="true" />
          )}
          <select
            aria-label={t("analysis.genreEdit")}
            value={value}
            disabled={saving}
            onChange={(e) => void pick(e.target.value)}
            className="min-w-0 max-w-[11rem] truncate rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-elevated)] px-2 py-0.5 text-xs text-[var(--accent-primary)] transition-colors hover:border-[var(--accent-primary)] focus:border-[var(--accent-primary)] focus:outline-none disabled:opacity-60"
          >
            <option value="auto">{autoLabel}</option>
            {BRIK_GENRES.map((g) => (
              <option key={g} value={g}>
                {t(`brik.genres.${g}`)}
              </option>
            ))}
          </select>
        </span>
      </div>
      {failed && (
        <p role="alert" className="mt-1 text-right text-[10px] text-red-300">
          {t("analysis.genreSaveError")}
        </p>
      )}
    </div>
  );
}
