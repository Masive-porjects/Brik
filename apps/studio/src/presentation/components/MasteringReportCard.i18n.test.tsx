/**
 * The engine report card speaks the user's language: every label comes from
 * the locale files, none is hardcoded Spanish.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import en from "@/i18n/locales/en.json";

function lookup(key: string): string {
  const value = key.split(".").reduce<unknown>((node, part) => (node as Record<string, unknown>)?.[part], en);
  return typeof value === "string" ? value : key;
}

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "en",
    t: (key: string, params?: Record<string, string | number>) =>
      Object.entries(params ?? {}).reduce(
        (text, [name, val]) => text.replace(`{${name}}`, String(val)),
        lookup(key),
      ),
  }),
}));

import MasteringReportCard from "./MasteringReportCard";

afterEach(cleanup);

const report = {
  target_lufs: null,
  lufs_i: -14.2,
  true_peak_dbtp: -1.1,
  lra: 6.3,
  crest_factor_db: 9.8,
  input_sr: 44100,
  output_sr: 44100,
  output_bit_depth: 24,
  warnings: [],
};

describe("MasteringReportCard in English", () => {
  it("shows every label, the mode, the platform and the passthrough note in English", () => {
    const { container } = render(
      <MasteringReportCard report={report as never} mode="transparent" platform="custom" />,
    );
    expect(screen.getByText("Engine report")).toBeTruthy();
    expect(container.textContent).toContain("Transparent");
    expect(container.textContent).toContain("Custom");
    for (const label of ["Target LUFS", "Measured LUFS", "True peak", "Crest factor", "Sample rate", "Bit depth"]) {
      expect(screen.getByText(label)).toBeTruthy();
    }
    expect(container.textContent).toContain(
      "Passthrough: your audio came out as it went in (container change only, to 24-bit).",
    );
    expect(container.textContent).not.toMatch(/Reporte|Transparente|Personalizado|objetivo|contenedor/);
  });

  it("without a platform it says so in English", () => {
    const { container } = render(
      <MasteringReportCard report={report as never} mode="master" platform={null} />,
    );
    expect(container.textContent).toContain("Creative");
    expect(container.textContent).toContain("no platform");
  });
});
