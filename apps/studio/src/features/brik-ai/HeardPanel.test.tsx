/** Bloque 5C C1: "Lo que escuché" comes first, with "Es correcto" and "Corregir". */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, params?: Record<string, unknown> | string) =>
      params && typeof params === "object" ? `${key} ${JSON.stringify(params)}` : key,
  }),
}));

import HeardPanel from "./HeardPanel";
import { brikRecommendation } from "./testFixtures";
import type { BrikRecommendationInput } from "./api";

afterEach(cleanup);

function input(overrides: Partial<BrikRecommendationInput> = {}): BrikRecommendationInput {
  return {
    ...brikRecommendation().input,
    genre: "pop",
    genre_confidence: 0.82,
    detected_genre: "pop",
    tempo_bpm: 96.4,
    mix_state: "mixed",
    mix_state_source: "detected",
    detected_mix_state: "mixed",
    key_tonic: "A",
    key_mode: "minor",
    key_confidence: 0.8,
    recording_quality: "good",
    recording_issues: [],
    instruments: ["drums", "bass", "vocals"],
    ...overrides,
  };
}

function renderPanel(props: Partial<Parameters<typeof HeardPanel>[0]> = {}) {
  const h = { onConfirm: vi.fn(), onCorrect: vi.fn() };
  render(<HeardPanel input={input()} confirmed={false} editable {...h} {...props} />);
  return h;
}

describe("HeardPanel", () => {
  it("lists what was analysed: genre with confidence, BPM, key, instruments, quality, state", () => {
    renderPanel();
    const facts = screen.getByTestId("brik-heard");

    expect(within(facts).getByText(/brik\.genres\.pop/)).toBeTruthy();
    expect(facts.textContent).toContain("82");
    expect(facts.textContent).toContain("96");
    expect(facts.textContent).toContain("brik.heard.keyValue");
    expect(facts.textContent).toContain("brik.instruments.vocals");
    expect(facts.textContent).toContain("brik.heard.qualityGood");
    expect(facts.textContent).toContain("brik.mixState.mixed");
  });

  it("says when the key is not clear and the instruments are not known yet", () => {
    renderPanel({ input: input({ key_tonic: null, key_mode: null, instruments: [] }) });

    expect(screen.getByText("brik.heard.keyUnknown")).toBeTruthy();
    expect(screen.getByText("brik.heard.instrumentsAfterSplit")).toBeTruthy();
  });

  it("names a limited recording with its reasons", () => {
    renderPanel({ input: input({ recording_quality: "limited", recording_issues: ["faltan los agudos desde unos 8 kHz"] }) });

    expect(screen.getByTestId("brik-heard").textContent).toContain("faltan los agudos desde unos 8 kHz");
  });

  it("Es correcto confirms", () => {
    const h = renderPanel();

    fireEvent.click(screen.getByText("brik.heard.correct"));

    expect(h.onConfirm).toHaveBeenCalledOnce();
  });

  it("Corregir lets the user change the genre and mark it unmixed, then recalculates confirmed", () => {
    const h = renderPanel();

    fireEvent.click(screen.getByText("brik.heard.fix"));
    fireEvent.change(screen.getByLabelText("brik.genreLabel"), { target: { value: "reggaeton" } });
    fireEvent.click(screen.getByLabelText("brik.mixState.unmixed"));
    fireEvent.click(screen.getByText("brik.heard.recalculate"));

    expect(h.onCorrect).toHaveBeenCalledWith({ genre: "reggaeton", mix_state: "unmixed", confirmed: true });
  });

  it("Corregir can mark it already mastered and keep the detected genre", () => {
    const h = renderPanel();

    fireEvent.click(screen.getByText("brik.heard.fix"));
    fireEvent.click(screen.getByLabelText("brik.mixState.mastered"));
    fireEvent.click(screen.getByText("brik.heard.recalculate"));

    expect(h.onCorrect).toHaveBeenCalledWith({ genre: "auto", mix_state: "mastered", confirmed: true });
  });

  it("once confirmed, it stays as a summary without the confirm button", () => {
    renderPanel({ confirmed: true });

    expect(screen.queryByText("brik.heard.correct")).toBeNull();
    expect(screen.getByText("brik.heard.confirmed")).toBeTruthy();
    expect(screen.getByText("brik.heard.fix")).toBeTruthy();
  });

  it("nothing can be changed while a plan runs", () => {
    renderPanel({ editable: false });

    expect(screen.queryByText("brik.heard.correct")).toBeNull();
    expect(screen.queryByText("brik.heard.fix")).toBeNull();
  });
});
