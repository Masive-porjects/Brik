"use client";

import { useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import { ArrowLeft, Disc3 } from "lucide-react";
import LicenseGuard from "@/components/LicenseGuard";
import MobileDrawer from "@/components/MobileDrawer";
import { useTranslation } from "@/i18n";
import { useMastering, MasteringHeader } from "@/features/mastering";
import { useAuth } from "@/features/auth";

const AlbumMastering = dynamic(() => import("@/presentation/components/AlbumMastering"), {
  loading: () => <div className="min-h-[240px]" aria-busy="true" />,
});

/**
 * The album module on its own route (owner, 2026-12-12): reachable from the
 * upload screen without loading a single track first. A signed-in user's album
 * is a project; a guest's tracks are demo sessions.
 */
export default function AlbumPage() {
  const { user } = useAuth();
  const { t } = useTranslation();
  const workflow = useMastering();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  return (
    <LicenseGuard>
      <main className="min-h-[100dvh] flex flex-col bg-[var(--bg-app)] text-[var(--text-primary)] overflow-y-auto font-sans relative selection:bg-[var(--accent-primary)] selection:text-[var(--text-on-accent)]">
        <MasteringHeader
          currentView="upload"
          session={workflow.session}
          processing={workflow.processing}
          loading={workflow.loading}
          masteringMode="manual"
          setMasteringMode={() => {}}
          onBackToUpload={() => {}}
          mobileMenuOpen={mobileMenuOpen}
          setMobileMenuOpen={setMobileMenuOpen}
          autosaveStatus={workflow.autosaveStatus}
          canOpenLibrary={false}
        />

        <MobileDrawer
          open={mobileMenuOpen}
          onClose={() => setMobileMenuOpen(false)}
          session={workflow.session}
          onBackToUpload={() => setMobileMenuOpen(false)}
        />

        <div className="mx-auto w-full max-w-5xl flex-1 px-4 py-6 sm:px-6">
          <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex size-10 items-center justify-center rounded-xl border border-[var(--accent-primary)]/30 bg-[var(--accent-primary)]/15 text-[var(--accent-primary)]">
                <Disc3 size={20} />
              </div>
              <div>
                <h1 className="text-xl font-extrabold tracking-tight">{t("album.pageTitle")}</h1>
                <p className="text-xs text-[var(--text-secondary)]">{t("album.pageSubtitle")}</p>
              </div>
            </div>
            <Link
              href="/upload"
              className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium text-[var(--text-secondary)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
            >
              <ArrowLeft size={14} />
              {t("album.backToUpload")}
            </Link>
          </div>

          <AlbumMastering signedIn={Boolean(user)} />
        </div>
      </main>
    </LicenseGuard>
  );
}
