import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchPreview = vi.fn();
vi.mock("./previewApi", () => ({
  PREVIEW_SECONDS: 30,
  previewTargetKey: (target: { mode: string; sessionId?: string; projectId?: string } | null) =>
    target ? `${target.mode}:${target.sessionId ?? target.projectId}` : "",
  fetchPreview: (...a: unknown[]) => fetchPreview(...a),
}));

import { ORIGINAL_KEY } from "./previewGains";
import { usePreviewPlayer, type PreviewPlayerOptions } from "./usePreviewPlayer";

interface FakeParam {
  setTargetAtTime: ReturnType<typeof vi.fn>;
  setValueAtTime: ReturnType<typeof vi.fn>;
  /** Every direct `.value =` write (forbidden: anti-zipper rule). */
  directWrites: number[];
}

function fakeParam(): FakeParam {
  const param: FakeParam = {
    setTargetAtTime: vi.fn(),
    setValueAtTime: vi.fn(),
    directWrites: [],
  };
  Object.defineProperty(param, "value", {
    get: () => 1,
    set: (v: number) => param.directWrites.push(v),
  });
  return param;
}

function fakeContext() {
  const gains: Array<{ gain: FakeParam }> = [];
  const sources: Array<{ buffer: unknown; start: ReturnType<typeof vi.fn> }> = [];
  const ctx = {
    currentTime: 5,
    state: "running",
    destination: {},
    resume: vi.fn(async () => {}),
    close: vi.fn(async () => {}),
    decodeAudioData: vi.fn(async (bytes: ArrayBuffer) => ({
      duration: 30,
      tag: new TextDecoder().decode(bytes),
    })),
    createGain: vi.fn(() => {
      const node = { gain: fakeParam(), connect: vi.fn(), disconnect: vi.fn() };
      gains.push(node);
      return node;
    }),
    createBufferSource: vi.fn(() => {
      const node = {
        buffer: null as unknown,
        connect: vi.fn(),
        disconnect: vi.fn(),
        start: vi.fn(),
        stop: vi.fn(),
      };
      sources.push(node);
      return node;
    }),
  };
  return { ctx, gains, sources };
}

const DEMO = { mode: "demo", sessionId: "sid" } as const;

let audio: ReturnType<typeof fakeContext>;
const createContext = () => audio.ctx as unknown as AudioContext;

const BASE: PreviewPlayerOptions = {
  target: DEMO,
  windowStart: 40,
  keys: [ORIGINAL_KEY, "fuego"],
  audible: "fuego",
  gains: { [ORIGINAL_KEY]: 1, fuego: 0.5 },
  createContext,
};

function setup() {
  return renderHook((props: PreviewPlayerOptions) => usePreviewPlayer(props), {
    initialProps: BASE,
  });
}

/** The gain node that carries the source decoded from bytes starting with `tag`. */
function gainOf(tag: string) {
  const index = audio.sources.findIndex((s) =>
    (s.buffer as { tag: string }).tag.startsWith(tag),
  );
  return audio.gains[index];
}

beforeEach(() => {
  audio = fakeContext();
  fetchPreview.mockReset();
  fetchPreview.mockImplementation(
    async (_sid: string, kind: string, presetId: string | null, start: number) => ({
      audio: new TextEncoder().encode(`${kind}:${presetId}:${start}`).buffer,
      start,
      duration: 30,
    }),
  );
});

describe("usePreviewPlayer", () => {
  it("loads a preset's window from fetchPresetWindow when given, the original as a slice", async () => {
    const fetchPresetWindow = vi.fn(async (presetId: string, start: number) => ({
      audio: new TextEncoder().encode(`render:${presetId}:${start}`).buffer,
      start,
      duration: 30,
    }));
    const hook = renderHook((props: PreviewPlayerOptions) => usePreviewPlayer(props), {
      initialProps: { ...BASE, fetchPresetWindow },
    });

    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    expect(fetchPresetWindow).toHaveBeenCalledWith("fuego", 40, expect.any(AbortSignal));
    expect(fetchPreview).toHaveBeenCalledWith(DEMO, "original", null, 40, expect.anything());
    expect(fetchPreview).not.toHaveBeenCalledWith(DEMO, "mastered", "fuego", 40, expect.anything());
    expect(hook.result.current.loadedKeys.sort()).toEqual([ORIGINAL_KEY, "fuego"].sort());
  });

  it("fetches and decodes the window of every source, and refetches when the window moves (S1)", async () => {
    const hook = setup();
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    expect(fetchPreview).toHaveBeenCalledWith(DEMO, "original", null, 40, expect.anything());
    expect(fetchPreview).toHaveBeenCalledWith(DEMO, "mastered", "fuego", 40, expect.anything());
    expect(audio.ctx.decodeAudioData).toHaveBeenCalledTimes(2);

    fetchPreview.mockClear();
    hook.rerender({ ...BASE, windowStart: 90 });
    await waitFor(() => expect(fetchPreview).toHaveBeenCalledTimes(2));
    expect(fetchPreview).toHaveBeenCalledWith(DEMO, "original", null, 90, expect.anything());
    expect(fetchPreview).toHaveBeenCalledWith(DEMO, "mastered", "fuego", 90, expect.anything());
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
  });

  it("crossfades the sources with setTargetAtTime and matched gains, never assigning .value (S3)", async () => {
    const hook = setup();
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    act(() => hook.result.current.toggle());

    expect(hook.result.current.playing).toBe(true);
    expect(audio.sources).toHaveLength(2);
    for (const source of audio.sources) expect(source.start).toHaveBeenCalledWith(0, 0);
    const original = gainOf("original");
    const fuego = gainOf("mastered");
    expect(fuego.gain.setTargetAtTime).toHaveBeenLastCalledWith(0.5, 5, 0.02);
    expect(original.gain.setTargetAtTime).toHaveBeenLastCalledWith(0, 5, 0.02);

    // Switching to the original keeps both voices running (same position)
    // and only moves the gains.
    audio.ctx.currentTime = 12;
    hook.rerender({ ...BASE, audible: ORIGINAL_KEY, gains: { [ORIGINAL_KEY]: 0.8, fuego: 0.5 } });
    expect(original.gain.setTargetAtTime).toHaveBeenLastCalledWith(0.8, 12, 0.02);
    expect(fuego.gain.setTargetAtTime).toHaveBeenLastCalledWith(0, 12, 0.02);
    expect(audio.sources).toHaveLength(2);

    for (const node of audio.gains) expect(node.gain.directWrites).toEqual([]);
  });

  it("reports a slice that timed out as a timeout and loads it again on retry (S8)", async () => {
    fetchPreview.mockImplementationOnce(async () => {
      throw Object.assign(new Error("The preview request took too long."), { name: "PreviewTimeoutError" });
    });
    const hook = setup();
    await waitFor(() => expect(hook.result.current.errorKind).toBe("timeout"));
    expect(hook.result.current.loading).toBe(false);

    fetchPreview.mockClear();
    act(() => hook.result.current.retry());
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    expect(hook.result.current.errorKind).toBeNull();
    expect(fetchPreview).toHaveBeenCalledTimes(1);
  });
});
