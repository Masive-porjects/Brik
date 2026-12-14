"use client";

import { useSyncExternalStore } from "react";
import { isMobileShellEnabled } from "./mobileShellFlag";

/**
 * Mobile context: phone-sized viewport (below the Tailwind md breakpoint) or a
 * touch-first device. A comma in a media query means OR.
 */
const MOBILE_CONTEXT_QUERY = "(max-width: 767px), (pointer: coarse)";


function subscribe(onChange: () => void): () => void {
  const mql = window.matchMedia(MOBILE_CONTEXT_QUERY);
  mql.addEventListener("change", onChange);
  return () => mql.removeEventListener("change", onChange);
}

const getClientSnapshot = () => window.matchMedia(MOBILE_CONTEXT_QUERY).matches;
const getServerSnapshot = () => false;

const subscribeToNothing = () => () => {};
const alwaysFalse = () => false;

/**
 * True only when the mobile shell flag is on AND the device is in a mobile
 * context. Follows viewport and pointer changes; renders false on the server.
 * With the flag off it never touches matchMedia, so desktop and production
 * behave exactly as before.
 */
export function useMobileShell(): boolean {
  const enabled = isMobileShellEnabled();
  return useSyncExternalStore(
    enabled ? subscribe : subscribeToNothing,
    enabled ? getClientSnapshot : alwaysFalse,
    getServerSnapshot,
  );
}
