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
vi.mock("@/components/DeliveryPanel", () => ({
  default: ({ params, onChange }: { params: unknown; onChange: unknown }) => (
    <div data-testid="delivery-panel" data-params={JSON.stringify(params)} data-same-onchange={String(onChange === deliveryOnChange)} />
  ),
}));

const deliveryOnChange = vi.fn();
const deliveryParams = { target_lufs_db: -14 } as never;

import ModuleNavigator from "./ModuleNavigator";

beforeEach(() => {
  shell.on = false;
  features.limit = Infinity;
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
});
afterEach(cleanup);

const navigator = (onSelect = vi.fn(), withDelivery = true) => {
  const view = render(
    <ModuleNavigator
      activeTab="analysis"
      onSelect={onSelect}
      processingProgress={0}
      lufs={{ value: null, source: null }}
      rightPanelOpen={false}
      delivery={withDelivery ? { params: deliveryParams, onChange: deliveryOnChange } : undefined}
    />,
  );
  return Object.assign(onSelect, { unmount: view.unmount });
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

  it("keeps the desktop dock clearance: no mobile-shell marker on the document", () => {
    navigator();
    expect(document.documentElement.hasAttribute("data-mobile-shell")).toBe(false);
    expect(screen.queryByTestId("bottom-bar-delivery")).toBeNull();
  });
});

describe("ModuleNavigator delivery item with the mobile shell on (T3, S3)", () => {
  beforeEach(() => {
    shell.on = true;
  });

  it("shows Entrega in the bar with a 44x44px touch target", () => {
    navigator();
    const item = within(screen.getByTestId("mobile-bottom-bar")).getByTestId("bottom-bar-delivery");
    expect(item.textContent).toContain("Entrega");
    expect(item.className).toMatch(/(^| )min-h-11( |$)/);
    expect(item.className).toMatch(/(^| )min-w-11( |$)/);
    expect(item.getAttribute("aria-expanded")).toBe("false");
  });

  it("has no Entrega item where delivery is not available", () => {
    navigator(vi.fn(), false);
    expect(screen.getByTestId("mobile-bottom-bar")).toBeTruthy();
    expect(screen.queryByTestId("bottom-bar-delivery")).toBeNull();
  });

  it("opens the same DeliveryPanel, with the page's params and handler, in a bottom sheet", () => {
    navigator();
    fireEvent.click(screen.getByTestId("bottom-bar-delivery"));
    const sheet = screen.getByRole("dialog", { name: "Configuración de entrega" });
    expect(sheet.className).toContain("backdrop-blur-2xl");
    expect(sheet.className).toMatch(/(^| )bottom-0( |$)/);
    const panel = within(sheet).getByTestId("delivery-panel");
    expect(panel.dataset.params).toBe(JSON.stringify(deliveryParams));
    expect(panel.dataset.sameOnchange).toBe("true");
    expect(screen.getByTestId("bottom-bar-delivery").getAttribute("aria-expanded")).toBe("true");
  });

  it("closes the delivery sheet with Escape", async () => {
    navigator();
    fireEvent.click(screen.getByTestId("bottom-bar-delivery"));
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByTestId("delivery-panel")).toBeNull());
  });

  it("closes the delivery sheet with a backdrop tap", async () => {
    navigator();
    fireEvent.click(screen.getByTestId("bottom-bar-delivery"));
    fireEvent.click(screen.getByRole("button", { name: "Cerrar panel de entrega" }));
    await waitFor(() => expect(screen.queryByTestId("delivery-panel")).toBeNull());
  });

  it("closes the delivery sheet when Entrega is tapped again", async () => {
    navigator();
    fireEvent.click(screen.getByTestId("bottom-bar-delivery"));
    fireEvent.click(screen.getByTestId("bottom-bar-delivery"));
    await waitFor(() => expect(screen.queryByTestId("delivery-panel")).toBeNull());
  });

  it("shows one sheet at a time: More replaces Entrega", async () => {
    navigator();
    fireEvent.click(screen.getByTestId("bottom-bar-delivery"));
    fireEvent.click(screen.getByTestId("bottom-bar-more"));
    expect(screen.getByRole("dialog", { name: "Más módulos" })).toBeTruthy();
    await waitFor(() => expect(screen.queryByTestId("delivery-panel")).toBeNull());
  });

  it("marks the document so the dock clearance shrinks to the bar, and clears it on unmount", () => {
    const { unmount } = navigator();
    expect(document.documentElement.getAttribute("data-mobile-shell")).toBe("on");
    unmount();
    expect(document.documentElement.hasAttribute("data-mobile-shell")).toBe(false);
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
