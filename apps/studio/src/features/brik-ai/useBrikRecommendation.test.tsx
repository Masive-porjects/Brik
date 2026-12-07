/**
 * The proposal lifecycle (Bloque 5, R3/R4): nothing runs before approval;
 * approving runs the existing DSP endpoints in order and keeps the decision
 * and the result on the project.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

const api = vi.hoisted(() => ({
  latestBrikRecommendation: vi.fn(),
  createBrikRecommendation: vi.fn(),
  decideBrikRecommendation: vi.fn(),
  checkpointBrikRecommendation: vi.fn(),
  undoBrikRecommendation: vi.fn(),
}));
vi.mock("./api", () => api);

import { useBrikRecommendation, type BrikRecommendationDeps } from "./useBrikRecommendation";
import { brikRecord, brikRecommendation, MIX_ROUTE } from "./testFixtures";
import type { BrikRecommendationRecord } from "./api";

function studioMock(stems: string[] = []) {
  return {
    stems: vi.fn().mockResolvedValue(stems),
    splitStems: vi.fn().mockResolvedValue(undefined),
    submitMix: vi.fn().mockResolvedValue({ job_id: "mix-1" }),
    mixJobState: vi
      .fn()
      .mockResolvedValueOnce({ status: "processing", progress: 40 })
      .mockResolvedValueOnce({ status: "completed", progress: 100 }),
  };
}

function deps(overrides: Partial<BrikRecommendationDeps> = {}): BrikRecommendationDeps {
  return {
    projectId: "p-1",
    enabled: true,
    autoCreate: true,
    analysisReady: true,
    studio: studioMock() as never,
    runBrikMaster: vi.fn().mockResolvedValue({
      master_result: { integrated_lufs: -12.2, true_peak_db: -1.1 },
    }),
    onMixSettled: vi.fn(),
    onAdjust: vi.fn(),
    sleep: () => Promise.resolve(),
    ...overrides,
  };
}

/** The PATCH answers with the record changed as asked. */
function echoDecisions() {
  api.decideBrikRecommendation.mockImplementation(
    async (_pid: string, _id: string, body: Partial<BrikRecommendationRecord>) => ({
      ...brikRecord(),
      ...(body.decision ? { decision: body.decision } : {}),
      ...(body.result ? { decision: "approved", result: body.result } : {}),
    }),
  );
}

describe("useBrikRecommendation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    echoDecisions();
    api.checkpointBrikRecommendation.mockResolvedValue(undefined);
  });

  describe("Bloque 5C C2: Deshacer", () => {
    it("approve keeps a checkpoint before anything runs", async () => {
      const order: string[] = [];
      api.latestBrikRecommendation.mockResolvedValue(brikRecord());
      api.checkpointBrikRecommendation.mockImplementation(async () => void order.push("checkpoint"));
      const runBrikMaster = vi.fn().mockImplementation(async () => {
        order.push("master");
        return { master_result: { integrated_lufs: -12.2, true_peak_db: -1.1 } };
      });
      const { result } = renderHook(() => useBrikRecommendation(deps({ runBrikMaster })));
      await waitFor(() => expect(result.current.phase).toBe("ready"));

      await act(() => result.current.approve());

      expect(api.checkpointBrikRecommendation).toHaveBeenCalledWith("p-1", "rec-1");
      expect(order).toEqual(["checkpoint", "master"]);
    });

    it("without a checkpoint nothing runs: there would be no way back", async () => {
      api.latestBrikRecommendation.mockResolvedValue(brikRecord());
      api.checkpointBrikRecommendation.mockRejectedValue(new Error("no session"));
      const d = deps();
      const { result } = renderHook(() => useBrikRecommendation(d));
      await waitFor(() => expect(result.current.phase).toBe("ready"));

      await act(() => result.current.approve());

      expect(d.runBrikMaster).not.toHaveBeenCalled();
      expect(result.current.phase).toBe("error");
    });

    it("adjust also keeps a checkpoint before the parameters reach the studio", async () => {
      const order: string[] = [];
      api.latestBrikRecommendation.mockResolvedValue(brikRecord());
      api.checkpointBrikRecommendation.mockImplementation(async () => void order.push("checkpoint"));
      const onAdjust = vi.fn().mockImplementation(() => void order.push("adjust"));
      const { result } = renderHook(() => useBrikRecommendation(deps({ onAdjust })));
      await waitFor(() => expect(result.current.phase).toBe("ready"));

      await act(() => result.current.adjust());

      expect(order).toEqual(["checkpoint", "adjust"]);
    });

    it("adjust without a checkpoint applies nothing", async () => {
      api.latestBrikRecommendation.mockResolvedValue(brikRecord());
      api.checkpointBrikRecommendation.mockRejectedValue(new Error("no session"));
      const d = deps();
      const { result } = renderHook(() => useBrikRecommendation(d));
      await waitFor(() => expect(result.current.phase).toBe("ready"));

      await act(() => result.current.adjust());

      expect(d.onAdjust).not.toHaveBeenCalled();
      expect(result.current.error).toBe("no session");
    });

    it("undo restores the previous version in the studio and marks the proposal", async () => {
      const done = brikRecord({
        decision: "approved",
        result: { preset_id: "cinematico", source: "original", integrated_lufs: -12, true_peak_db: -1, completed_at: "x" },
      });
      api.latestBrikRecommendation.mockResolvedValue(done);
      api.undoBrikRecommendation.mockResolvedValue({
        record: { ...done, undone_at: "2026-12-06T13:00:00Z" },
        state: {
          project_id: "p-1", asset_id: "a", status: "completed", progress: 0, error: null,
          original_filename: "x.wav", has_original: true, has_master: true, has_mix: false,
          analysis: null, parameters: { compression_ratio: 2.5 }, master_result: { integrated_lufs: -15 },
          validation: null, mastering_report: null, mix_analysis: null, mix_status: "none", preset_masters: {},
        },
      });
      const onRestored = vi.fn();
      const { result } = renderHook(() => useBrikRecommendation(deps({ onRestored })));
      await waitFor(() => expect(result.current.phase).toBe("done"));

      await act(() => result.current.undo());

      expect(api.undoBrikRecommendation).toHaveBeenCalledWith("p-1", "rec-1");
      expect(result.current.record?.undone_at).toBe("2026-12-06T13:00:00Z");
      expect(onRestored).toHaveBeenCalledOnce();
      expect(onRestored.mock.calls[0][0].master_result).toEqual({ integrated_lufs: -15 });
    });
  });

  it("reopens the latest proposal without asking for a new one", async () => {
    api.latestBrikRecommendation.mockResolvedValue(brikRecord());
    const { result } = renderHook(() => useBrikRecommendation(deps()));

    await waitFor(() => expect(result.current.phase).toBe("ready"));
    expect(result.current.record?.id).toBe("rec-1");
    expect(api.createBrikRecommendation).not.toHaveBeenCalled();
  });

  it("asks for a proposal when there is none and the card is open", async () => {
    api.latestBrikRecommendation.mockResolvedValue(null);
    api.createBrikRecommendation.mockResolvedValue(brikRecord());
    const { result } = renderHook(() => useBrikRecommendation(deps()));

    await waitFor(() => expect(result.current.phase).toBe("ready"));
    expect(api.createBrikRecommendation).toHaveBeenCalledWith("p-1");
  });

  it("does not ask for a proposal while the card is closed", async () => {
    api.latestBrikRecommendation.mockResolvedValue(null);
    const { result } = renderHook(() => useBrikRecommendation(deps({ autoCreate: false })));

    await waitFor(() => expect(result.current.phase).toBe("idle"));
    expect(api.createBrikRecommendation).not.toHaveBeenCalled();
  });

  it("does nothing while the flag is off", async () => {
    renderHook(() => useBrikRecommendation(deps({ enabled: false })));
    await Promise.resolve();
    expect(api.latestBrikRecommendation).not.toHaveBeenCalled();
  });

  it("approve on a master-only proposal: masters the original, then keeps the result", async () => {
    api.latestBrikRecommendation.mockResolvedValue(brikRecord());
    const d = deps();
    const { result } = renderHook(() => useBrikRecommendation(d));
    await waitFor(() => expect(result.current.phase).toBe("ready"));

    await act(() => result.current.approve());

    expect(result.current.phase).toBe("done");
    const calls = api.decideBrikRecommendation.mock.calls.map((c) => c[2]);
    expect(calls[0]).toEqual({ decision: "approved" });
    expect(calls[1].result).toMatchObject({
      preset_id: "cinematico",
      source: "original",
      integrated_lufs: -12.2,
      true_peak_db: -1.1,
    });
    expect(d.runBrikMaster).toHaveBeenCalledWith(
      expect.objectContaining({ clarity_brightness_db: 4, target_lufs_db: -12 }),
      "cinematico",
      "original",
    );
    expect((d.studio as unknown as ReturnType<typeof studioMock>).submitMix).not.toHaveBeenCalled();
    expect(result.current.record?.result?.integrated_lufs).toBe(-12.2);
  });

  it("approve on a mix proposal: splits when needed, mixes, then masters the mix", async () => {
    api.latestBrikRecommendation.mockResolvedValue(
      brikRecord({ recommendation: brikRecommendation(MIX_ROUTE) }),
    );
    const studio = studioMock([]);
    const d = deps({ studio: studio as never });
    const { result } = renderHook(() => useBrikRecommendation(d));
    await waitFor(() => expect(result.current.phase).toBe("ready"));

    await act(() => result.current.approve());

    expect(studio.splitStems).toHaveBeenCalledTimes(1);
    expect(studio.submitMix).toHaveBeenCalledWith({
      dimensionEnabled: false,
      autoBalance: true,
      stemTrims: { bass_db: 1.5 },
    });
    expect(studio.mixJobState).toHaveBeenCalledTimes(2);
    expect(d.onMixSettled).toHaveBeenCalledTimes(1);
    expect(d.runBrikMaster).toHaveBeenCalledWith(expect.anything(), "cinematico", "mix");
    expect(result.current.phase).toBe("done");
  });

  it("a failed mix stops before the master and shows the error", async () => {
    api.latestBrikRecommendation.mockResolvedValue(
      brikRecord({ recommendation: brikRecommendation(MIX_ROUTE) }),
    );
    const studio = studioMock(["drums"]);
    studio.mixJobState.mockReset().mockResolvedValue({ status: "error", error: "boom" });
    const d = deps({ studio: studio as never });
    const { result } = renderHook(() => useBrikRecommendation(d));
    await waitFor(() => expect(result.current.phase).toBe("ready"));

    await act(() => result.current.approve());

    expect(studio.splitStems).not.toHaveBeenCalled();
    expect(d.runBrikMaster).not.toHaveBeenCalled();
    expect(result.current.phase).toBe("error");
    expect(result.current.error).toBe("boom");
  });

  it("adjust loads the values into the controls and runs nothing", async () => {
    api.latestBrikRecommendation.mockResolvedValue(brikRecord());
    const d = deps();
    const { result } = renderHook(() => useBrikRecommendation(d));
    await waitFor(() => expect(result.current.phase).toBe("ready"));

    await act(() => result.current.adjust());

    expect(d.onAdjust).toHaveBeenCalledWith(
      expect.objectContaining({ clarity_brightness_db: 4 }),
      "cinematico",
    );
    expect(d.runBrikMaster).not.toHaveBeenCalled();
    expect(api.decideBrikRecommendation.mock.calls[0][2]).toEqual({ decision: "adjusted" });
    expect(result.current.record?.decision).toBe("adjusted");
  });

  it("discard keeps the decision and runs nothing", async () => {
    api.latestBrikRecommendation.mockResolvedValue(brikRecord());
    const d = deps();
    const { result } = renderHook(() => useBrikRecommendation(d));
    await waitFor(() => expect(result.current.phase).toBe("ready"));

    await act(() => result.current.discard());

    expect(d.runBrikMaster).not.toHaveBeenCalled();
    expect(d.onAdjust).not.toHaveBeenCalled();
    expect(result.current.record?.decision).toBe("discarded");
  });

  it("asks for the proposal once the analysis arrives after the card opened", async () => {
    api.latestBrikRecommendation.mockResolvedValue(null);
    api.createBrikRecommendation.mockResolvedValue(brikRecord());
    const { result, rerender } = renderHook((d: BrikRecommendationDeps) => useBrikRecommendation(d), {
      initialProps: deps({ analysisReady: false }),
    });
    await waitFor(() => expect(result.current.phase).toBe("idle"));
    expect(api.createBrikRecommendation).not.toHaveBeenCalled();

    rerender(deps({ analysisReady: true }));

    await waitFor(() => expect(result.current.phase).toBe("ready"));
    expect(api.createBrikRecommendation).toHaveBeenCalledTimes(1);
  });

  it("closing and reopening the card during a run neither reloads nor loses the result", async () => {
    api.latestBrikRecommendation.mockResolvedValue(brikRecord());
    let finishMaster: (v: unknown) => void = () => {};
    const runBrikMaster = vi.fn(() => new Promise((r) => (finishMaster = r)));
    const base = deps({ runBrikMaster: runBrikMaster as never });
    const { result, rerender } = renderHook((d: BrikRecommendationDeps) => useBrikRecommendation(d), {
      initialProps: base,
    });
    await waitFor(() => expect(result.current.phase).toBe("ready"));

    let approving: Promise<void> = Promise.resolve();
    act(() => {
      approving = result.current.approve();
    });
    await waitFor(() => expect(result.current.phase).toBe("mastering"));
    rerender({ ...base, autoCreate: false });
    rerender({ ...base, autoCreate: true });
    expect(result.current.phase).toBe("mastering");

    await act(async () => {
      finishMaster({ master_result: { integrated_lufs: -12, true_peak_db: -1 } });
      await approving;
    });

    expect(result.current.phase).toBe("done");
    expect(result.current.record?.result?.integrated_lufs).toBe(-12);
    expect(api.latestBrikRecommendation).toHaveBeenCalledTimes(1);
  });

  it("keeps the master the user runs after Adjust as the proposal's result", async () => {
    api.latestBrikRecommendation.mockResolvedValue(brikRecord());
    const before = { master_result: { integrated_lufs: -9, true_peak_db: -0.5 } };
    const base = deps({
      currentMaster: { session: before as never, presetId: "cinematico", source: "original", processing: false },
    });
    const { result, rerender } = renderHook((d: BrikRecommendationDeps) => useBrikRecommendation(d), {
      initialProps: base,
    });
    await waitFor(() => expect(result.current.phase).toBe("ready"));

    await act(() => result.current.adjust());
    // While the user tweaks and renders, nothing is kept yet.
    rerender({ ...base, currentMaster: { ...base.currentMaster!, processing: true } });
    expect(api.decideBrikRecommendation).toHaveBeenCalledTimes(1);

    const after = { master_result: { integrated_lufs: -11.4, true_peak_db: -1 } };
    rerender({
      ...base,
      currentMaster: { session: after as never, presetId: "cinta", source: "mix", processing: false },
    });

    await waitFor(() => expect(api.decideBrikRecommendation).toHaveBeenCalledTimes(2));
    expect(api.decideBrikRecommendation.mock.calls[1][2].result).toMatchObject({
      preset_id: "cinta",
      source: "mix",
      integrated_lufs: -11.4,
    });
    // Once kept, a later master does not overwrite it.
    rerender({
      ...base,
      currentMaster: { session: { master_result: { integrated_lufs: -8 } } as never, presetId: "cinta", source: "mix", processing: false },
    });
    await new Promise((r) => setTimeout(r, 20));
    expect(api.decideBrikRecommendation).toHaveBeenCalledTimes(2);
  });

  it("keeps nothing for an adjusted proposal while no new master was rendered", async () => {
    api.latestBrikRecommendation.mockResolvedValue(brikRecord({ decision: "adjusted" }));
    const session = { master_result: { integrated_lufs: -9 } };
    const base = deps({
      currentMaster: { session: session as never, presetId: "cinematico", source: "original", processing: false },
    });
    const { result, rerender } = renderHook((d: BrikRecommendationDeps) => useBrikRecommendation(d), {
      initialProps: base,
    });
    await waitFor(() => expect(result.current.record?.decision).toBe("adjusted"));
    rerender({ ...base, currentMaster: { ...base.currentMaster!, session: { ...session } as never } });
    await new Promise((r) => setTimeout(r, 20));
    expect(api.decideBrikRecommendation).not.toHaveBeenCalled();
  });

  it("5B IA1: Masterizar igual skips the mix and masters the original", async () => {
    api.latestBrikRecommendation.mockResolvedValue(
      brikRecord({ recommendation: brikRecommendation(MIX_ROUTE) }),
    );
    const studio = studioMock([]);
    const d = deps({ studio: studio as never });
    const { result } = renderHook(() => useBrikRecommendation(d));
    await waitFor(() => expect(result.current.phase).toBe("ready"));

    await act(() => result.current.approve({ masterOnly: true }));

    expect(studio.splitStems).not.toHaveBeenCalled();
    expect(studio.submitMix).not.toHaveBeenCalled();
    expect(d.runBrikMaster).toHaveBeenCalledWith(expect.anything(), "cinematico", "original");
    expect(result.current.phase).toBe("done");
  });

  it("5B IA3 / 5C C1: a correction asks for a new proposal from what the user confirmed", async () => {
    api.latestBrikRecommendation.mockResolvedValue(brikRecord());
    api.createBrikRecommendation.mockResolvedValue(brikRecord({ id: "rec-2" }));
    const { result } = renderHook(() => useBrikRecommendation(deps()));
    await waitFor(() => expect(result.current.phase).toBe("ready"));

    await act(() => result.current.refresh({ genre: "jazz", mix_state: "unmixed", confirmed: true }));

    expect(api.createBrikRecommendation).toHaveBeenCalledWith("p-1", undefined, {
      genre: "jazz",
      mix_state: "unmixed",
      confirmed: true,
    });
    expect(result.current.record?.id).toBe("rec-2");
  });

  it("5C C1: Es correcto keeps the confirmation on the proposal", async () => {
    api.latestBrikRecommendation.mockResolvedValue(brikRecord({ heard_confirmed_at: null }));
    api.decideBrikRecommendation.mockResolvedValue(brikRecord({ heard_confirmed_at: "2026-12-06T11:00:00Z" }));
    const { result } = renderHook(() => useBrikRecommendation(deps()));
    await waitFor(() => expect(result.current.phase).toBe("ready"));

    await act(() => result.current.confirmHeard());

    expect(api.decideBrikRecommendation).toHaveBeenCalledWith("p-1", "rec-1", { confirm_heard: true });
    expect(result.current.record?.heard_confirmed_at).toBe("2026-12-06T11:00:00Z");
  });

  it("5B review M2: a reload keeps showing that the mix was skipped", async () => {
    api.latestBrikRecommendation.mockResolvedValue(
      brikRecord({
        recommendation: brikRecommendation(MIX_ROUTE),
        decision: "approved",
        result: { preset_id: "cinematico", source: "original", integrated_lufs: -12, true_peak_db: -1, completed_at: "x" },
      }),
    );
    const { result } = renderHook(() => useBrikRecommendation(deps()));
    await waitFor(() => expect(result.current.phase).toBe("done"));

    expect(result.current.mixSkipped).toBe(true);
  });

  it("5B review M2: a new proposal forgets Masterizar igual", async () => {
    api.latestBrikRecommendation.mockResolvedValue(
      brikRecord({ recommendation: brikRecommendation(MIX_ROUTE) }),
    );
    api.createBrikRecommendation.mockResolvedValue(
      brikRecord({ id: "rec-2", recommendation: brikRecommendation(MIX_ROUTE) }),
    );
    const { result } = renderHook(() => useBrikRecommendation(deps({ studio: studioMock([]) as never })));
    await waitFor(() => expect(result.current.phase).toBe("ready"));
    await act(() => result.current.approve({ masterOnly: true }));
    expect(result.current.mixSkipped).toBe(true);

    await act(() => result.current.refresh());

    expect(result.current.mixSkipped).toBe(false);
  });
});
