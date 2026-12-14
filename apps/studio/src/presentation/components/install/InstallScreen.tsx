"use client";

import { useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import { ArrowRight, CheckCircle2, Download, Info, Share, SquarePlus } from "lucide-react";
import { useTranslation } from "@/i18n";
import { useInstallPrompt } from "@/shared/hooks/useInstallPrompt";

const primaryClass =
  "inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-xl bg-primary px-5 py-2.5 text-sm font-semibold text-[var(--color-on-primary)] transition-colors hover:bg-primary-container focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/70";

const secondaryClass =
  "inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-hover)] px-5 py-2.5 text-sm font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--accent-primary)]";

/**
 * /instalar: reached from the landing QR. Does the most the browser allows:
 * opens the install prompt, shows the iOS steps, or explains the limit.
 * A web page cannot install the app by itself.
 */
export default function InstallScreen() {
  const { t } = useTranslation();
  const { status, promptInstall } = useInstallPrompt();
  const [dismissed, setDismissed] = useState(false);

  const onInstall = async () => {
    const outcome = await promptInstall();
    setDismissed(outcome === "dismissed");
  };

  const studioLink = (
    <Link href="/upload" className={secondaryClass}>
      {t("install.openStudio")}
      <ArrowRight className="h-4 w-4" aria-hidden="true" />
    </Link>
  );

  return (
    <div className="w-full rounded-3xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-6 shadow-[var(--shadow-heavy)] backdrop-blur-2xl">
      <h1 className="text-center text-xl font-bold tracking-tight text-[var(--text-primary)]">
        {t("install.title")}
      </h1>
      <p className="mt-2 text-center text-sm leading-relaxed text-[var(--text-secondary)]">
        {t("install.subtitle")}
      </p>

      <AnimatePresence mode="wait">
        <motion.div
          key={status}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={{ duration: 0.25, ease: "easeOut" }}
          className="mt-5 flex flex-col gap-3"
        >
          {status === "checking" && (
            <div className="h-11 w-full animate-pulse rounded-xl bg-[var(--surface-hover)]" aria-hidden="true" />
          )}

          {status === "installed" && (
            <>
              <p className="flex items-center justify-center gap-2 text-sm font-medium text-primary">
                <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                {t("install.installed")}
              </p>
              <Link href="/upload" className={primaryClass}>
                {t("install.openStudio")}
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
            </>
          )}

          {status === "prompt" && (
            <>
              <button type="button" onClick={() => void onInstall()} className={primaryClass}>
                <Download className="h-4 w-4" aria-hidden="true" />
                {t("install.installButton")}
              </button>
              <p className="text-center text-xs text-[var(--text-muted)]">
                {dismissed ? t("install.dismissed") : t("install.promptHint")}
              </p>
              {studioLink}
            </>
          )}

          {status === "ios" && (
            <>
              <ol className="flex flex-col gap-2.5 text-sm text-[var(--text-secondary)]">
                <li className="flex items-center gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-hover)] px-3.5 py-2.5">
                  <Share className="h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
                  <span>{t("install.iosStep1")}</span>
                </li>
                <li className="flex items-center gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-hover)] px-3.5 py-2.5">
                  <SquarePlus className="h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
                  <span>{t("install.iosStep2")}</span>
                </li>
              </ol>
              <p className="text-center text-xs text-[var(--text-muted)]">{t("install.iosHint")}</p>
              {studioLink}
            </>
          )}

          {status === "unsupported" && (
            <>
              <p className="flex items-start gap-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-hover)] px-3.5 py-2.5 text-sm text-[var(--text-secondary)]">
                <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                <span>{dismissed ? t("install.dismissed") : t("install.unsupported")}</span>
              </p>
              {studioLink}
            </>
          )}
        </motion.div>
      </AnimatePresence>
    </div>
  );
}
