import { describe, it, expect, vi, afterEach } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import type { MasteringReport } from "@/adapters/api/client";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, vars?: Record<string, string>) => `${key} ${JSON.stringify(vars ?? {})}`,
  }),
}));

import { LoudnessShortfallNote } from "./LoudnessShortfallNote";

const REPORT: MasteringReport = {
  input_sr: 44100,
  output_sr: 44100,
  output_bit_depth: 24,
  lufs_i: -16.6,
  true_peak_dbtp: -1,
  lra: 6,
  crest_factor_db: 12,
  target_lufs: -14,
  warnings: [],
};

describe("LoudnessShortfallNote (IA5)", () => {
  afterEach(() => cleanup());

  it("says the master stayed under target to keep the dynamics", () => {
    render(
      <LoudnessShortfallNote
        report={{
          ...REPORT,
          loudness_shortfall: { target_lufs: -14, reached_lufs: -16.6, gain_needed_db: 8.6, gain_applied_db: 6, reason: "gain_capped" },
        }}
      />,
    );

    const note = screen.getByTestId("loudness-shortfall").textContent ?? "";
    expect(note).toContain("mastering.shortfallCapped");
    expect(note).toMatch(/[−-]16[.,]6/);
    expect(note).toMatch(/[−-]14[.,]0/);
  });

  it("shows nothing when the master reached its target", () => {
    render(<LoudnessShortfallNote report={REPORT} />);
    expect(screen.queryByTestId("loudness-shortfall")).toBeNull();
  });
});
