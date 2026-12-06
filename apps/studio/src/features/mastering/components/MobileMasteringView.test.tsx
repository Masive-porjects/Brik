/**
 * Bloque 4B U3: on phones the Player mounted only once the session arrived
 * and pushed the whole studio down 164 px (CLS 0.154 at 375 px). Its space
 * is now reserved while the session loads.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string, fallback?: string) => fallback ?? key }),
}));
vi.mock("@/presentation/components/Player", () => ({ default: () => <div data-testid="player" /> }));
vi.mock("@/presentation/components/MobilePresetStrip", () => ({ default: () => null }));
vi.mock("@/features/mastering/studioBackend", () => ({ playerSources: () => ({ original: null, mastered: null }) }));

import MobileMasteringView from "./MobileMasteringView";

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
