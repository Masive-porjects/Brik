"use client";

import { ShieldCheck } from "lucide-react";
import { useTranslation } from "@/i18n/useTranslation";

/**
 * The privacy promise (owner decision, docs/recovery/decisions.md D10):
 * BrikMaster never uses users' audio to train anything. Shown on the landing
 * and next to the upload.
 */
export default function PrivacyPromise({ className = "" }: { className?: string }) {
  const { t } = useTranslation();
  return (
    <p
      data-testid="privacy-promise"
      className={`inline-flex items-center justify-center gap-1.5 text-xs text-[var(--text-secondary)] ${className}`}
    >
      <ShieldCheck size={14} aria-hidden className="shrink-0 text-[var(--accent-primary)]" />
      <span>{t("privacy.noTraining")}</span>
    </p>
  );
}
