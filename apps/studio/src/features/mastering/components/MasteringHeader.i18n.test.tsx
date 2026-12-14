/**
 * QA-03: the draft chip in the studio header ("Borrador:", its rename hint
 * and the default "Mezcla Principal") goes through i18n; a saved draft name
 * is project data and is shown as is.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ t: (key: string) => key, locale: "en" }),
}));
vi.mock("@/features/auth", () => ({ UserMenu: () => null }));
vi.mock("@/presentation/components/LanguageSwitcher", () => ({ default: () => null }));
vi.mock("@/presentation/components/ThemeToggle", () => ({ default: () => null }));
vi.mock("@/presentation/components/TrackChip", () => ({ default: () => null }));

import MasteringHeader from "./MasteringHeader";

afterEach(cleanup);

function header(draftName?: string) {
  render(
    <MasteringHeader
      currentView="mastering"
      session={{ session_id: "s1", original_path: "a.wav" } as never}
      processing={false}
      loading={false}
      masteringMode="manual"
      setMasteringMode={vi.fn()}
      onBackToUpload={vi.fn()}
      mobileMenuOpen={false}
      setMobileMenuOpen={vi.fn()}
      draftName={draftName}
    />,
  );
}

describe("MasteringHeader draft chip i18n (QA-03)", () => {
  it("translates the label, the rename hint and the default name", () => {
    header();
    expect(screen.getByText("mastering.draftLabel")).toBeTruthy();
    expect(screen.queryByText(/Borrador/)).toBeNull();
    const rename = screen.getByTitle("mastering.renameDraftHint");
    expect(rename.textContent).toContain("mastering.defaultDraftName");
  });

  it("shows a saved draft name as is (previous behavior)", () => {
    header("Pulido");
    expect(screen.getByTitle("mastering.renameDraftHint").textContent).toContain("Pulido");
  });
});
