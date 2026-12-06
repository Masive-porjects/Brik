import { describe, it, expect } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useState } from "react";
import { useBrikEntry, type MasteringMode } from "./useBrikEntry";
import type { BrikFeatureState } from "./useBrikFeatures";

const LOADING: BrikFeatureState = { brik_ai_recommend: false, brik_ai_llm: false, loaded: false, failed: false };
const ON: BrikFeatureState = { brik_ai_recommend: true, brik_ai_llm: false, loaded: true, failed: false };
const OFF: BrikFeatureState = { brik_ai_recommend: false, brik_ai_llm: false, loaded: true, failed: false };
const FAILED: BrikFeatureState = { brik_ai_recommend: false, brik_ai_llm: false, loaded: true, failed: true };

function setup(initialMode: MasteringMode, features: BrikFeatureState) {
  return renderHook(
    ({ f }: { f: BrikFeatureState }) => {
      const [mode, setMode] = useState<MasteringMode>(initialMode);
      return { mode, ...useBrikEntry(mode, setMode, f) };
    },
    { initialProps: { f: features } },
  );
}

describe("useBrikEntry", () => {
  it("never shows Próximamente while the flags load (?mode=ai)", () => {
    const { result } = setup("ai", LOADING);

    expect(result.current.showComingSoon).toBe(false);
    expect(result.current.showManual).toBe(true);
  });

  it("opens the card in the manual layout once the flags say on", () => {
    const { result, rerender } = setup("ai", LOADING);

    rerender({ f: ON });

    expect(result.current.mode).toBe("manual");
    expect(result.current.brikOpen).toBe(true);
    expect(result.current.showComingSoon).toBe(false);
  });

  it("shows Próximamente only when the flags say off", () => {
    const { result } = setup("ai", OFF);

    expect(result.current.showComingSoon).toBe(true);
    expect(result.current.showManual).toBe(false);
  });

  it("stays manual with a notice when the flags cannot be read, then opens the card when they can", () => {
    const { result, rerender } = setup("ai", FAILED);

    expect(result.current.mode).toBe("manual");
    expect(result.current.showUnavailable).toBe(true);
    expect(result.current.showComingSoon).toBe(false);
    expect(result.current.brikOpen).toBe(false);

    rerender({ f: ON });

    expect(result.current.showUnavailable).toBe(false);
    expect(result.current.brikOpen).toBe(true);
  });

  it("leaves manual mode alone", () => {
    const { result } = setup("manual", FAILED);

    expect(result.current.showUnavailable).toBe(false);
    expect(result.current.brikOpen).toBe(false);
    act(() => result.current.setBrikOpen(true));
    expect(result.current.brikOpen).toBe(true);
  });
});
