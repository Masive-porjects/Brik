"use client";

import { useTranslation } from "@/i18n";

/** Translated tagline for the auth footer; AuthLayout stays a server component. */
export default function AuthFooterTagline() {
  const { t } = useTranslation();
  return <>{t("auth.footerTagline")}</>;
}
