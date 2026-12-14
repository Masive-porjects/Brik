"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { motion } from "framer-motion";
import { CheckCircle2, Download, Smartphone } from "lucide-react";
import QRCode from "qrcode";
import { useTranslation } from "@/i18n";
import { useIsMobile } from "@/shared/useIsMobile";
import { useInstallPrompt } from "@/shared/hooks/useInstallPrompt";
import BigGhostWithNotes from "@/presentation/components/BigGhostWithNotes";

/**
 * A QR must stay dark-on-light to scan reliably in both themes, and the QR
 * library needs literal colors: these mirror the dark theme's `--bg-base`
 * (modules) and `--text-primary` (background) tokens.
 */
const QR_DARK = "#0b0b0c";
const QR_LIGHT = "#f4f4f2";

const INSTALL_PATH = "/instalar";

const actionClass =
  "inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-primary px-5 py-2.5 text-sm font-semibold text-[var(--color-on-primary)] transition-colors hover:bg-primary-container focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/70";

/** Builds the QR for `${origin}/instalar` once the runtime origin is known. */
function useInstallQr(enabled: boolean): { url: string; src: string } | null {
  const [qr, setQr] = useState<{ url: string; src: string } | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const url = `${window.location.origin}${INSTALL_PATH}`;
    QRCode.toString(url, {
      type: "svg",
      margin: 1,
      errorCorrectionLevel: "M",
      color: { dark: QR_DARK, light: QR_LIGHT },
    })
      .then((svg) => {
        if (!cancelled) setQr({ url, src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}` });
      })
      .catch(() => {
        // Without a QR the visible link below still opens the install page.
      });
    return () => {
      cancelled = true;
    };
  }, [enabled]);

  return enabled ? qr : null;
}

/**
 * Landing section "install BrikMaster on your phone". Desktop: a QR to the
 * /instalar page (plus the desktop PWA install when the browser offers it).
 * Phone: the install action itself, since nobody scans their own screen.
 */
export default function LandingInstallApp() {
  const { t } = useTranslation();
  const isMobile = useIsMobile();
  const { status, promptInstall } = useInstallPrompt();
  const qr = useInstallQr(isMobile === false);

  const installButton = (
    <button type="button" onClick={() => void promptInstall()} className={actionClass}>
      <Download className="h-4 w-4" aria-hidden="true" />
      {t("landing.install.installButton")}
    </button>
  );

  const installedNote = (
    <p className="inline-flex items-center gap-2 text-sm font-medium text-primary">
      <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
      {t("landing.install.installed")}
    </p>
  );

  return (
    <section
      id="instalar-app"
      className="relative w-full overflow-hidden bg-[var(--bg-app)] px-4 py-20 sm:px-8 lg:px-12"
    >
      <div
        aria-hidden="true"
        className="pointer-events-none absolute left-1/2 top-1/2 h-[320px] w-[320px] -translate-x-1/2 -translate-y-1/2 rounded-full opacity-20 blur-[120px] sm:w-[560px]"
        style={{
          background:
            "radial-gradient(circle, rgba(110,233,224,0.45) 0%, rgba(175,82,222,0.25) 55%, transparent 75%)",
        }}
      />

      <motion.div
        initial={{ opacity: 0, y: 18 }}
        whileInView={{ opacity: 1, y: 0 }}
        viewport={{ once: true, amount: 0.2 }}
        transition={{ duration: 0.5, ease: "easeOut" }}
        className="relative z-10 mx-auto flex max-w-4xl flex-col items-center gap-8 rounded-3xl border border-[var(--border-strong)] bg-[var(--bg-glass)] p-6 shadow-[var(--shadow-heavy)] backdrop-blur-2xl sm:p-10 md:flex-row md:justify-between"
      >
        <div className="flex flex-col items-center gap-4 text-center md:items-start md:text-left">
          <span className="inline-flex w-fit items-center gap-2 rounded-full border border-primary/30 bg-primary/10 px-3.5 py-1 text-[11px] font-semibold uppercase tracking-widest text-primary">
            <Smartphone className="h-3.5 w-3.5" aria-hidden="true" />
            {t("landing.install.badge")}
          </span>
          <h2 className="text-balance text-2xl font-bold leading-tight tracking-tight text-[var(--text-primary)] sm:text-3xl">
            {t("landing.install.title")}
          </h2>
          <p className="max-w-md text-sm leading-relaxed text-[var(--text-secondary)] sm:text-base">
            {isMobile ? t("landing.install.subtitleMobile") : t("landing.install.subtitleDesktop")}
          </p>

          {/* isMobile === null: not measured yet, render no action. */}
          {isMobile !== null && (
            <div className="flex flex-col items-center gap-3 md:items-start">
              {status === "installed"
                ? installedNote
                : status === "prompt"
                  ? installButton
                  : isMobile && (
                      <Link href={INSTALL_PATH} className={actionClass}>
                        <Download className="h-4 w-4" aria-hidden="true" />
                        {t("landing.install.howToInstall")}
                      </Link>
                    )}
              {isMobile === false && status === "prompt" && (
                <p className="max-w-sm text-xs text-[var(--text-muted)]">{t("landing.install.desktopHint")}</p>
              )}
            </div>
          )}
        </div>

        {isMobile === false && (
          <div className="relative flex shrink-0 flex-col items-center gap-3">
            <BigGhostWithNotes
              size={40}
              radius={52}
              noteCount={5}
              className="pointer-events-none absolute -right-8 -top-10 hidden lg:block"
            />
            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-3 backdrop-blur-xl">
              {qr ? (
                // eslint-disable-next-line @next/next/no-img-element -- inline SVG data URL, nothing to optimize
                <img
                  src={qr.src}
                  alt={t("landing.install.qrAlt")}
                  width={176}
                  height={176}
                  className="h-44 w-44 rounded-lg"
                />
              ) : (
                <div className="h-44 w-44 animate-pulse rounded-lg bg-[var(--surface-hover)]" aria-hidden="true" />
              )}
            </div>
            <p className="text-xs text-[var(--text-muted)]">{t("landing.install.scanHint")}</p>
            {qr && (
              <Link
                href={INSTALL_PATH}
                className="font-mono text-xs text-primary underline-offset-4 hover:underline"
              >
                {qr.url.replace(/^https?:\/\//, "")}
              </Link>
            )}
          </div>
        )}
      </motion.div>
    </section>
  );
}
