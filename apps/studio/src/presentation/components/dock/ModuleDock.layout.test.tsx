/**
 * Bloque 4B U3: with the analysis panel open, the dock was still centred on
 * the whole viewport, so its right half (and the "Análisis" label) sat over
 * the panel and covered "Factor de Cresta". It now centres in the area left
 * of the panel (w-80, 2xl:w-96).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ locale: "es", t: (_k: string, fallback?: string) => fallback ?? _k }),
}));
vi.mock("@/shared/hooks/useFeatures", () => ({
  useFeatures: () => ({ filterDockModules: <T,>(modules: T[]) => modules }),
}));
vi.mock("./DockTelemetryTile", () => ({ LufsTile: () => null, MotorTile: () => null, ProgressTile: () => null }));

import ModuleDock from "./ModuleDock";

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
});
afterEach(cleanup);

const dock = (rightPanelOpen: boolean) =>
  render(
    <ModuleDock
      activeTab="analysis"
      onSelect={vi.fn()}
      processingProgress={0}
      lufs={{ value: null, source: null }}
      rightPanelOpen={rightPanelOpen}
    />,
  );

describe("ModuleDock layout", () => {
  it("spans the area left of the open side panel", () => {
    dock(true);
    const nav = screen.getByRole("navigation");
    expect(nav.className).toMatch(/(^| )left-0( |$)/);
    // Phones have no side panel: the dock keeps the full width there.
    expect(nav.className).toMatch(/(^| )right-0( |$)/);
    expect(nav.className).toMatch(/(^| )md:right-80( |$)/);
    expect(nav.className).toMatch(/(^| )2xl:right-96( |$)/);
    expect(nav.className).not.toMatch(/left-1\/2/);
  });

  it("spans the whole width with the panel closed", () => {
    dock(false);
    const nav = screen.getByRole("navigation");
    expect(nav.className).toMatch(/(^| )right-0( |$)/);
  });
});
