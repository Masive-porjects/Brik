"use client";

import { useSyncExternalStore } from "react";
import { isMobileShellEnabled } from "./mobileShellFlag";

/** A device that can hover with a precise pointer: a mouse or trackpad. */
const FINE_HOVER_QUERY = "(hover: hover) and (pointer: fine)";

function subscribe(onChange: () => void): () => void {
  const mql = window.matchMedia(FINE_HOVER_QUERY);
  mql.addEventListener("change", onChange);
  return () => mql.removeEventListener("change", onChange);
}

const getClientSnapshot = () => window.matchMedia(FINE_HOVER_QUERY).matches;
const alwaysTrue = () => true;
const subscribeToNothing = () => () => {};

/**
 * Whether hover tooltips (dock labels, preset info) may render. With the
 * mobile shell flag on, only on devices that hover with a fine pointer: on a
 * touch screen a tap fires hover and focus, and the tooltip sticks. With the
 * flag off it is always true and never touches matchMedia, so behavior stays
 * exactly as before. Renders true on the server.
 */
export function useHoverTooltips(): boolean {
  const enabled = isMobileShellEnabled();
  return useSyncExternalStore(
    enabled ? subscribe : subscribeToNothing,
    enabled ? getClientSnapshot : alwaysTrue,
    alwaysTrue,
  );
}
