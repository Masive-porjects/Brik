/**
 * purgeUserScopedState — the single identity-switch sink.
 *
 * It must revoke blob URLs, tear down Web Audio, reset persisted chat and stem
 * pointers, and sweep session keys from localStorage, sessionStorage and
 * IndexedDB without deleting unrelated preferences.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";

const mocks = vi.hoisted(() => ({
  revokeAllBlobCaches: vi.fn(),
  resetAgentStudioStore: vi.fn(),
  idbClearSessionKeys: vi.fn(),
  bumpMediaIdentityEpoch: vi.fn(),
  resetAudioPlayer: vi.fn(),
}));

vi.mock("@/adapters/api/blobCache", () => ({
  revokeAllBlobCaches: mocks.revokeAllBlobCaches,
}));

vi.mock("@/adapters/api/mediaSession", () => ({
  bumpMediaIdentityEpoch: mocks.bumpMediaIdentityEpoch,
}));

vi.mock("@/features/audio/store/audioPlayerStore", () => ({
  resetAudioPlayer: mocks.resetAudioPlayer,
}));

vi.mock("@/features/mastering/store/agentStudioStore", () => ({
  resetAgentStudioStore: mocks.resetAgentStudioStore,
}));

vi.mock("@/lib/idbStore", () => ({
  idbClearSessionKeys: mocks.idbClearSessionKeys,
  SESSION_KEY_PREFIXES: [
    "waveai-track-session-",
    "waveai-session",
    "waveai-active-session",
  ],
}));

import { purgeUserScopedState } from "@/lib/purgeUserState";

beforeEach(() => {
  mocks.revokeAllBlobCaches.mockReset();
  mocks.resetAgentStudioStore.mockReset();
  mocks.idbClearSessionKeys.mockReset();
  mocks.idbClearSessionKeys.mockResolvedValue(undefined);
  mocks.bumpMediaIdentityEpoch.mockReset();
  mocks.resetAudioPlayer.mockReset();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("purgeUserScopedState", () => {
  it("purga todos los sinks y conserva preferencias no ligadas a la identidad", async () => {
    window.localStorage.setItem("waveai-track-session-user-a", "a");
    window.localStorage.setItem("waveai-active-session", "a");
    window.localStorage.setItem("waveia_last_auth_provider", "email");
    window.localStorage.setItem("waveai-theme", "dark");
    window.sessionStorage.setItem("waveai-session-user-a", "a");
    window.sessionStorage.setItem("unrelated", "keep");

    const disposeAudio = vi.fn();
    await purgeUserScopedState({ disposeAudio });

    expect(mocks.revokeAllBlobCaches).toHaveBeenCalledTimes(1);
    expect(disposeAudio).toHaveBeenCalledTimes(1);
    expect(mocks.resetAgentStudioStore).toHaveBeenCalledTimes(1);
    expect(mocks.idbClearSessionKeys).toHaveBeenCalledTimes(1);
    expect(mocks.bumpMediaIdentityEpoch).toHaveBeenCalledTimes(1);
    expect(mocks.resetAudioPlayer).toHaveBeenCalledTimes(1);
    expect(window.localStorage.getItem("waveai-track-session-user-a")).toBeNull();
    expect(window.localStorage.getItem("waveai-active-session")).toBeNull();
    expect(window.localStorage.getItem("waveia_last_auth_provider")).toBeNull();
    expect(window.localStorage.getItem("waveai-theme")).toBe("dark");
    expect(window.sessionStorage.getItem("waveai-session-user-a")).toBeNull();
    expect(window.sessionStorage.getItem("unrelated")).toBe("keep");
  });

  it("no se detiene si IndexedDB no está disponible", async () => {
    mocks.idbClearSessionKeys.mockRejectedValueOnce(new Error("no idb"));

    await expect(purgeUserScopedState()).resolves.toBeUndefined();

    expect(mocks.revokeAllBlobCaches).toHaveBeenCalledTimes(1);
    expect(mocks.resetAgentStudioStore).toHaveBeenCalledTimes(1);
    expect(mocks.resetAudioPlayer).toHaveBeenCalledTimes(1);
  });

  it("invalida los fetches de media en vuelo antes de revocar las cachés", async () => {
    await purgeUserScopedState();

    const epochOrder = mocks.bumpMediaIdentityEpoch.mock.invocationCallOrder[0];
    const cacheOrder = mocks.revokeAllBlobCaches.mock.invocationCallOrder[0];
    expect(epochOrder).toBeLessThan(cacheOrder);
  });
});

describe("shared license key", () => {
  it("removes the license key so the next user does not inherit it", async () => {
    window.sessionStorage.setItem("waveai_license_key", "shared-secret");
    window.sessionStorage.setItem("unrelated-pref", "keep");

    await purgeUserScopedState();

    expect(window.sessionStorage.getItem("waveai_license_key")).toBeNull();
    expect(window.sessionStorage.getItem("unrelated-pref")).toBe("keep");
  });
});
