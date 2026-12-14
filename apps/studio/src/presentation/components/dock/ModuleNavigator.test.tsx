/**
 * Mobile shell T2 (S2, gated by S1): on mobile the floating ModuleDock gives
 * way to a 56px bottom bar with the same modules and the same onSelect
 * handler. With the shell off, ModuleDock renders exactly as before.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { DOCK_MODULES, type DockModuleDef } from "./types";

const shell = vi.hoisted(() => ({ on: false }));
const features = vi.hoisted(() => ({ limit: Infinity }));

vi.mock("@/shared/hooks/useMobileShell", () => ({ useMobileShell: () => shell.on }));
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ locale: "es", t: (_k: string, fallback?: string) => fallback ?? _k }),
}));
vi.mock("@/shared/hooks/useFeatures", () => ({
  useFeatures: () => ({
    filterDockModules: (modules: readonly DockModuleDef[]) => modules.slice(0, features.limit),
  }),
}));
vi.mock("./DockTelemetryTile", () => ({ LufsTile: () => null, MotorTile: () => null, ProgressTile: () => null }));

import ModuleNavigator from "./ModuleNavigator";

beforeEach(() => {
  shell.on = false;
  features.limit = Infinity;
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
});
afterEach(cleanup);

const navigator = (onSelect = vi.fn()) => {
  render(
    <ModuleNavigator
      activeTab="analysis"
      onSelect={onSelect}
      processingProgress={0}
      lufs={{ value: null, source: null }}
      rightPanelOpen={false}
    />,
  );
  return onSelect;
};

describe("ModuleNavigator with the mobile shell off", () => {
  it("renders the floating ModuleDock as before and no bottom bar", () => {
    navigator();
    const nav = screen.getByRole("navigation");
    expect(nav.className).toMatch(/(^| )fixed( |$)/);
    expect(nav.className).toMatch(/(^| )left-0( |$)/);
    expect(nav.className).toMatch(/(^| )right-0( |$)/);
    for (const mod of DOCK_MODULES) expect(screen.getByTestId(`dock-tab-${mod.key}`)).toBeTruthy();
    expect(screen.queryByTestId("mobile-bottom-bar")).toBeNull();
  });
});

describe("ModuleNavigator with the mobile shell on", () => {
  beforeEach(() => {
    shell.on = true;
  });

  it("replaces the dock with a 56px bottom bar plus the safe area", () => {
    navigator();
    expect(screen.queryByTestId("dock-tab-mezcla")).toBeNull();
    const bar = screen.getByTestId("mobile-bottom-bar");
    expect(bar.className).toContain("h-[calc(56px+env(safe-area-inset-bottom,0px))]");
    expect(bar.className).toContain("pb-[env(safe-area-inset-bottom,0px)]");
    expect(bar.className).toMatch(/(^| )bottom-0( |$)/);
  });

  it("shows four modules and More when the modules exceed four", () => {
    navigator();
    const bar = screen.getByTestId("mobile-bottom-bar");
    const visible = DOCK_MODULES.slice(0, 4);
    for (const mod of visible) expect(within(bar).getByTestId(`bottom-bar-tab-${mod.key}`)).toBeTruthy();
    for (const mod of DOCK_MODULES.slice(4)) expect(within(bar).queryByTestId(`bottom-bar-tab-${mod.key}`)).toBeNull();
    expect(within(bar).getByTestId("bottom-bar-more")).toBeTruthy();
  });

  it("reaches every dock module through the bar and the More sheet", () => {
    navigator();
    fireEvent.click(screen.getByTestId("bottom-bar-more"));
    const sheet = screen.getByRole("dialog");
    for (const mod of DOCK_MODULES.slice(4)) expect(within(sheet).getByTestId(`bottom-bar-tab-${mod.key}`)).toBeTruthy();
    const all = screen.getAllByTestId(/^bottom-bar-tab-/).map((el) => el.dataset.testid);
    expect(all).toEqual(DOCK_MODULES.map((mod) => `bottom-bar-tab-${mod.key}`));
  });

  it("calls the dock's onSelect handler with the tapped module", () => {
    const onSelect = navigator();
    fireEvent.click(screen.getByTestId("bottom-bar-tab-splitter"));
    expect(onSelect).toHaveBeenCalledWith("splitter");
  });

  it("calls the same handler from the More sheet and closes it", async () => {
    const onSelect = navigator();
    fireEvent.click(screen.getByTestId("bottom-bar-more"));
    fireEvent.click(screen.getByTestId("bottom-bar-tab-album"));
    expect(onSelect).toHaveBeenCalledWith("album");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("marks the active module, and More when the active module is in the sheet", () => {
    navigator();
    expect(screen.getByTestId("bottom-bar-more").getAttribute("aria-current")).toBe("page");
    expect(screen.getByTestId("bottom-bar-tab-mezcla").getAttribute("aria-current")).toBeNull();
  });

  it("has no More item when every module fits", () => {
    features.limit = 4;
    navigator();
    expect(screen.getAllByTestId(/^bottom-bar-tab-/)).toHaveLength(4);
    expect(screen.queryByTestId("bottom-bar-more")).toBeNull();
  });

  it("keeps touch targets at least 44x44px", () => {
    navigator();
    for (const el of [...screen.getAllByTestId(/^bottom-bar-tab-/), screen.getByTestId("bottom-bar-more")]) {
      expect(el.className).toMatch(/(^| )min-h-11( |$)/);
      expect(el.className).toMatch(/(^| )min-w-11( |$)/);
    }
  });
});
