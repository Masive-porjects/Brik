"use client";

import { useRef, useState } from "react";
import { motion } from "framer-motion";
import { Loader2, ShieldCheck, Target, Upload } from "lucide-react";
import type { MasteringReport } from "@/adapters/api/client";
import { useTranslation } from "@/i18n/useTranslation";

/**
 * master-quality-pass S5: master against a reference track. The user uploads a
 * finished song that sounds the way they want; with the switch on, the next
 * master takes its tone (Match EQ toward its spectrum) and its loudness.
 *
 * ``ReferenceMatchCard`` only draws; ``ReferenceMatchPanel`` owns the upload.
 */

const ACCEPT = ".wav,.mp3,audio/wav,audio/mpeg";

interface ReferenceMatchCardProps {
  referenceFilename: string | null;
  enabled: boolean;
  uploading: boolean;
  error: string | null;
  /** A master is rendering: nothing may change under it. */
  disabled: boolean;
  report: MasteringReport | null;
  onFileSelected: (file: File) => void;
  onToggle: (enabled: boolean) => void;
}

function formatLufs(value: number, locale: string): string {
  return value.toLocaleString(locale === "en" ? "en-US" : "es-419", {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
}

export function ReferenceMatchCard({
  referenceFilename,
  enabled,
  uploading,
  error,
  disabled,
  report,
  onFileSelected,
  onToggle,
}: ReferenceMatchCardProps) {
  const { t, locale } = useTranslation();
  const inputRef = useRef<HTMLInputElement>(null);
  const hasReference = Boolean(referenceFilename);
  const matched = report?.reference_match ?? null;
  const switchDisabled = disabled || uploading || !hasReference;

  return (
    <motion.section
      data-testid="reference-match"
      aria-label={t("mastering.referenceTitle")}
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.25 }}
      className="mx-auto flex w-full max-w-xl flex-col gap-2 rounded-2xl px-3 py-2.5 backdrop-blur-2xl"
      style={{
        background: "var(--bg-glass-elevated)",
        border: "1px solid var(--border-subtle)",
      }}
    >
      <div className="flex items-center gap-2">
        <Target
          size={14}
          aria-hidden="true"
          className="shrink-0"
          style={{ color: "var(--accent-primary)" }}
        />
        <div className="min-w-0 flex-1">
          <p className="text-[11px] font-semibold text-[var(--text-primary)]">
            {t("mastering.referenceTitle")}
          </p>
          <p className="truncate text-[10px] text-[var(--text-secondary)]">
            {hasReference ? referenceFilename : t("mastering.referenceEmpty")}
          </p>
        </div>
        <input
          ref={inputRef}
          data-testid="reference-file-input"
          type="file"
          accept={ACCEPT}
          className="hidden"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) onFileSelected(file);
            event.target.value = "";
          }}
        />
        <motion.button
          type="button"
          whileHover={{ scale: 1.03 }}
          whileTap={{ scale: 0.97 }}
          disabled={disabled || uploading}
          onClick={() => inputRef.current?.click()}
          className="flex shrink-0 items-center gap-1 rounded-full px-2.5 py-1 text-[10px] font-medium text-[var(--text-primary)] transition-opacity disabled:opacity-50"
          style={{
            background: "var(--surface-elevated)",
            border: "1px solid var(--border-subtle)",
          }}
          title={t("mastering.referenceFormats")}
        >
          {uploading ? (
            <Loader2 size={12} aria-hidden="true" className="animate-spin" />
          ) : (
            <Upload size={12} aria-hidden="true" />
          )}
          {uploading
            ? t("mastering.referenceUploading")
            : hasReference
              ? t("mastering.referenceChange")
              : t("mastering.referenceUpload")}
        </motion.button>
      </div>

      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[10px] text-[var(--text-primary)]">
            {t("mastering.referenceMatchToggle")}
          </p>
          <p className="text-[10px] text-[var(--text-secondary)]">
            {t("mastering.referenceMatchHint")}
          </p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={enabled}
          aria-label={t("mastering.referenceMatchToggle")}
          disabled={switchDisabled}
          onClick={() => onToggle(!enabled)}
          className="relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-40"
          style={{
            background: enabled ? "var(--accent-primary)" : "var(--surface-elevated)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          <motion.span
            aria-hidden="true"
            className="absolute top-0.5 h-3.5 w-3.5 rounded-full"
            style={{ background: "var(--text-primary)" }}
            animate={{ left: enabled ? 18 : 2 }}
            transition={{ type: "spring", stiffness: 500, damping: 32 }}
          />
        </button>
      </div>

      {matched && matched.reference_lufs !== null && (
        <p className="text-[10px] text-[var(--text-secondary)]">
          {t("mastering.referenceMatched", {
            lufs: formatLufs(matched.reference_lufs, locale),
            bands: String(Object.keys(matched.band_gains_db).length),
          })}
        </p>
      )}

      {error && (
        <p role="alert" className="text-[10px] text-[var(--text-secondary)]">
          {error}
        </p>
      )}
    </motion.section>
  );
}

interface ReferenceMatchPanelProps {
  /** The studio backend's upload (demo session or project). */
  upload: (file: File) => Promise<string>;
  referenceFilename: string | null;
  enabled: boolean;
  disabled: boolean;
  report: MasteringReport | null;
  onToggle: (enabled: boolean) => void;
  /** The upload landed: the open track now has this reference. */
  onUploaded: (filename: string) => void;
}

export function ReferenceMatchPanel({
  upload,
  referenceFilename,
  enabled,
  disabled,
  report,
  onToggle,
  onUploaded,
}: ReferenceMatchPanelProps) {
  const { t } = useTranslation();
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleFile = async (file: File) => {
    setUploading(true);
    setError(null);
    try {
      onUploaded(await upload(file));
    } catch {
      setError(t("mastering.referenceUploadError"));
    } finally {
      setUploading(false);
    }
  };

  return (
    <ReferenceMatchCard
      referenceFilename={referenceFilename}
      enabled={enabled}
      uploading={uploading}
      error={error}
      disabled={disabled}
      report={report}
      onFileSelected={(file) => void handleFile(file)}
      onToggle={onToggle}
    />
  );
}

/** master-quality-pass S1: say when the stereo guard protected the image. */
export function StereoGuardNote({ report }: { report: MasteringReport | null }) {
  const { t, locale } = useTranslation();
  const guard = report?.stereo_guard;
  if (!guard || guard.output_correlation === null) return null;
  const correlation = guard.output_correlation.toLocaleString(
    locale === "en" ? "en-US" : "es-419",
    { minimumFractionDigits: 2, maximumFractionDigits: 2 },
  );
  return (
    <motion.p
      role="note"
      data-testid="stereo-guard"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      className="mx-auto flex max-w-xl items-center justify-center gap-1 text-center text-[11px] leading-snug text-[var(--text-secondary)]"
    >
      <ShieldCheck size={12} aria-hidden="true" style={{ color: "var(--accent-primary)" }} />
      {t("mastering.stereoGuardNote", { correlation })}
    </motion.p>
  );
}
