"use client";

import { motion } from "framer-motion";

import type { AlbumTrackAnalysis } from "@/adapters/api/projects";
import { useTranslation } from "@/i18n/useTranslation";

import GenreSelect from "../GenreSelect";

/**
 * The album's one genre (S1): the user's pick when any track carries it,
 * otherwise "auto" with the detector's guess of the first measured track.
 */
export function albumGenreOf(analyses: AlbumTrackAnalysis[]) {
  const picked = analyses.find((a) => a.genre_source === "user" && a.genre);
  const first = analyses.find((a) => a.auto_genre || a.genre) ?? null;
  const autoGenre = first ? (first.auto_genre ?? (first.genre_source === "detected" ? first.genre : null)) : null;
  return {
    genre: picked?.genre ?? first?.genre ?? "auto",
    chosen: Boolean(picked),
    autoGenre,
  };
}

interface AlbumGenreCardProps {
  analyses: AlbumTrackAnalysis[];
  onChange: (genre: string) => Promise<void>;
}

export default function AlbumGenreCard({ analyses, onChange }: AlbumGenreCardProps) {
  const { t } = useTranslation();
  const { genre, chosen, autoGenre } = albumGenreOf(analyses);

  return (
    <motion.section
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      className="flex flex-col gap-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] px-3 py-2 backdrop-blur-2xl sm:flex-row sm:items-center sm:justify-between sm:gap-4"
    >
      <div className="min-w-0">
        <h3 className="text-sm font-semibold text-[var(--text-primary)]">{t("album.genreTitle")}</h3>
        <p className="text-[11px] text-[var(--text-muted)]">{t("album.genreHint")}</p>
      </div>
      <div className="sm:w-72">
        <GenreSelect
          genre={genre}
          chosen={chosen}
          autoGenre={autoGenre}
          autoIdentified={autoGenre !== null}
          onChange={onChange}
        />
      </div>
    </motion.section>
  );
}
