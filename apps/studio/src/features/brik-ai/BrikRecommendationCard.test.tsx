/**
 * "Brik IA recomienda" card (Bloque 5, R3): the proposal with its reasons and
 * the three choices; nothing is offered to run while a run is going on.
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, params?: Record<string, unknown> | string) =>
      params && typeof params === "object" ? `${key} ${Object.values(params).join(" ")}` : key,
  }),
}));

import BrikRecommendationCard from "./BrikRecommendationCard";
import { brikRecord, brikRecommendation, MIX_ROUTE } from "./testFixtures";
import type { BrikPhase } from "./useBrikRecommendation";
import type { BrikRecommendationRecord } from "./api";

function renderCard(record: BrikRecommendationRecord | null, phase: BrikPhase = "ready", error: string | null = null) {
  const handlers = {
    onApprove: vi.fn(),
    onAdjust: vi.fn(),
    onDiscard: vi.fn(),
    onRefresh: vi.fn(),
    onCompare: vi.fn(),
    onClose: vi.fn(),
    onMasterAnyway: vi.fn(),
    onGenreChange: vi.fn(),
  };
  render(
    <BrikRecommendationCard record={record} phase={phase} progress={40} error={error} {...handlers} />,
  );
  return handlers;
}

describe("BrikRecommendationCard", () => {
  afterEach(() => cleanup());

  it("shows the proposal, its reasons and the three choices", () => {
    const h = renderCard(brikRecord());

    expect(screen.getByTestId("brik-summary").textContent).toContain("hip hop");
    expect(screen.getByText("Elegimos Épico porque tu pista suena a hip hop.")).toBeTruthy();
    expect(screen.getByText("Subimos 1,5 dB los agudos porque faltan.")).toBeTruthy();

    fireEvent.click(screen.getByText("brik.approve"));
    fireEvent.click(screen.getByText("brik.adjust"));
    fireEvent.click(screen.getByText("brik.discard"));
    expect(h.onApprove).toHaveBeenCalledTimes(1);
    expect(h.onAdjust).toHaveBeenCalledTimes(1);
    expect(h.onDiscard).toHaveBeenCalledTimes(1);
  });

  it("shows the mix section with its stem trims on a mix proposal", () => {
    renderCard(brikRecord({ recommendation: brikRecommendation(MIX_ROUTE) }));

    expect(screen.getByText("brik.mixTitle")).toBeTruthy();
    expect(screen.getByText("Subimos 1,5 dB el bajo porque faltan graves.")).toBeTruthy();
  });

  it("shows warnings", () => {
    renderCard(
      brikRecord({
        recommendation: brikRecommendation({
          warnings: [{ code: "peaks_over_zero", message: "Hay picos por encima de 0 dBTP." }],
        }),
      }),
    );

    expect(screen.getByText("Hay picos por encima de 0 dBTP.")).toBeTruthy();
  });

  it("offers nothing to run while running, and shows the progress", () => {
    renderCard(brikRecord({ decision: "approved" }), "mixing");

    expect(screen.getByTestId("brik-progress").textContent).toContain("brik.phaseMixing 40");
    expect(screen.queryByText("brik.approve")).toBeNull();
    expect(screen.queryByText("brik.discard")).toBeNull();
  });

  it("shows the result and Comparar once the master is done", () => {
    const h = renderCard(
      brikRecord({
        decision: "approved",
        result: {
          preset_id: "cinematico",
          source: "original",
          integrated_lufs: -12.1,
          true_peak_db: -1.2,
          completed_at: "2026-12-06T12:00:00Z",
        },
      }),
      "done",
    );

    expect(screen.getByTestId("brik-result")).toBeTruthy();
    expect(screen.getByTestId("brik-decision").textContent).toContain("brik.decision.approved");
    expect(screen.queryByText("brik.approve")).toBeNull();
    fireEvent.click(screen.getByText("brik.compare"));
    expect(h.onCompare).toHaveBeenCalledTimes(1);
  });

  it("lets a failed approval be tried again", () => {
    const h = renderCard(brikRecord({ decision: "approved" }), "error", "boom");

    expect(screen.getByText("brik.error")).toBeTruthy();
    fireEvent.click(screen.getByText("brik.approve"));
    expect(h.onApprove).toHaveBeenCalledTimes(1);
  });

  it("offers a new proposal after a discard", () => {
    const h = renderCard(brikRecord({ decision: "discarded" }));

    expect(screen.queryByText("brik.approve")).toBeNull();
    fireEvent.click(screen.getByText("brik.refresh"));
    expect(h.onRefresh).toHaveBeenCalledTimes(1);
  });

  describe("Bloque 5B", () => {
    const mixRec = () =>
      brikRecord({
        recommendation: brikRecommendation({
          ...MIX_ROUTE,
          mix_reason: "Esta pista necesita mezcla antes del master: tiene la dinámica de una toma sin mezclar.",
        }),
      });

    it("IA1: a mix route leads with the mix, its measured reason and the three-step plan", () => {
      renderCard(mixRec());

      expect(screen.getByText("brik.mixFirstTitle")).toBeTruthy();
      expect(screen.getByText(/tiene la dinámica de una toma sin mezclar/)).toBeTruthy();
      const steps = screen.getAllByTestId("brik-step");
      expect(steps.map((s) => s.getAttribute("data-step"))).toEqual(["split", "mix", "master"]);
    });

    it("IA1: the plan shows where the run is", () => {
      renderCard(mixRec(), "mixing");

      const state = screen.getAllByTestId("brik-step").map((s) => s.getAttribute("data-state"));
      expect(state).toEqual(["done", "active", "pending"]);
    });

    it("IA1: Masterizar igual is secondary, warns, and masters without the mix", () => {
      const h = renderCard(mixRec());

      expect(screen.getByText("brik.masterAnywayWarning")).toBeTruthy();
      fireEvent.click(screen.getByText("brik.masterAnyway"));
      expect(h.onMasterAnyway).toHaveBeenCalledTimes(1);
      expect(h.onApprove).not.toHaveBeenCalled();
    });

    it("IA1: a master-only route shows no mix plan and no Masterizar igual", () => {
      renderCard(brikRecord());

      expect(screen.queryByText("brik.mixFirstTitle")).toBeNull();
      expect(screen.queryByText("brik.masterAnyway")).toBeNull();
    });

    it("IA3: the genre picker recalculates the proposal", () => {
      const h = renderCard(brikRecord());

      fireEvent.change(screen.getByLabelText("brik.genreLabel"), { target: { value: "jazz" } });

      expect(h.onGenreChange).toHaveBeenCalledWith("jazz");
    });

    it("IA3: an unsure genre is not shown as chosen", () => {
      const rec = brikRecommendation();
      renderCard(brikRecord({ recommendation: { ...rec, input: { ...rec.input, genre: "jazz", genre_confident: false } } }));

      expect((screen.getByLabelText("brik.genreLabel") as HTMLSelectElement).value).toBe("auto");
    });

    it("review M1: a picked genre can go back to automatic", () => {
      const rec = brikRecommendation();
      const h = renderCard(
        brikRecord({ recommendation: { ...rec, input: { ...rec.input, genre: "jazz", genre_source: "user" } } }),
      );
      const select = screen.getByLabelText("brik.genreLabel") as HTMLSelectElement;
      expect(select.value).toBe("jazz");

      fireEvent.change(select, { target: { value: "auto" } });

      expect(h.onGenreChange).toHaveBeenCalledWith("auto");
    });

    it("review M3: no second genre while a proposal is being recalculated", () => {
      renderCard(brikRecord(), "loading");

      expect((screen.getByLabelText("brik.genreLabel") as HTMLSelectElement).disabled).toBe(true);
    });
  });
});
