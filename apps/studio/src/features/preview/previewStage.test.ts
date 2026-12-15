import { describe, expect, it } from "vitest";

import type { PresetMasters, PreviewStatus } from "./presetPreview";
import { previewStage, showsWaitEstimate } from "./previewStage";

function input(
  statuses: Record<string, PreviewStatus>,
  extra: { warming?: boolean; trialLoading?: boolean; presetMasters?: PresetMasters } = {},
) {
  return {
    warming: extra.warming ?? false,
    trialLoading: extra.trialLoading ?? false,
    presetMasters: extra.presetMasters ?? {},
    statuses,
  };
}

describe("previewStage (S8)", () => {
  it("is idle before anything is asked", () => {
    expect(previewStage(input({ fuego: "idle", cinta: "idle" }))).toEqual({
      stage: "idle",
      presetId: null,
      percent: null,
      ready: 0,
      total: 0,
    });
  });

  it("says the warm-up request is on its way first", () => {
    const view = previewStage(input({ fuego: "processing" }, { warming: true }));
    expect(view.stage).toBe("requesting");
  });

  it("follows the preset rendering now, with its percent", () => {
    const view = previewStage(
      input(
        { universal: "ready", fuego: "processing", cinta: "queued", natural: "idle" },
        { presetMasters: { fuego: { preset_id: "fuego", status: "processing", progress: 0.426 } } },
      ),
    );
    expect(view).toEqual({ stage: "rendering", presetId: "fuego", percent: 43, ready: 1, total: 3 });
  });

  it("clamps a progress outside 0..1 and reads a missing one as 0", () => {
    const over = previewStage(
      input({ fuego: "processing" }, { presetMasters: { fuego: { preset_id: "fuego", progress: 1.7 } } }),
    );
    expect(over.percent).toBe(100);
    expect(previewStage(input({ fuego: "processing" })).percent).toBe(0);
  });

  it("is queued while presets wait their turn and none renders", () => {
    expect(previewStage(input({ fuego: "queued", cinta: "ready" })).stage).toBe("queued");
  });

  it("prepares the 30 s trial while a slice loads and nothing renders", () => {
    expect(previewStage(input({ fuego: "ready" }, { trialLoading: true })).stage).toBe("trial");
    expect(previewStage(input({ fuego: "idle" }, { trialLoading: true })).stage).toBe("trial");
  });

  it("is ready once a preset can be heard and nothing is pending", () => {
    const view = previewStage(input({ fuego: "ready", cinta: "error", natural: "idle" }));
    expect(view).toMatchObject({ stage: "ready", ready: 1, total: 2 });
  });

  it("shows an approximate wait only while full-track masters are pending", () => {
    expect(showsWaitEstimate("queued")).toBe(true);
    expect(showsWaitEstimate("rendering")).toBe(true);
    for (const stage of ["idle", "requesting", "trial", "ready"] as const) {
      expect(showsWaitEstimate(stage)).toBe(false);
    }
  });
});
