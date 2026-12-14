/**
 * Mobile shell polish after the first phone test (S9-S11):
 * - floating pills (Brik IA, agent ghost) sit right above the 56px bar and the
 *   scroll areas keep their last row clear of them;
 * - the bar uses short module labels;
 * - /upload stacks the ghost above the card so the card keeps the full width;
 * - the header leaves the account menu and the language to the drawer.
 * With the shell off, every one of them renders as before.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";

const shell = vi.hoisted(() => ({ on: false }));

vi.mock("@/shared/hooks/useMobileShell", () => ({ useMobileShell: () => shell.on }));
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string) => key }),
}));
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string) => key }),
}));
vi.mock("@/shared/hooks/useFeatures", () => ({
  useFeatures: () => ({ filterDockModules: <T,>(modules: T) => modules }),
}));
vi.mock("@/features/auth", () => ({ UserMenu: () => <div data-testid="user-menu" /> }));
vi.mock("@/presentation/components/LanguageSwitcher", () => ({ default: () => <div data-testid="language" /> }));
vi.mock("@/components/LanguageSwitcher", () => ({ default: () => <div data-testid="language" /> }));
vi.mock("@/presentation/components/ThemeToggle", () => ({ default: () => <div data-testid="theme" /> }));
vi.mock("@/components/ThemeToggle", () => ({ default: () => <div data-testid="theme" /> }));
vi.mock("@/presentation/components/TrackChip", () => ({ default: () => null }));
vi.mock("@/presentation/components/BigGhostWithNotes", () => ({
  default: ({ className }: { className?: string }) => <div data-testid="ghost" className={className} />,
}));
vi.mock("./DropZone", () => ({ default: () => null }));
vi.mock("@/features/upload/components/DropZone", () => ({ default: () => null }));

import MobileBottomBar from "./dock/MobileBottomBar";
import MasteringHeader from "@/features/mastering/components/MasteringHeader";
import MobileDrawer from "./MobileDrawer";
import UploadView from "@/features/upload/components/UploadView";

beforeEach(() => {
  shell.on = false;
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const css = readFileSync(join(__dirname, "../../app/globals.css"), "utf8");
const shellBlock = css.match(/:root\[data-mobile-shell="on"\]\s*\{([^}]*)\}/)?.[1] ?? "";

describe("floating pills on the mobile shell (S9)", () => {
  it("sit right above the bar only while the bar is up", () => {
    expect(css).toMatch(
      /:root\[data-mobile-shell="on"\]\s+\.above-mobile-bar\s*\{\s*bottom:\s*calc\(56px \+ env\(safe-area-inset-bottom, 0px\) \+ 0\.75rem\);/,
    );
  });

  it("keeps the last scroll row clear of a pill", () => {
    expect(shellBlock).toContain("--dock-clearance: calc(56px + env(safe-area-inset-bottom, 0px) + 3.5rem)");
  });

  it("marks the Brik IA pill and the agent ghost", () => {
    const page = readFileSync(join(__dirname, "../../app/mezclas/page.tsx"), "utf8");
    const sidebar = readFileSync(join(__dirname, "../../features/mastering/components/AgentSidebar.tsx"), "utf8");
    expect(page).toMatch(/data-testid="brik-open"[\s\S]{0,900}above-mobile-bar/);
    expect(sidebar).toMatch(/data-testid="brik-ghost"[\s\S]{0,200}above-mobile-bar/);
  });
});

describe("bottom bar labels (S9)", () => {
  it("uses the short labels for the long module names", () => {
    render(<MobileBottomBar activeTab={null} onSelect={vi.fn()} />);
    expect(within(screen.getByTestId("bottom-bar-tab-mezcla")).getByText("nav.shortMix")).toBeTruthy();
    expect(within(screen.getByTestId("bottom-bar-tab-modules")).getByText("nav.shortMaster")).toBeTruthy();
    expect(within(screen.getByTestId("bottom-bar-tab-splitter")).getByText("nav.splitter")).toBeTruthy();
  });
});

describe("upload card (S10)", () => {
  const view = () =>
    render(<UploadView loading={false} uploadBurst={0} onError={vi.fn()} onFileSelected={vi.fn()} />);

  it("shell off: the ghost sits beside the card as before", () => {
    view();
    expect(screen.getByTestId("ghost").className).toBe("left-1/2 -top-8");
    expect(screen.getByTestId("ghost").parentElement!.className.split(" ")).not.toContain("flex-col");
  });

  it("shell on: the ghost stacks above the card, which keeps the full width", () => {
    shell.on = true;
    view();
    const ghost = screen.getByTestId("ghost");
    expect(ghost.parentElement!.className.split(" ")).toContain("flex-col");
    expect(ghost.className.split(" ")).toEqual(expect.arrayContaining(["scale-75", "-mb-6"]));
  });
});

describe("header and drawer (S11)", () => {
  const header = () =>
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
        onOpenLibrary={vi.fn()}
        onConsolidate={vi.fn()}
        canOpenLibrary
      />,
    );
  const drawer = () =>
    render(<MobileDrawer open onClose={vi.fn()} session={null} onBackToUpload={vi.fn()} onOpenLibrary={vi.fn()} />);

  it("shell off: header keeps the account and the language; drawer has no account", () => {
    header();
    expect(screen.getByTestId("user-menu")).toBeTruthy();
    expect(screen.getByTestId("language")).toBeTruthy();
    cleanup();
    drawer();
    expect(screen.queryByTestId("user-menu")).toBeNull();
  });

  it("shell on: header keeps dark mode, my songs and the disc only", () => {
    shell.on = true;
    header();
    expect(screen.queryByTestId("user-menu")).toBeNull();
    expect(screen.queryByTestId("language")).toBeNull();
    expect(screen.getByTestId("theme")).toBeTruthy();
    expect(screen.getByRole("button", { name: "nav.myTracks" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "mastering.defineFinalMix" })).toBeTruthy();
  });

  it("shell on: the drawer holds the account menu and the language", () => {
    shell.on = true;
    drawer();
    const panel = document.body;
    expect(within(panel).getByTestId("user-menu")).toBeTruthy();
    expect(within(panel).getByTestId("language")).toBeTruthy();
    expect(within(panel).getByText("auth.account")).toBeTruthy();
  });
});
