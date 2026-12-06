/**
 * Bloque 5B (P1, Lighthouse a11y 83): the studio's icon-only controls and the
 * hidden file input need an accessible name.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string) => key }),
}));
vi.mock("@/features/auth", () => ({ UserMenu: () => null }));
vi.mock("@/presentation/components/LanguageSwitcher", () => ({ default: () => null }));
vi.mock("@/presentation/components/ThemeToggle", () => ({ default: () => null }));
vi.mock("@/presentation/components/TrackChip", () => ({ default: () => null }));

import DropZone from "./DropZone";
import MasteringHeader from "@/features/mastering/components/MasteringHeader";

// framer-motion's whileInView needs it; jsdom has none.
class NoopObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal("IntersectionObserver", NoopObserver);

afterEach(cleanup);

describe("accessible names", () => {
  it("the upload input has a label", () => {
    render(<DropZone onFileSelected={vi.fn()} />);
    expect(screen.getByLabelText("upload.fileInputLabel")).toBeTruthy();
  });

  it("the mobile menu button says what it does, open or closed", () => {
    const props = {
      currentView: "upload" as const,
      session: null,
      processing: false,
      loading: false,
      masteringMode: "manual" as const,
      setMasteringMode: vi.fn(),
      onBackToUpload: vi.fn(),
      setMobileMenuOpen: vi.fn(),
    };
    const { rerender } = render(<MasteringHeader {...props} mobileMenuOpen={false} />);
    expect(screen.getByRole("button", { name: "nav.openMenu" })).toBeTruthy();
    rerender(<MasteringHeader {...props} mobileMenuOpen />);
    expect(screen.getByRole("button", { name: "nav.closeMenu" })).toBeTruthy();
  });
});
