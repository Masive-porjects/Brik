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

function renderCard(
  record: BrikRecommendationRecord | null,
  phase: BrikPhase = "ready",
  error: string | null = null,
  targetOptions = false,
) {
  const handlers = {
    onApprove: vi.fn(),
    onAdjust: vi.fn(),
    onDiscard: vi.fn(),
    onRefresh: vi.fn(),
    onCompare: vi.fn(),
    onClose: vi.fn(),
    onMasterAnyway: vi.fn(),
    onCorrect: vi.fn(),
    onConfirmHeard: vi.fn(),
    onUndo: vi.fn(),
    onDownload: vi.fn(),
  };
  render(
    <BrikRecommendationCard
      record={record}
      phase={phase}
      progress={40}
      error={error}
      targetOptions={targetOptions}
      {...handlers}
    />,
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
          mix_reason: "Lo que medimos: tiene la dinámica de una toma sin mezclar.",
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

    it("5C C1: Corregir recalculates for the genre the user picks", () => {
      const h = renderCard(brikRecord());

      fireEvent.click(screen.getByText("brik.heard.fix"));
      fireEvent.change(screen.getByLabelText("brik.genreLabel"), { target: { value: "jazz" } });
      fireEvent.click(screen.getByText("brik.heard.recalculate"));

      expect(h.onCorrect).toHaveBeenCalledWith({ genre: "jazz", mix_state: "auto", confirmed: true });
    });

    it("IA3: an unsure genre is not shown as chosen", () => {
      const rec = brikRecommendation();
      renderCard(brikRecord({ recommendation: { ...rec, input: { ...rec.input, genre: "jazz", genre_confident: false } } }));

      fireEvent.click(screen.getByText("brik.heard.fix"));
      expect((screen.getByLabelText("brik.genreLabel") as HTMLSelectElement).value).toBe("auto");
    });

    it("review M1: a picked genre can go back to automatic", () => {
      const rec = brikRecommendation();
      const h = renderCard(
        brikRecord({ recommendation: { ...rec, input: { ...rec.input, genre: "jazz", genre_source: "user" } } }),
      );
      fireEvent.click(screen.getByText("brik.heard.fix"));
      const select = screen.getByLabelText("brik.genreLabel") as HTMLSelectElement;
      expect(select.value).toBe("jazz");

      fireEvent.change(select, { target: { value: "auto" } });
      fireEvent.click(screen.getByText("brik.heard.recalculate"));

      expect(h.onCorrect).toHaveBeenCalledWith({ genre: "auto", mix_state: "auto", confirmed: true });
    });

    it("review M3: nothing can be corrected while a proposal is being recalculated", () => {
      renderCard(brikRecord(), "loading");

      expect(screen.queryByText("brik.heard.fix")).toBeNull();
    });
  });

  describe("Bloque 5C C2: pasos visibles y Deshacer", () => {
    const RESULT = {
      preset_id: "cinematico" as const,
      source: "original" as const,
      integrated_lufs: -12,
      true_peak_db: -1,
      completed_at: "2026-12-06T12:00:00Z",
    };

    it("a master-only plan shows its step while it runs", () => {
      renderCard(brikRecord({ decision: "approved" }), "mastering");

      const steps = screen.getAllByTestId("brik-step");
      expect(steps.map((s) => s.getAttribute("data-step"))).toEqual(["master"]);
      expect(steps[0].getAttribute("data-state")).toBe("active");
    });

    it("the steps stay, done, after the plan finished", () => {
      renderCard(brikRecord({ decision: "approved", result: RESULT }), "done");

      expect(screen.getAllByTestId("brik-step").every((s) => s.getAttribute("data-state") === "done")).toBe(true);
    });

    it("Deshacer is offered once the plan finished", () => {
      const h = renderCard(brikRecord({ decision: "approved", result: RESULT }), "done");

      fireEvent.click(screen.getByText("brik.undo"));

      expect(h.onUndo).toHaveBeenCalledOnce();
    });

    it("an undone plan says so and offers nothing to undo", () => {
      renderCard(brikRecord({ decision: "approved", result: RESULT, undone_at: "2026-12-06T13:00:00Z" }), "done");

      expect(screen.getByTestId("brik-undone")).toBeTruthy();
      expect(screen.queryByText("brik.undo")).toBeNull();
      expect(screen.queryByText("brik.compare")).toBeNull();
    });

    it("Masterizar igual shows its one step once, not twice", () => {
      const props = { record: brikRecord({ decision: "approved", recommendation: brikRecommendation(MIX_ROUTE) }) };
      render(
        <BrikRecommendationCard
          {...props}
          phase="mastering"
          progress={0}
          error={null}
          mixSkipped
          onApprove={vi.fn()}
          onAdjust={vi.fn()}
          onDiscard={vi.fn()}
          onRefresh={vi.fn()}
          onCompare={vi.fn()}
          onClose={vi.fn()}
        />,
      );

      expect(screen.getAllByTestId("brik-step").map((s) => s.getAttribute("data-step"))).toEqual(["master"]);
    });

    it("nothing to undo while it runs or before it ran", () => {
      renderCard(brikRecord({ decision: "approved" }), "mastering");
      expect(screen.queryByText("brik.undo")).toBeNull();
    });
  });

  describe("Bloque 5C C3/C4: cambios y siguiente paso", () => {
    const RESULT = {
      preset_id: "cinematico" as const,
      source: "original" as const,
      integrated_lufs: -12.1,
      true_peak_db: -1.2,
      completed_at: "2026-12-06T12:00:00Z",
    };

    it("lists the concrete changes on the master once the plan finished", () => {
      renderCard(brikRecord({ decision: "approved", result: RESULT }), "done");

      const list = screen.getByTestId("brik-changes");
      expect(list.textContent).toContain("brik.changes.master.loudness");
      expect(list.textContent).toContain("brik.changes.master.ceiling");
    });

    it("shows ONE next step with one button, and runs nothing by itself", () => {
      const h = renderCard(brikRecord({ decision: "approved", result: RESULT }), "done");

      const next = screen.getAllByTestId("brik-next-step");
      expect(next).toHaveLength(1);
      expect(next[0].textContent).toContain("brik.next.download");
      expect(h.onDownload).not.toHaveBeenCalled();

      fireEvent.click(screen.getByText("brik.next.downloadAction"));
      expect(h.onDownload).toHaveBeenCalledOnce();
    });

    it("tells a user who may not download that the download is for admins", () => {
      const h = renderCard(brikRecord({ decision: "approved", result: RESULT }), "done");
      cleanup();
      render(
        <BrikRecommendationCard
          record={brikRecord({ decision: "approved", result: RESULT })}
          phase="done"
          progress={40}
          error={null}
          {...h}
          onDownload={undefined}
        />,
      );

      expect(screen.getByTestId("brik-download-locked").textContent).toBe(
        "preview.full.downloadAdminOnly",
      );
      expect(screen.queryByText("brik.next.downloadAction")).toBeNull();
    });

    it("shows each engineer decision of the mix with its reason (Bloque 6 Q2)", () => {
      const mixAnalysis = {
        engineer_decisions: [
          { stem: "bass", action: "sidechain", amount_db: -3, reason: "El bajo baja con cada golpe del bombo." },
          { stem: "mix", action: "gain_staging", amount_db: 4.3, reason: "Ajusté el volumen de la mezcla." },
        ],
      };
      render(
        <BrikRecommendationCard
          record={brikRecord({
            recommendation: brikRecommendation(MIX_ROUTE),
            decision: "approved",
            result: { ...RESULT, source: "mix" },
          })}
          phase="done"
          progress={100}
          error={null}
          mixAnalysis={mixAnalysis}
          onApprove={vi.fn()}
          onAdjust={vi.fn()}
          onDiscard={vi.fn()}
          onRefresh={vi.fn()}
          onCompare={vi.fn()}
          onClose={vi.fn()}
        />,
      );

      const list = screen.getByTestId("brik-changes");
      expect(list.textContent).toContain("brik.changes.track.engineer brik.instruments.bass El bajo baja con cada golpe del bombo.");
      expect(list.textContent).toContain("brik.changes.track.engineer brik.instruments.mix Ajusté el volumen de la mezcla.");
    });

    it("neither changes nor a next step before the plan finished or after Deshacer", () => {
      renderCard(brikRecord({ decision: "approved" }), "mastering");
      expect(screen.queryByTestId("brik-changes")).toBeNull();
      expect(screen.queryByTestId("brik-next-step")).toBeNull();
      cleanup();

      renderCard(brikRecord({ decision: "approved", result: RESULT, undone_at: "2026-12-06T13:00:00Z" }), "done");
      expect(screen.queryByTestId("brik-changes")).toBeNull();
      expect(screen.queryByTestId("brik-next-step")).toBeNull();
    });
  });

  describe("Bloque 5C C1: Lo que escuché", () => {
    it("comes first: the proposal and its choices wait for the user to confirm", () => {
      const h = renderCard(brikRecord({ heard_confirmed_at: null }));

      expect(screen.getByTestId("brik-heard")).toBeTruthy();
      expect(screen.getByTestId("brik-heard-hint")).toBeTruthy();
      expect(screen.queryByTestId("brik-summary")).toBeNull();
      expect(screen.queryByText("brik.approve")).toBeNull();

      fireEvent.click(screen.getByText("brik.heard.correct"));
      expect(h.onConfirmHeard).toHaveBeenCalledOnce();
    });

    it("once confirmed, the proposal and its choices show", () => {
      renderCard(brikRecord());

      expect(screen.getByTestId("brik-summary")).toBeTruthy();
      expect(screen.getByText("brik.approve")).toBeTruthy();
      expect(screen.getByText("brik.heard.confirmed")).toBeTruthy();
    });

    it("an older decided proposal without the field is not blocked", () => {
      renderCard(brikRecord({ heard_confirmed_at: undefined, decision: "approved" }), "done");

      expect(screen.getByTestId("brik-summary")).toBeTruthy();
    });
  });

  describe("destination and louder (Bloque 6 Q3, MASTER_GENRE_TARGETS)", () => {
    it("are hidden while the backend flag is off", () => {
      renderCard(brikRecord());
      expect(screen.queryByTestId("brik-destination")).toBeNull();
    });

    it("recalculate the proposal for another destination", () => {
      const h = renderCard(brikRecord(), "ready", null, true);

      fireEvent.click(screen.getByRole("button", { name: "brik.destination.club" }));

      expect(h.onCorrect).toHaveBeenCalledWith({ destination: "club", louder: false });
    });

    it("offer the louder option for an urban genre", () => {
      const h = renderCard(brikRecord(), "ready", null, true);

      fireEvent.click(screen.getByRole("checkbox", { name: "brik.destination.louder" }));

      expect(h.onCorrect).toHaveBeenCalledWith({ destination: "streaming", louder: true });
    });

    it("do not offer the louder option outside urban genres", () => {
      const jazz = brikRecommendation();
      jazz.input = { ...jazz.input, genre: "jazz" };
      renderCard(brikRecord({ recommendation: jazz }), "ready", null, true);

      expect(screen.getByTestId("brik-destination")).toBeTruthy();
      expect(screen.queryByRole("checkbox", { name: "brik.destination.louder" })).toBeNull();
    });
  });
});
