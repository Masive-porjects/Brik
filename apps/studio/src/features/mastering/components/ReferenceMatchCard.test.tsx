import { describe, it, expect, vi, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { MasteringReport } from "@/adapters/api/client";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, vars?: Record<string, string>) => `${key} ${JSON.stringify(vars ?? {})}`,
  }),
}));

import { ReferenceMatchCard, ReferenceMatchPanel, StereoGuardNote } from "./ReferenceMatchCard";

const REPORT: MasteringReport = {
  input_sr: 44100,
  output_sr: 44100,
  output_bit_depth: 24,
  lufs_i: -9.2,
  true_peak_dbtp: -1,
  lra: 6,
  crest_factor_db: 9,
  target_lufs: -9.2,
  warnings: [],
};

const base = {
  referenceFilename: null as string | null,
  enabled: false,
  uploading: false,
  error: null as string | null,
  disabled: false,
  report: null as MasteringReport | null,
  onFileSelected: vi.fn(),
  onToggle: vi.fn(),
};

describe("ReferenceMatchCard (master-quality-pass S5)", () => {
  afterEach(() => cleanup());

  it("asks for a reference and keeps the match switch off without one", () => {
    render(<ReferenceMatchCard {...base} />);
    expect(screen.getByTestId("reference-match").textContent).toContain("mastering.referenceEmpty");
    const toggle = screen.getByRole("switch");
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    expect((toggle as HTMLButtonElement).disabled).toBe(true);
  });

  it("names the uploaded reference and turns the match on", () => {
    const onToggle = vi.fn();
    render(<ReferenceMatchCard {...base} referenceFilename="hit.wav" onToggle={onToggle} />);
    expect(screen.getByTestId("reference-match").textContent).toContain("hit.wav");
    fireEvent.click(screen.getByRole("switch"));
    expect(onToggle).toHaveBeenCalledWith(true);
  });

  it("hands the chosen file over", () => {
    const onFileSelected = vi.fn();
    render(<ReferenceMatchCard {...base} onFileSelected={onFileSelected} />);
    const file = new File(["x"], "ref.mp3", { type: "audio/mpeg" });
    fireEvent.change(screen.getByTestId("reference-file-input"), { target: { files: [file] } });
    expect(onFileSelected).toHaveBeenCalledWith(file);
  });

  it("says what the last master matched", () => {
    render(
      <ReferenceMatchCard
        {...base}
        referenceFilename="hit.wav"
        enabled
        report={{
          ...REPORT,
          reference_match: {
            band_gains_db: { "10000": 2.5, "60": -1.2 },
            reference_lufs: -9.2,
            reference_correlation: 0.8,
            tonal_stages_replaced: [],
          },
        }}
      />,
    );
    const text = screen.getByTestId("reference-match").textContent ?? "";
    expect(text).toContain("mastering.referenceMatched");
    expect(text).toContain('"bands":"2"');
  });

  it("shows the upload error", () => {
    render(<ReferenceMatchCard {...base} error="boom" />);
    expect(screen.getByRole("alert").textContent).toContain("boom");
  });
});

describe("ReferenceMatchPanel", () => {
  afterEach(() => cleanup());

  it("uploads through the studio backend and reports the stored filename", async () => {
    const upload = vi.fn().mockResolvedValue("stored.wav");
    const onUploaded = vi.fn();
    render(
      <ReferenceMatchPanel
        upload={upload}
        referenceFilename={null}
        enabled={false}
        disabled={false}
        report={null}
        onToggle={vi.fn()}
        onUploaded={onUploaded}
      />,
    );
    const file = new File(["x"], "ref.wav", { type: "audio/wav" });
    fireEvent.change(screen.getByTestId("reference-file-input"), { target: { files: [file] } });
    await waitFor(() => expect(onUploaded).toHaveBeenCalledWith("stored.wav"));
    expect(upload).toHaveBeenCalledWith(file);
  });

  it("shows a retry message when the upload fails", async () => {
    const upload = vi.fn().mockRejectedValue(new Error("network"));
    render(
      <ReferenceMatchPanel
        upload={upload}
        referenceFilename={null}
        enabled={false}
        disabled={false}
        report={null}
        onToggle={vi.fn()}
        onUploaded={vi.fn()}
      />,
    );
    fireEvent.change(screen.getByTestId("reference-file-input"), {
      target: { files: [new File(["x"], "ref.wav")] },
    });
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("mastering.referenceUploadError"),
    );
  });
});

describe("StereoGuardNote (master-quality-pass S1)", () => {
  afterEach(() => cleanup());

  it("says the side was trimmed to keep the image", () => {
    render(
      <StereoGuardNote
        report={{
          ...REPORT,
          stereo_guard: {
            input_correlation: 0.86,
            correlation_before_guard: 0.17,
            output_correlation: 0.71,
            side_trim_db: -6.2,
            reverb_side_trim_db: -4.8,
          },
        }}
      />,
    );
    const text = screen.getByTestId("stereo-guard").textContent ?? "";
    expect(text).toContain("mastering.stereoGuardNote");
    expect(text).toMatch(/0[.,]71/);
  });

  it("shows nothing when the guard did not act", () => {
    render(<StereoGuardNote report={REPORT} />);
    expect(screen.queryByTestId("stereo-guard")).toBeNull();
  });
});
