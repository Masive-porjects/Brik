/**
 * Bloque 4B U3: on phones the Player mounted only once the session arrived
 * and pushed the whole studio down 164 px (CLS 0.154 at 375 px). Its space
 * is now reserved while the session loads.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, fallback?: unknown) => (typeof fallback === "string" ? fallback : key),
  }),
}));
vi.mock("@/presentation/components/Player", () => ({ default: () => <div data-testid="player" /> }));
vi.mock("@/presentation/components/MobilePresetStrip", () => ({ default: () => null }));
vi.mock("@/features/mastering/studioBackend", () => ({ playerSources: () => ({ original: null, mastered: null }) }));

import MobileMasteringView from "./MobileMasteringView";
import { AuthRoleProvider } from "@/features/auth/testing/AuthRoleProvider";

afterEach(cleanup);

const view = (session: unknown) =>
  render(
    <MobileMasteringView
      session={session as never}
      currentTab="analysis"
      sheetTab={null}
      setCurrentTab={vi.fn()}
      activePresetId={null}
      processing={false}
      masterBurst={0}
      error={null}
      onPresetSelect={vi.fn()}
      onProcess={vi.fn()}
      onDownload={vi.fn()}
      isDownloading={false}
      renderTabContent={() => null}
    />,
  );

describe("MobileMasteringView player slot", () => {
  it("reserves the Player's height while the session loads", () => {
    view(null);
    const slot = screen.getByTestId("player-placeholder");
    expect(slot.getAttribute("aria-hidden")).toBe("true");
    expect(slot.className.split(" ")).toContain("h-41");
    expect(screen.queryByTestId("player")).toBeNull();
  });

  it("shows the Player once the session is there", () => {
    view({ session_id: "s-1" });
    expect(screen.getByTestId("player")).toBeTruthy();
    expect(screen.queryByTestId("player-placeholder")).toBeNull();
  });
});

describe("MobileMasteringView master report (Bloque 5B review H1)", () => {
  it("shows the metrics pill and why the master is under its target", () => {
    view({
      session_id: "s-1",
      mastering_report: {
        lufs_i: -16.6,
        true_peak_dbtp: -1,
        output_sr: 44100,
        output_bit_depth: 24,
        loudness_shortfall: { target_lufs: -14, reached_lufs: -16.6, gain_needed_db: 9, gain_applied_db: 6, reason: "gain_capped" },
      },
    });

    expect(screen.getByTestId("loudness-shortfall")).toBeTruthy();
    expect(screen.getByRole("button", { name: "report.showFullReport" })).toBeTruthy();
  });
});

describe("MobileMasteringView master download by role (role gating S3)", () => {
  const mastered = { session_id: "s-1", mastered_path: "/m.wav" };
  const viewAs = (role: "user" | "admin", onDownload = vi.fn()) =>
    render(
      <AuthRoleProvider role={role}>
        <MobileMasteringView
          session={mastered as never}
          currentTab={null}
          sheetTab={null}
          setCurrentTab={vi.fn()}
          activePresetId={null}
          processing={false}
          masterBurst={0}
          error={null}
          onPresetSelect={vi.fn()}
          onProcess={vi.fn()}
          onDownload={onDownload}
          isDownloading={false}
          renderTabContent={() => null}
        />
      </AuthRoleProvider>,
    );

  it("a common user keeps the player and sees the downloads locked, with a premium note on click", () => {
    const onDownload = vi.fn();
    viewAs("user", onDownload);
    expect(screen.getByTestId("player")).toBeTruthy();
    const wav = screen.getByRole("button", { name: "WAV (24-bit)" });
    expect(wav.getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByRole("button", { name: "MP3 (320kbps)" }).getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(wav);
    expect(onDownload).not.toHaveBeenCalled();
    expect(screen.getByText("access.premiumOnly")).toBeTruthy();
  });

  it("an admin gets the WAV and MP3 downloads", () => {
    viewAs("admin");
    expect(screen.getByText("WAV (24-bit)")).toBeTruthy();
    expect(screen.getByText("MP3 (320kbps)")).toBeTruthy();
    expect(screen.getByRole("button", { name: "WAV (24-bit)" }).getAttribute("aria-disabled")).toBeNull();
  });
});
