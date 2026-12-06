"use client";

import { motion } from "framer-motion";
import type { MasteringReport } from "@/adapters/api/client";
import { useTranslation } from "@/i18n/useTranslation";

/**
 * Bloque 5B (IA5): when a master lands clearly under its loudness target, say
 * why next to the player instead of leaving a bare "−16.6 LUFS".
 */
export function LoudnessShortfallNote({ report }: { report: MasteringReport | null }) {
  const { t, locale } = useTranslation();
  const shortfall = report?.loudness_shortfall;
  if (!shortfall) return null;
  const fmt = (value: number) =>
    value.toLocaleString(locale === "en" ? "en-US" : "es-419", {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    });
  const key = shortfall.reason === "gain_capped" ? "mastering.shortfallCapped" : "mastering.shortfallLimiter";
  return (
    <motion.p
      role="note"
      data-testid="loudness-shortfall"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      className="mx-auto max-w-xl text-center text-[11px] leading-snug text-[var(--text-secondary)]"
    >
      {t(key, { reached: fmt(shortfall.reached_lufs), target: fmt(shortfall.target_lufs) })}
    </motion.p>
  );
}
