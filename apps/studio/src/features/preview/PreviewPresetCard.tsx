"use client";

import { motion } from "framer-motion";
import { AlertCircle, Check, Circle, Clock, Loader2, RotateCcw, Star } from "lucide-react";

import { PRESET_COLORS } from "@/core/presets";
import { useTranslation } from "@/i18n";
import type { PreviewStatus } from "./presetPreview";

export interface PreviewPresetCardProps {
  presetId: string;
  status: PreviewStatus;
  /** Render progress, 0..1 (only shown while processing). */
  progress: number;
  active: boolean;
  favorite: boolean;
  onSelect: () => void;
  onToggleFavorite: () => void;
  /** Renders this preset again after a failed render (S8). */
  onRetry?: () => void;
}

const STATUS_ICON = {
  idle: Circle,
  queued: Clock,
  processing: Loader2,
  ready: Check,
  error: AlertCircle,
} as const;

/** One preset of the 30 s preview grid: status, favorite star, select when ready,
 *  and a retry of this preset alone after a failed render (S5, S7, S8). */
export default function PreviewPresetCard({
  presetId,
  status,
  progress,
  active,
  favorite,
  onSelect,
  onToggleFavorite,
  onRetry,
}: PreviewPresetCardProps) {
  const { t } = useTranslation();
  const name = t(`mastering.presets.${presetId}.name`);
  const percent = Math.round(Math.min(1, Math.max(0, progress)) * 100);
  const Icon = STATUS_ICON[status];
  const color = PRESET_COLORS[presetId]?.wave ?? "var(--accent-primary)";

  return (
    <motion.div
      role="group"
      aria-label={name}
      layout
      animate={{ opacity: status === "idle" ? 0.85 : 1, scale: active ? 1.02 : 1 }}
      transition={{ duration: 0.2 }}
      className="relative rounded-2xl border bg-[var(--surface-elevated)]"
      style={{ borderColor: active ? "var(--accent-primary)" : "var(--border-subtle)" }}
    >
      <button
        type="button"
        onClick={onSelect}
        disabled={status !== "ready"}
        aria-pressed={active}
        className="flex min-h-11 w-full flex-col items-start gap-1.5 rounded-2xl p-3 pr-11 text-left transition-colors enabled:hover:bg-[var(--bg-glass-elevated)] disabled:cursor-not-allowed focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-primary)]"
      >
        <span className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
          <span className="size-2.5 shrink-0 rounded-full" style={{ background: color }} aria-hidden="true" />
          {name}
        </span>
        <span className="flex items-center gap-1 text-xs text-[var(--text-secondary)]">
          <Icon
            size={12}
            aria-hidden="true"
            className={status === "processing" ? "animate-spin" : undefined}
            style={status === "error" ? { color: "var(--accent-error)" } : undefined}
          />
          {status === "processing"
            ? t("preview.status.processing", { percent })
            : t(`preview.status.${status}`)}
        </span>
        {status === "processing" && (
          <span className="h-1 w-full overflow-hidden rounded-full bg-[var(--bg-base)]" aria-hidden="true">
            <motion.span
              className="block h-full rounded-full bg-[var(--accent-primary)]"
              initial={false}
              animate={{ width: `${percent}%` }}
              transition={{ duration: 0.3 }}
            />
          </span>
        )}
      </button>
      <button
        type="button"
        onClick={onToggleFavorite}
        aria-pressed={favorite}
        aria-label={t("preview.favorite")}
        className="absolute right-0 top-0 flex size-11 items-center justify-center rounded-full text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-primary)]"
      >
        <Star
          size={15}
          aria-hidden="true"
          fill={favorite ? "var(--accent-primary)" : "none"}
          style={favorite ? { color: "var(--accent-primary)" } : undefined}
        />
      </button>
      {status === "error" && onRetry && (
        <div className="px-3 pb-3">
          <button
            type="button"
            onClick={onRetry}
            className="flex min-h-11 w-full items-center justify-center gap-1.5 rounded-xl border border-[var(--border-subtle)] px-2 text-xs font-semibold text-[var(--accent-primary)] transition-colors hover:bg-[var(--bg-glass-elevated)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-primary)] sm:min-h-8"
          >
            <RotateCcw size={12} aria-hidden="true" />
            {t("preview.retryPreset")}
          </button>
        </div>
      )}
    </motion.div>
  );
}
