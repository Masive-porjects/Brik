/**
 * The library button (Bloque 4B U1): a signed-in user opens the library from
 * the studio header and from /upload, whether or not they have legacy tracks.
 * Before, the button only showed with legacy tracks, so users whose work lives
 * in projects never saw it on desktop.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    t: (key: string, a?: unknown, b?: string) => (typeof a === "string" ? a : (b ?? key)),
    locale: "es",
  }),
}));
vi.mock("@/features/auth", () => ({
  UserMenu: ({ onOpenLibrary }: { onOpenLibrary?: () => void }) =>
    onOpenLibrary ? <button onClick={onOpenLibrary}>menu-library</button> : null,
}));
vi.mock("@/presentation/components/LanguageSwitcher", () => ({ default: () => null }));
vi.mock("@/presentation/components/ThemeToggle", () => ({ default: () => null }));
vi.mock("@/presentation/components/TrackChip", () => ({ default: () => null }));

import MasteringHeader from "./MasteringHeader";

afterEach(cleanup);

function header(canOpenLibrary: boolean, onOpenLibrary = vi.fn()) {
  render(
    <MasteringHeader
      currentView="mastering"
      session={null}
      processing={false}
      loading={false}
      masteringMode="manual"
      setMasteringMode={vi.fn()}
      onBackToUpload={vi.fn()}
      mobileMenuOpen={false}
      setMobileMenuOpen={vi.fn()}
      onOpenLibrary={onOpenLibrary}
      canOpenLibrary={canOpenLibrary}
    />,
  );
  return onOpenLibrary;
}

describe("MasteringHeader library button", () => {
  it("shows the library button and the menu entry to a signed-in user and opens the library", () => {
    const onOpenLibrary = header(true);
    fireEvent.click(screen.getByRole("button", { name: "Mis Canciones" }));
    fireEvent.click(screen.getByRole("button", { name: "menu-library" }));
    expect(onOpenLibrary).toHaveBeenCalledTimes(2);
  });

  it("hides both when the library is not available (guest)", () => {
    header(false);
    expect(screen.queryByRole("button", { name: "Mis Canciones" })).toBeNull();
    expect(screen.queryByRole("button", { name: "menu-library" })).toBeNull();
  });
});

describe("MasteringHeader on narrow screens", () => {
  // Bloque 4B U4: at 375 and 768 px the right-hand group did not wrap and
  // pushed the user menu and the menu button off the screen.
  it("lets the actions wrap instead of overflowing the screen", () => {
    header(true);
    const nav = screen.getByRole("navigation");
    const actions = screen.getByRole("button", { name: "Mis Canciones" }).parentElement;
    expect(nav.className.split(" ")).toContain("flex-wrap");
    expect(actions?.className.split(" ")).toEqual(expect.arrayContaining(["flex-wrap", "justify-end", "ml-auto"]));
    expect(actions?.className.split(" ")).not.toContain("shrink-0");
  });
});

// Beta feedback 2026-12-08: the BrikMaster mark takes the user back to the
// landing page without signing them out (a plain link; the session stays).
describe("MasteringHeader brand", () => {
  it("links the BrikMaster mark to the landing page", () => {
    header(true);
    const home = screen.getByRole("link", { name: "Ir al inicio" });
    expect(home.getAttribute("href")).toBe("/");
    expect(home.textContent).toContain("BrikMaster");
  });
});
