"use client";

import { revokeAllBlobCaches } from "@/adapters/api/blobCache";
import { LICENSE_KEY_STORAGE_KEY } from "@/adapters/api/licenseStorage";
import { bumpMediaIdentityEpoch } from "@/adapters/api/mediaSession";
import { resetAudioPlayer } from "@/features/audio/store/audioPlayerStore";
import { resetAgentStudioStore } from "@/features/mastering/store/agentStudioStore";
import {
  idbClearSessionKeys,
  SESSION_KEY_PREFIXES,
} from "@/lib/idbStore";

/** Sinks whose owner is a singleton outside this module. */
export interface PurgeSinks {
  disposeAudio?: () => void;
}

function clearSessionKeys(storage: Storage | undefined): void {
  if (!storage) return;
  const keys: string[] = [];
  for (let i = 0; i < storage.length; i += 1) {
    const key = storage.key(i);
    if (key && SESSION_KEY_PREFIXES.some((prefix) => key.startsWith(prefix))) {
      keys.push(key);
    }
  }
  keys.forEach((key) => storage.removeItem(key));
}

/**
 * Drop every identity-scoped artifact in the browser.
 *
 * Sign-out and user switch must both call this: the Supabase session alone is
 * not enough while blob URLs, persisted chat, IndexedDB session pointers, the
 * global audio player and the shared Web Audio graph can still hold the
 * previous user's audio.
 */
export async function purgeUserScopedState(sinks: PurgeSinks = {}): Promise<void> {
  // First: invalidate media fetches already in flight, so a response that
  // arrives during this purge is discarded instead of published as the new
  // identity's audio.
  bumpMediaIdentityEpoch();
  revokeAllBlobCaches();
  sinks.disposeAudio?.();
  resetAgentStudioStore();
  // The global player lives in the root layout and survives this purge unless
  // it is reset explicitly; its `blob:` source belongs to the previous user.
  resetAudioPlayer();

  if (typeof window === "undefined") return;

  try {
    clearSessionKeys(window.localStorage);
    clearSessionKeys(window.sessionStorage);
    // The shared license key grants privileges: the next user must not
    // inherit the previous user's.
    window.sessionStorage.removeItem(LICENSE_KEY_STORAGE_KEY);
    window.localStorage.removeItem("waveia_last_auth_provider");
  } catch {
    // Storage may be blocked; the remaining sinks still need to be purged.
  }

  try {
    await idbClearSessionKeys();
  } catch {
    // IndexedDB may be unavailable (private mode).
  }
}
