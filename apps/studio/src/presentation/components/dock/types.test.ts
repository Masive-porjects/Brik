/**
 * dock/types — order of the dock modules.
 * The dock renders slice(0,3) on the left: Mezcla de Audio, Masterizar
 * Audio and Análisis occupy those slots (the stem splitter was removed
 * with its backend endpoint, so it no longer takes a slot).
 */
import { describe, it, expect } from "vitest";
import { DOCK_MODULES } from "./types";

describe("DOCK_MODULES", () => {
  it("starts with Mezcla de Audio and Masterizar Audio on the left", () => {
    expect(DOCK_MODULES[0].key).toBe("mezcla");
    expect(DOCK_MODULES[0].label).toBe("Mezcla de Audio");
    expect(DOCK_MODULES[1].key).toBe("modules");
    expect(DOCK_MODULES[1].label).toBe("Masterizar Audio");
  });

  it("keeps Análisis as the third left module", () => {
    expect(DOCK_MODULES[2].key).toBe("analysis");
  });
});
