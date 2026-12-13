/**
 * The analysis side panel's master downloads are for admins only (role gating
 * S3): a common user sees them locked, and a click only says they are for
 * premium users (album-mix-master-steps S5). The share card (an image, not
 * audio) stays for everyone.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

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

function sidebarAs(role: "user" | "admin", onDownload = vi.fn()) {
  return render(
    <AuthRoleProvider role={role}>
      <AnalysisSidebar
        open
        onClose={vi.fn()}
        currentTab="analysis"
        onSelectTab={vi.fn()}
        session={{ session_id: "s-1", mastered_path: "/m.wav" } as never}
        activePresetId={null}
        onDownload={onDownload}
        onFileSelected={vi.fn()}
        onError={vi.fn()}
        loading={false}
        isDownloading={false}
      />
    </AuthRoleProvider>,
  );
}

describe("AnalysisSidebar downloads by role", () => {
  it("a common user sees WAV/MP3 locked, a click only shows the premium note, the share card stays", () => {
    const onDownload = vi.fn();
    sidebarAs("user", onDownload);
    const wav = screen.getByRole("button", { name: "WAV" });
    expect(wav.getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByRole("button", { name: "MP3" }).getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(wav);
    expect(onDownload).not.toHaveBeenCalled();
    expect(screen.getByText("access.premiumOnly")).toBeTruthy();
    expect(screen.getByTestId("share-card")).toBeTruthy();
  });

  it("an admin gets the WAV and MP3 downloads", () => {
    sidebarAs("admin");
    expect(screen.getByRole("button", { name: "WAV" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "MP3" })).toBeTruthy();
  });

  it("an admin's click downloads, unlocked", () => {
    const onDownload = vi.fn();
    sidebarAs("admin", onDownload);
    const wav = screen.getByRole("button", { name: "WAV" });
    expect(wav.getAttribute("aria-disabled")).toBeNull();
    fireEvent.click(wav);
    expect(onDownload).toHaveBeenCalledWith("wav");
  });
});
