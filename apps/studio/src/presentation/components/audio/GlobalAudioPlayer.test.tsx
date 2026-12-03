/**
 * The global player plays backend media through useAuthorizedMediaUrl. It
 * never assigns a source while one resolves, and it never revokes an object
 * URL it did not create (the hook owns the blobs it resolves).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, cleanup, act } from "@testing-library/react";

const mocks = vi.hoisted(() => ({ resolved: new Map<string, string>() }));

vi.mock("@/i18n", () => ({
  useTranslation: () => ({ t: (_k: string, fallback?: string) => fallback ?? _k }),
}));
vi.mock("@/adapters/api/useAuthorizedMediaUrl", () => ({
  useAuthorizedMediaUrl: (url: string | null) => ({
    src: url ? (mocks.resolved.get(url) ?? null) : null,
    loading: false,
    error: null,
  }),
}));

import GlobalAudioPlayer from "./GlobalAudioPlayer";
import { useAudioPlayerStore } from "@/features/audio/store/audioPlayerStore";

const STEM = "http://localhost:8000/api/session/s1/stems/vocals";

const audioEl = () => document.querySelector("audio") as HTMLAudioElement;

describe("GlobalAudioPlayer authorized source", () => {
  beforeEach(() => {
    mocks.resolved.clear();
    document.querySelectorAll("audio").forEach((el) => el.remove());
    URL.revokeObjectURL = vi.fn() as unknown as typeof URL.revokeObjectURL;
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
    useAudioPlayerStore.setState({ src: null, playing: false });
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("assigns no source while the URL is resolving, then the resolved object URL", () => {
    const { rerender } = render(<GlobalAudioPlayer />);
    act(() => useAudioPlayerStore.getState().load(STEM, "stem", "Stem: vocals"));
    expect(audioEl().getAttribute("src") ?? "").toBe("");

    mocks.resolved.set(STEM, "blob:vocals");
    rerender(<GlobalAudioPlayer />);
    expect(audioEl().src).toBe("blob:vocals");
    expect(audioEl().src).not.toContain("session");
  });

  it("never revokes an object URL it was handed", () => {
    mocks.resolved.set(STEM, "blob:vocals");
    render(<GlobalAudioPlayer />);
    act(() => useAudioPlayerStore.getState().load(STEM, "stem", "Stem: vocals"));
    act(() => useAudioPlayerStore.getState().stop());
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
  });
});
