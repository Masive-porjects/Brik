"use client";

import { useCallback, useSyncExternalStore } from "react";

/**
 * What the browser lets this page do about installing the app:
 * - `checking`: server render / not measured yet.
 * - `prompt`: Chrome, Edge or Samsung Internet offered `beforeinstallprompt`;
 *   `promptInstall()` opens the browser's own install dialog.
 * - `ios`: iPhone/iPad, which has no prompt API (Share → Add to Home Screen).
 * - `installed`: running as the installed app, or `appinstalled` fired.
 * - `unsupported`: no prompt offered (other browsers, or the prompt was
 *   already used and the browser has not offered a new one).
 *
 * A web page can never install the app by itself; it can only open the
 * install prompt the browser offers.
 */
export type InstallStatus = "checking" | "prompt" | "ios" | "installed" | "unsupported";
export type InstallOutcome = "accepted" | "dismissed" | "unavailable";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

let deferredPrompt: BeforeInstallPromptEvent | null = null;
let installedNow = false;
const listeners = new Set<() => void>();

const notify = () => listeners.forEach((listener) => listener());

function onBeforeInstallPrompt(event: Event) {
  // Keep the event so the install can be offered from our own button.
  event.preventDefault();
  deferredPrompt = event as BeforeInstallPromptEvent;
  notify();
}

function onAppInstalled() {
  installedNow = true;
  deferredPrompt = null;
  notify();
}

// Listen as soon as the module loads: the browser may fire the event before
// any component that reads it has mounted.
if (typeof window !== "undefined") {
  window.addEventListener("beforeinstallprompt", onBeforeInstallPrompt);
  window.addEventListener("appinstalled", onAppInstalled);
}

function isStandalone(): boolean {
  const iosStandalone = (navigator as Navigator & { standalone?: boolean }).standalone === true;
  return iosStandalone || window.matchMedia("(display-mode: standalone)").matches;
}

function isIOS(): boolean {
  if (/iPad|iPhone|iPod/.test(navigator.userAgent)) return true;
  // iPadOS asks for desktop sites and reports itself as a Mac; a real Mac has no touch.
  return navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1;
}

function getSnapshot(): InstallStatus {
  if (installedNow || isStandalone()) return "installed";
  if (deferredPrompt) return "prompt";
  if (isIOS()) return "ios";
  return "unsupported";
}

const getServerSnapshot = (): InstallStatus => "checking";

function subscribe(onChange: () => void): () => void {
  listeners.add(onChange);
  return () => listeners.delete(onChange);
}

/** Shared install state for the landing QR card and the /instalar page. */
export function useInstallPrompt(): {
  status: InstallStatus;
  promptInstall: () => Promise<InstallOutcome>;
} {
  const status = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);

  const promptInstall = useCallback(async (): Promise<InstallOutcome> => {
    const event = deferredPrompt;
    if (!event) return "unavailable";
    await event.prompt();
    const { outcome } = await event.userChoice;
    // A prompt event works once; the browser offers a new one later if it can.
    deferredPrompt = null;
    if (outcome === "accepted") installedNow = true;
    notify();
    return outcome;
  }, []);

  return { status, promptInstall };
}
