/**
 * The global audio player is mounted in the root layout, so it outlives the
 * screen that loaded its audio. Dropping a source must release the object URL,
 * and an identity switch must clear the player without discarding `volume`,
 * which is a UI preference rather than identity-scoped state.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";

import {
  resetAudioPlayer,
  useAudioPlayerStore,
} from "@/features/audio/store/audioPlayerStore";

const initial = {
  src: null,
  kind: null,
  title: "",
  playing: false,
  currentTime: 0,
  duration: 0,
  volume: 1,
  activeStemId: null,
};

describe("audioPlayerStore identity teardown", () => {
  beforeEach(() => {
    URL.revokeObjectURL = vi.fn() as unknown as typeof URL.revokeObjectURL;
    useAudioPlayerStore.setState(initial);
  });

  it("stop() revoca el blob URL y limpia el reproductor", () => {
    useAudioPlayerStore.getState().load("blob:user-a/1", "master", "Master A");
    useAudioPlayerStore.getState().setVolume(0.4);

    useAudioPlayerStore.getState().stop();

    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:user-a/1");
    const state = useAudioPlayerStore.getState();
    expect(state.src).toBeNull();
    expect(state.kind).toBeNull();
    expect(state.title).toBe("");
    expect(state.playing).toBe(false);
    expect(state.activeStemId).toBeNull();
    expect(state.volume).toBe(0.4);
  });

  it("resetAudioPlayer() libera el audio del usuario anterior y conserva el volumen", () => {
    useAudioPlayerStore.getState().load("blob:user-a/2", "stem", "Stem A");
    useAudioPlayerStore.getState().setVolume(0.65);

    resetAudioPlayer();

    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:user-a/2");
    const state = useAudioPlayerStore.getState();
    expect(state.src).toBeNull();
    expect(state.kind).toBeNull();
    expect(state.playing).toBe(false);
    expect(state.volume).toBe(0.65);
  });

  it("resetAudioPlayer() no revoca nada cuando no hay fuente cargada", () => {
    resetAudioPlayer();

    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
  });
});
