/**
 * The analysis side panel's master downloads are for admins only (role gating
 * S3); the share card (an image, not audio) stays for everyone.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import { AuthRoleProvider } from "@/features/auth/testing/AuthRoleProvider";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, fallback?: unknown) => (typeof fallback === "string" ? fallback : key),
  }),
}));
vi.mock("next/dynamic", () => ({ default: () => () => null }));
vi.mock("@/presentation/components/StereoField", () => ({ default: () => null }));
vi.mock("@/presentation/components/ShareCard", () => ({ default: () => <div data-testid="share-card" /> }));
vi.mock("@/presentation/components/DropZone", () => ({ default: () => null }));
vi.mock("@/features/mastering/studioBackend", () => ({ playerSources: () => null }));

import AnalysisSidebar from "./AnalysisSidebar";

afterEach(cleanup);

function sidebarAs(role: "user" | "admin") {
  return render(
    <AuthRoleProvider role={role}>
      <AnalysisSidebar
        open
        onClose={vi.fn()}
        currentTab="analysis"
        onSelectTab={vi.fn()}
        session={{ session_id: "s-1", mastered_path: "/m.wav" } as never}
        activePresetId={null}
        onDownload={vi.fn()}
        onFileSelected={vi.fn()}
        onError={vi.fn()}
        loading={false}
        isDownloading={false}
      />
    </AuthRoleProvider>,
  );
}

describe("AnalysisSidebar downloads by role", () => {
  it("a common user gets no WAV/MP3 download, the share card stays", () => {
    sidebarAs("user");
    expect(screen.queryByRole("button", { name: "WAV" })).toBeNull();
    expect(screen.queryByRole("button", { name: "MP3" })).toBeNull();
    expect(screen.getByTestId("share-card")).toBeTruthy();
  });

  it("an admin gets the WAV and MP3 downloads", () => {
    sidebarAs("admin");
    expect(screen.getByRole("button", { name: "WAV" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "MP3" })).toBeTruthy();
  });
});
