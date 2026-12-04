"use client";

import { useState, useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import LicenseGuard from "@/components/LicenseGuard";
import MobileDrawer from "@/components/MobileDrawer";
import { useTranslation } from "@/i18n";
import {
  useMastering,
  MasteringHeader,
  MasteringOverlays,
  SelectWorkflowModal,
} from "@/features/mastering";
import { UploadView } from "@/features/upload";
import { LibraryView, ResumeSessionModal } from "@/features/remastering-history";
import { useAuth } from "@/features/auth";
import { fetchLatestUserTrack, type Track } from "@/features/tracks";

export default function UploadPage() {
  const router = useRouter();
  const { user, isLoading: authLoading } = useAuth();
  const { t } = useTranslation();
  const workflow = useMastering();

  const [libraryOpen, setLibraryOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [latestTrack, setLatestTrack] = useState<Track | null>(null);
  const [hasSavedTracks, setHasSavedTracks] = useState(false);
  const [resumeModalOpen, setResumeModalOpen] = useState(false);
  const [workflowModalOpen, setWorkflowModalOpen] = useState(false);
  const [isNavigatingToStudio, setIsNavigatingToStudio] = useState(false);
  const [pendingTrackTitle, setPendingTrackTitle] = useState<string>("");
  const hasCheckedLatestRef = useRef(false);

  // Signed out: drop the returning-user state in the same commit instead of
  // resetting it from an effect one render later.
  if (!user) {
    if (latestTrack !== null) setLatestTrack(null);
    if (hasSavedTracks) setHasSavedTracks(false);
    if (resumeModalOpen) setResumeModalOpen(false);
  }

  // Check for returning user's latest project without forcing blindly into mastering
  useEffect(() => {
    if (!user) return;
    if (hasCheckedLatestRef.current) return;
    hasCheckedLatestRef.current = true;

    fetchLatestUserTrack(user.id).then((track) => {
      if (track) {
        setLatestTrack(track);
        setHasSavedTracks(true);
        if (!workflow.session) {
          setResumeModalOpen(true);
        }
      } else {
        setLatestTrack(null);
        setHasSavedTracks(false);
        setResumeModalOpen(false);
      }
    });
  }, [user, workflow.session]);

  const handleFileSelected = async (file: File) => {
    setPendingTrackTitle(file.name.replace(/\.[^/.]+$/, ""));
    await workflow.handleFileSelected(file);
    // After audio upload and spectral analysis completes, show the mode choice modal
    setWorkflowModalOpen(true);
  };

  const handleConfirmWorkflow = (mode: "manual" | "ai") => {
    setIsNavigatingToStudio(true);
    router.push(`/mezclas?mode=${mode}`);
  };

  const handleResumeProject = async (track: Track) => {
    setResumeModalOpen(false);
    window.open(`/mezclas?track=${track.id}`, "_blank");
  };

  const handleSelectTrackFromLibrary = async (track: Track) => {
    setLibraryOpen(false);
    window.open(`/mezclas?track=${track.id}`, "_blank");
  };

  return (
    <LicenseGuard>
      <main className="min-h-[100dvh] flex flex-col bg-[var(--bg-app)] text-[var(--text-primary)] overflow-y-auto font-sans relative selection:bg-[var(--accent-primary)] selection:text-white">
        {!authLoading && !user && (
          <div
            role="note"
            className="fixed top-4 left-1/2 z-40 flex max-w-md -translate-x-1/2 items-center gap-3 rounded-xl px-4 py-2 text-sm backdrop-blur-2xl"
            style={{
              background: "var(--bg-glass-elevated)",
              border: "1px solid var(--border-subtle)",
              color: "var(--text-secondary)",
            }}
          >
            <span>
              {t(
                "upload.guestSaveRequiresAccount",
                "Modo demo: nada se guarda. Crea una cuenta para guardar tus proyectos.",
              )}
            </span>
            <Link
              href="/register"
              className="shrink-0 font-semibold transition-opacity hover:opacity-80"
              style={{ color: "var(--accent-primary)" }}
            >
              {t("upload.guestCreateAccountCta", "Crear cuenta")}
            </Link>
          </div>
        )}
        {workflow.cloudUploadError && (
          <div
            role="status"
            aria-live="polite"
            className="fixed bottom-4 left-1/2 z-50 max-w-md -translate-x-1/2 rounded-xl px-4 py-3 text-sm backdrop-blur-2xl"
            style={{
              background: "var(--bg-glass-elevated)",
              border: "1px solid var(--accent-warning)",
              color: "var(--text-primary)",
            }}
          >
            {workflow.cloudUploadError}
          </div>
        )}
        {/* Global Overlays & Modals */}
        <MasteringOverlays
          currentView="upload"
          session={workflow.session}
          params={workflow.params}
          setParams={workflow.setParams}
          errorModal={workflow.errorModal}
          setErrorModal={workflow.setErrorModal}
          overMasterWarning={workflow.overMasterWarning}
          onOverMasterConfirm={workflow.handleOverMasterConfirm}
          onOverMasterCancel={workflow.handleOverMasterCancel}
          loading={workflow.loading}
          uploadProgress={workflow.uploadProgress}
          processing={workflow.processing}
          processingProgress={workflow.progress}
        />

        {/* Header Bar */}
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
          onOpenLibrary={() => setLibraryOpen(true)}
          autosaveStatus={workflow.autosaveStatus}
          hasSavedTracks={hasSavedTracks}
        />

        <MobileDrawer
          open={mobileMenuOpen}
          onClose={() => setMobileMenuOpen(false)}
          session={workflow.session}
          onBackToUpload={() => setMobileMenuOpen(false)}
          onOpenLibrary={() => setLibraryOpen(true)}
        />

        {/* Upload Workspace */}
        <div className="flex-1 flex flex-col justify-between py-6 px-4">
          <UploadView
            loading={workflow.loading}
            uploadBurst={workflow.uploadBurst}
            onError={(title, message) => workflow.setErrorModal({ title, message })}
            onFileSelected={handleFileSelected}
          />
        </div>

        {/* User Songs Library / History Modal */}
        <LibraryView
          isOpen={libraryOpen}
          onClose={() => setLibraryOpen(false)}
          currentTrackId={workflow.currentTrack?.id}
          onOpenProject={
            user ? (projectId) => router.push(`/mezclas?project=${projectId}`) : undefined
          }
          onSelectTrack={handleSelectTrackFromLibrary}
          onNewUpload={() => {
            setLibraryOpen(false);
            setResumeModalOpen(false);
          }}
          onTracksCountChange={(count) => setHasSavedTracks(count > 0)}
        />

        {/* Prompt to Resume Latest Project for Returning Users */}
        <ResumeSessionModal
          isOpen={resumeModalOpen}
          track={latestTrack}
          isLoading={workflow.isLoadingTrackProject}
          onContinue={handleResumeProject}
          onNewTrack={() => {
            setResumeModalOpen(false);
          }}
          onOpenLibrary={() => {
            setResumeModalOpen(false);
            setLibraryOpen(true);
          }}
        />

        {/* Modal to choose workflow mode (Manual vs AI Assistant) upon new upload */}
        <SelectWorkflowModal
          isOpen={workflowModalOpen}
          trackTitle={pendingTrackTitle}
          onConfirm={handleConfirmWorkflow}
          isLoading={isNavigatingToStudio}
          canDismiss={false}
        />
      </main>
    </LicenseGuard>
  );
}