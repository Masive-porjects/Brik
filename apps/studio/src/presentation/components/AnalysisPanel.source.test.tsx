/**
 * Bloque 4B U2: the "Resultado del Master" card measures the master; the LUFS,
 * True Peak and Crest bars measured the uploaded original even while the user
 * listened to the master (Vintage: card −12.0 / −1.6, bars −13.9 / −2.6).
 * Now the bars follow the Player (master while the master plays) and each
 * block says which audio it measures.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, a?: unknown, b?: string) => {
      const fallback = typeof a === "string" ? a : (b ?? key);
      if (!a || typeof a !== "object") return fallback;
      return Object.entries(a as Record<string, unknown>).reduce(
        (acc, [k, v]) => acc.replaceAll(`{${k}}`, String(v)),
        fallback,
      );
    },
  }),
}));

import AnalysisPanel from "./AnalysisPanel";
import { usePlaybackSourceStore } from "@/features/audio/store/playbackSourceStore";

const analysis = {
  integrated_lufs: -13.9,
  true_peak_db: -2.6,
  crest_factor_db: 14.2,
  dynamic_range_db: 8,
  duration_seconds: 30,
  sample_rate: 44100,
  tempo_bpm: 91,
  detected_genre: "hiphop",
  genre_confidence: 0.8,
} as never;
const masterResult = { integrated_lufs: -12.0, true_peak_db: -1.6, crest_factor_db: 12.7 } as never;

function meterValues(): string {
  return screen.getByTestId("analysis-meters").textContent ?? "";
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  usePlaybackSourceStore.setState({ source: "original" });
});
afterEach(cleanup);

describe("AnalysisPanel measures the audio being played", () => {
  it("shows the original's measurements, labelled, while the original plays", () => {
    render(<AnalysisPanel analysis={analysis} masterResult={masterResult} presetId="cinta" />);
    expect(screen.getByText("Medidas del original")).toBeTruthy();
    expect(meterValues()).toMatch(/-13\.9/);
    expect(meterValues()).toMatch(/-2\.6/);
    expect(meterValues()).toMatch(/14\.2/);
  });

  it("switches the bars to the master while the master plays", () => {
    render(<AnalysisPanel analysis={analysis} masterResult={masterResult} presetId="cinta" />);
    act(() => usePlaybackSourceStore.getState().setSource("mastered"));
    expect(screen.getByText("Medidas del master · Vintage")).toBeTruthy();
    expect(meterValues()).toMatch(/-12\.0/);
    expect(meterValues()).toMatch(/-1\.6/);
    expect(meterValues()).toMatch(/12\.7/);
    expect(meterValues()).not.toMatch(/-13\.9/);
  });

  it("keeps the original's bars when there is no master yet", () => {
    usePlaybackSourceStore.setState({ source: "mastered" });
    render(<AnalysisPanel analysis={analysis} masterResult={null} presetId="cinta" />);
    expect(screen.getByText("Medidas del original")).toBeTruthy();
    expect(meterValues()).toMatch(/-13\.9/);
  });

  it("the master result card says it measures the master", () => {
    render(<AnalysisPanel analysis={analysis} masterResult={masterResult} presetId="cinta" />);
    expect(screen.getByText("Medido en el master vs objetivo de Vintage")).toBeTruthy();
  });
});
