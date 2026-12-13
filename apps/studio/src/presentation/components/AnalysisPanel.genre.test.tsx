/**
 * The user edits the track's genre (owner, 2026-12-12: "EDITARLO y ya"). The
 * detector can call an electronic track reggaeton, so on a project the genre
 * row is a picker; a guest's demo still only shows the detected genre.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, a?: unknown) => {
      if (!a || typeof a !== "object") return typeof a === "string" ? a : key;
      return `${key}:${Object.values(a as Record<string, unknown>).join(",")}`;
    },
  }),
}));

import AnalysisPanel from "./AnalysisPanel";

const base = {
  integrated_lufs: -9,
  true_peak_db: -1,
  crest_factor_db: 8,
  dynamic_range_db: 6,
  duration_seconds: 200,
  sample_rate: 44100,
  tempo_bpm: 96,
  detected_genre: "reggaeton",
  genre_confidence: 0.85,
};

beforeEach(() => {
  // AnalysisPanel animates its values with GSAP, which reads prefers-reduced-motion.
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
});
afterEach(cleanup);

describe("AnalysisPanel genre row", () => {
  it("without a handler (guest) only shows the detected genre", () => {
    render(<AnalysisPanel analysis={base as never} />);

    expect(screen.queryByLabelText("analysis.genreEdit")).toBeNull();
    expect(screen.getByText("reggaeton")).toBeTruthy();
  });

  it("offers the detector's guess as auto and keeps the genre the user picks", async () => {
    const onGenreChange = vi.fn(async () => undefined);
    render(<AnalysisPanel analysis={base as never} onGenreChange={onGenreChange} />);

    const picker = screen.getByLabelText("analysis.genreEdit") as HTMLSelectElement;
    expect(picker.value).toBe("auto");
    expect(picker.options[0].textContent).toBe("brik.genreAuto:brik.genres.reggaeton");

    fireEvent.change(picker, { target: { value: "electronic" } });

    await waitFor(() => expect(onGenreChange).toHaveBeenCalledWith("electronic"));
  });

  it("shows the user's genre selected and still names the detector's guess", () => {
    const chosen = {
      ...base,
      detected_genre: "electronic",
      genre_confidence: 1,
      genre_source: "user",
      auto_genre: "reggaeton",
      auto_genre_confidence: 0.85,
    };
    render(<AnalysisPanel analysis={chosen as never} onGenreChange={vi.fn(async () => undefined)} />);

    const picker = screen.getByLabelText("analysis.genreEdit") as HTMLSelectElement;
    expect(picker.value).toBe("electronic");
    expect(picker.options[0].textContent).toBe("brik.genreAuto:brik.genres.reggaeton");
  });

  it("says the save failed when the genre cannot be kept", async () => {
    const onGenreChange = vi.fn(async () => {
      throw new Error("network");
    });
    render(<AnalysisPanel analysis={base as never} onGenreChange={onGenreChange} />);

    fireEvent.change(screen.getByLabelText("analysis.genreEdit"), { target: { value: "rock" } });

    expect((await screen.findByRole("alert")).textContent).toBe("analysis.genreSaveError");
  });
});
