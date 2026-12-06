import { useEffect } from "react";
import { create } from "zustand";

/** The audio the studio Player is playing: what "the audio you see" means. */
export type PlaybackSource = "original" | "mastered" | "reference";

interface PlaybackSourceState {
  source: PlaybackSource;
  setSource: (source: PlaybackSource) => void;
}

/**
 * The Player's Original / Master / Reference choice, shared so the analysis
 * panel can measure the same audio the user is listening to (Bloque 4B U2).
 * The Player writes it; it resets to "original" when the Player unmounts.
 */
export const usePlaybackSourceStore = create<PlaybackSourceState>((set) => ({
  source: "original",
  setSource: (source) => set({ source }),
}));

/** Publish the Player's source while it is mounted; back to "original" after. */
export function usePublishPlaybackSource(source: PlaybackSource): void {
  const setSource = usePlaybackSourceStore((state) => state.setSource);
  useEffect(() => {
    setSource(source);
  }, [source, setSource]);
  useEffect(() => () => setSource("original"), [setSource]);
}
