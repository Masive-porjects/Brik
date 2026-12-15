"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { checkLicense } from "@/lib/api";

/**
 * - `checking`: the read is in flight.
 * - `licensed` / `unlicensed`: the backend answered (the only verdicts).
 * - `unavailable`: the read failed or timed out, so the license is unknown.
 *   It is retried in the background and never locks the studio.
 */
export type LicenseCheckStatus = "checking" | "licensed" | "unlicensed" | "unavailable";

/** How long the first check may keep the studio behind the "checking" screen. */
export const LICENSE_GRACE_MS = 1_500;
/** Background retry delays after consecutive failures; the last one repeats. */
export const LICENSE_RETRY_BACKOFF_MS = [2_000, 4_000, 8_000, 16_000, 30_000] as const;

/** Delay before the next background retry after `failures` consecutive failures. */
export function licenseRetryDelay(failures: number): number {
  const index = Math.min(Math.max(failures, 1), LICENSE_RETRY_BACKOFF_MS.length) - 1;
  return LICENSE_RETRY_BACKOFF_MS[index];
}

export interface LicenseStatusState {
  status: LicenseCheckStatus;
  /**
   * The grace window is over or a first check already settled: from then on
   * a pending check (a manual retry included) never hides the studio again.
   */
  graceExpired: boolean;
  /** Checks again now and restarts the backoff. */
  retry: () => void;
  /** The key was activated: stop checking and unlock. */
  markLicensed: () => void;
}

/**
 * Reads `/license/status` without ever blocking on it: each read is bounded
 * by `checkLicense`'s timeout, a failed or slow read becomes `unavailable`
 * and is retried with backoff, and a late answer still applies (a confirmed
 * `licensed: false` locks, exactly as before).
 */
export function useLicenseStatus(): LicenseStatusState {
  const [status, setStatus] = useState<LicenseCheckStatus>("checking");
  const [graceExpired, setGraceExpired] = useState(false);
  const failuresRef = useRef(0);
  const runIdRef = useRef(0);
  const controllerRef = useRef<AbortController | null>(null);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  /* Forgets the read in flight and the scheduled retry. */
  const cancelPending = useCallback(() => {
    runIdRef.current += 1;
    controllerRef.current?.abort();
    controllerRef.current = null;
    if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
    retryTimerRef.current = null;
  }, []);

  const start = useCallback(
    function startCheck() {
      cancelPending();
      const runId = runIdRef.current;
      const controller = new AbortController();
      controllerRef.current = controller;

      checkLicense({ signal: controller.signal })
        .then((res) => {
          if (runId !== runIdRef.current) return;
          controllerRef.current = null;
          failuresRef.current = 0;
          setGraceExpired(true);
          setStatus(res.licensed ? "licensed" : "unlicensed");
        })
        .catch(() => {
          if (runId !== runIdRef.current) return;
          controllerRef.current = null;
          failuresRef.current += 1;
          setGraceExpired(true);
          setStatus("unavailable");
          retryTimerRef.current = setTimeout(
            startCheck,
            licenseRetryDelay(failuresRef.current),
          );
        });
    },
    [cancelPending],
  );

  useEffect(() => {
    const grace = setTimeout(() => setGraceExpired(true), LICENSE_GRACE_MS);
    start();
    return () => {
      clearTimeout(grace);
      cancelPending();
    };
  }, [start, cancelPending]);

  const retry = useCallback(() => {
    failuresRef.current = 0;
    setStatus("checking");
    start();
  }, [start]);

  const markLicensed = useCallback(() => {
    cancelPending();
    failuresRef.current = 0;
    setGraceExpired(true);
    setStatus("licensed");
  }, [cancelPending]);

  return { status, graceExpired, retry, markLicensed };
}
