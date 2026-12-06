"use client";

import Link from "next/link";
import { useEffect } from "react";
import { PanelErrorFallback } from "@/presentation/components/PanelErrorBoundary";
import { useTranslation } from "@/i18n";

/**
 * Last line of defence for the studio route: an error the panel boundaries
 * did not catch shows a retry here instead of unmounting the layout (and the
 * open session), which used to drop the user back on /upload.
 */
export default function StudioError({ error, reset }: { error: Error; reset: () => void }) {
  const { t } = useTranslation();
  useEffect(() => {
    console.error("[studio] the studio failed:", error);
  }, [error]);

  return (
    <div className="flex min-h-[60vh] w-full flex-col items-center justify-center gap-3 p-6">
      <div className="w-full max-w-sm">
        <PanelErrorFallback onRetry={reset} />
      </div>
      <Link href="/upload" className="text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]">
        {t("studio.backToLibrary")}
      </Link>
    </div>
  );
}
