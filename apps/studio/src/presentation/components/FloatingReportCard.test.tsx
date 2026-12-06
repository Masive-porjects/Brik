/**
 * Bloque 4B U2: the bottom-left pill printed the preset's TARGET loudness
 * ("−12.0 LUFS" for Vintage) as if it were measured. It now prints the
 * master's measured loudness and says it is the master's.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import es from "@/i18n/locales/es.json";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string) =>
      key.split(".").reduce<unknown>((node, k) => (node as Record<string, unknown>)?.[k], es) ?? key,
  }),
}));
vi.mock("@/components/MasteringReportCard", () => ({ default: () => null }));

import FloatingReportCard from "./FloatingReportCard";

afterEach(cleanup);

const report = {
  lufs_i: -11.7,
  target_lufs: -12,
  true_peak_dbtp: -1.56,
  crest_factor_db: 12.7,
  lra: 5,
  output_sr: 44100,
  output_bit_depth: 24,
} as never;

describe("FloatingReportCard", () => {
  it("shows the master's measured loudness, labelled as the master", () => {
    render(<FloatingReportCard report={report} mode="master" platform={null} />);
    const pill = screen.getByRole("button", { name: "Ver reporte completo" });
    expect(pill.textContent).toBe("Master · -11.7 LUFS · -1.56 dBTP · 44.1k · 24-bit");
  });
});
