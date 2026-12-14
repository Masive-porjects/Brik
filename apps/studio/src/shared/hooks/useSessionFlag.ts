"use client";

import { useCallback, useSyncExternalStore } from "react";

/** Folded A/B player strip on the mobile shell (S4), per browser session. */
export const PLAYER_STRIP_KEY = "brik.player.collapsed";
/** Folded mix A/B (original vs mix) strip on the mobile shell (S4). */
export const MIX_AB_STRIP_KEY = "brik.mixAB.collapsed";

const listeners = new Set<() => void>();
// Used only when sessionStorage is unavailable (blocked storage, private mode).
const fallback = new Map<string, boolean>();

function subscribe(onChange: () => void): () => void {
  listeners.add(onChange);
  return () => {
    listeners.delete(onChange);
  };
}

function read(key: string): boolean {
  try {
    return window.sessionStorage.getItem(key) === "1";
  } catch {
    return fallback.get(key) ?? false;
  }
}

const serverSnapshot = () => false;

/**
 * A boolean kept in sessionStorage: it survives remounts and reloads for the
 * current tab, every component reading the same key stays in step, and the
 * server always renders false.
 */
export function useSessionFlag(key: string): [boolean, (on: boolean) => void] {
  const value = useSyncExternalStore(subscribe, () => read(key), serverSnapshot);
  const set = useCallback(
    (on: boolean) => {
      try {
        window.sessionStorage.setItem(key, on ? "1" : "0");
      } catch {
        fallback.set(key, on);
      }
      listeners.forEach((notify) => notify());
    },
    [key],
  );
  return [value, set];
}
