"use client";

/**
 * Brik IA proposal lifecycle in the studio (Bloque 5, R3/R4).
 *
 * Load the project's latest proposal (or ask for one), then let the user
 * approve, adjust or discard it. Nothing runs before approval. Approving runs
 * the existing DSP endpoints in order — stems (only when the proposal mixes
 * first and the project has none), the mix job, then the master — and keeps
 * the decision and the result on the project.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import type { MasteringParameters, SessionData } from "@/adapters/api/client";
import { projectStateToSession, type StudioBackend } from "@/features/mastering/studioBackend";
import {
  checkpointBrikRecommendation,
  createBrikRecommendation,
  undoBrikRecommendation,
  decideBrikRecommendation,
  latestBrikRecommendation,
  type BrikRecommendationRecord,
  type BrikRecommendationResult,
  type BrikCreateBody,
} from "./api";
import { brikMasterParams, brikMixOptions } from "./applyRecommendation";

export type BrikPhase =
  | "idle"
  | "loading"
  | "ready"
  | "splitting"
  | "mixing"
  | "mastering"
  | "done"
  | "error";

export const MIX_POLL_MS = 2000;
export const MIX_TIMEOUT_MS = 15 * 60 * 1000;

export interface BrikRecommendationDeps {
  projectId: string | null;
  enabled: boolean;
  /** Ask for a proposal when the project has none yet. */
  autoCreate: boolean;
  /** The analysis is there: a proposal can be measured. */
  analysisReady: boolean;
  studio: StudioBackend | null;
  runBrikMaster: (
    params: MasteringParameters,
    presetId: string,
    source: "original" | "mix",
  ) => Promise<SessionData | null>;
  onMixSettled: () => Promise<void> | void;
  /** Load the proposal into the controls without running anything. */
  onAdjust: (params: MasteringParameters, presetId: string) => void;
  /** "Deshacer" (5C C2): the studio shows the version the backend restored. */
  onRestored?: (session: SessionData) => void;
  /** The studio's current master: after Adjust, the next one the user
   *  renders is kept as the proposal's result. */
  currentMaster?: {
    session: SessionData | null;
    presetId: string | null;
    source: "original" | "mix";
    processing: boolean;
  };
  sleep?: (ms: number) => Promise<void>;
}

const defaultSleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

const BRIK_PRESETS: readonly string[] = [
  "universal", "fuego", "claridad", "cinta", "natural", "espacial", "cinematico", "empuje",
];

/** What tells one rendered master from another (null: no master yet). */
function masterKey(session: SessionData | null, presetId: string | null): string | null {
  const metrics = session?.master_result ?? null;
  const report = session?.mastering_report ?? null;
  const lufs = metrics?.integrated_lufs ?? report?.lufs_i;
  if (lufs === undefined || lufs === null) return null;
  return JSON.stringify([presetId, lufs, metrics?.true_peak_db ?? report?.true_peak_dbtp ?? null]);
}

/** The master's measured loudness, from the session the master returned. */
export function resultFromSession(
  session: SessionData,
  presetId: BrikRecommendationResult["preset_id"],
  source: "original" | "mix",
): BrikRecommendationResult {
  const metrics = session.master_result ?? null;
  const report = session.mastering_report ?? null;
  return {
    preset_id: presetId,
    source,
    integrated_lufs: metrics?.integrated_lufs ?? report?.lufs_i ?? null,
    true_peak_db: metrics?.true_peak_db ?? report?.true_peak_dbtp ?? null,
    limiter_ceiling_db: metrics?.limiter_ceiling_db ?? null,
    completed_at: new Date().toISOString(),
  };
}

export function useBrikRecommendation(deps: BrikRecommendationDeps) {
  const [record, setRecord] = useState<BrikRecommendationRecord | null>(null);
  const [phase, setPhase] = useState<BrikPhase>("idle");
  const [progress, setProgress] = useState(0);
  // "Masterizar igual" is running or ran in this visit; a kept result from
  // the original on a mix-first proposal says the same after a reload.
  const [skipRun, setMixSkipped] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const depsRef = useRef(deps);
  depsRef.current = deps;
  // The project whose latest proposal has been read, and the one a proposal
  // is being (or was) asked for: each happens once per project.
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const createdFor = useRef<string | null>(null);

  const { projectId, enabled, autoCreate, analysisReady } = deps;

  // Another project: forget the previous one's proposal (adjusted during
  // render, React's pattern for state derived from props).
  // The load below then starts from "loading" without a setState in it.
  const loadKey = enabled && projectId ? projectId : null;
  const [trackedKey, setTrackedKey] = useState<string | null>(null);
  if (trackedKey !== loadKey) {
    setTrackedKey(loadKey);
    setRecord(null);
    setPhase(loadKey ? "loading" : "idle");
    setError(null);
    setMixSkipped(false);
  }
  const mixSkipped =
    skipRun ||
    (record?.recommendation.route === "mix_then_master" && record.result?.source === "original");

  // Read the latest proposal once per project. Opening or closing the card
  // never reloads it, so a run in progress is never overwritten.
  useEffect(() => {
    if (!enabled || !projectId) return;
    let alive = true;
    latestBrikRecommendation(projectId)
      .then((latest) => {
        if (!alive) return;
        setRecord(latest);
        setPhase(latest ? (latest.result ? "done" : "ready") : "idle");
        setLoadedFor(projectId);
      })
      .catch((err: unknown) => {
        if (!alive) return;
        setError(err instanceof Error ? err.message : String(err));
        setPhase("error");
      });
    return () => {
      alive = false;
    };
  }, [enabled, projectId]);

  // Ask for a proposal when the project has none, the card is open and the
  // analysis is there (whichever comes last).
  useEffect(() => {
    if (!enabled || !projectId || loadedFor !== projectId || record) return;
    if (!autoCreate || !analysisReady || createdFor.current === projectId) return;
    createdFor.current = projectId;
    setPhase("loading");
    createBrikRecommendation(projectId)
      .then((created) => {
        if (depsRef.current.projectId !== projectId) return;
        setRecord(created);
        setPhase("ready");
      })
      .catch((err: unknown) => {
        if (depsRef.current.projectId !== projectId) return;
        createdFor.current = null;
        setError(err instanceof Error ? err.message : String(err));
        setPhase("error");
      });
  }, [enabled, projectId, loadedFor, record, autoCreate, analysisReady]);

  const decide = useCallback(
    async (
      body: Parameters<typeof decideBrikRecommendation>[2],
    ): Promise<BrikRecommendationRecord | null> => {
      const { projectId: pid } = depsRef.current;
      const current = record;
      if (!pid || !current) return null;
      const saved = await decideBrikRecommendation(pid, current.id, body);
      setRecord(saved);
      return saved;
    },
    [record],
  );

  const runMix = useCallback(async (): Promise<boolean> => {
    const { studio, onMixSettled, sleep = defaultSleep } = depsRef.current;
    const rec = record?.recommendation;
    const options = rec ? brikMixOptions(rec) : null;
    if (!studio || !options) return true;

    const stems = await studio.stems().catch(() => [] as string[]);
    if (stems.length === 0) {
      setPhase("splitting");
      await studio.splitStems();
    }
    setPhase("mixing");
    setProgress(0);
    const accepted = await studio.submitMix(options);
    const started = Date.now();
    for (;;) {
      await sleep(MIX_POLL_MS);
      const state = await studio.mixJobState(accepted.job_id);
      setProgress(state.progress ?? 0);
      if (state.status === "completed") break;
      if (state.status === "error") throw new Error(state.error || "mix failed");
      if (Date.now() - started > MIX_TIMEOUT_MS) throw new Error("mix timed out");
    }
    await onMixSettled();
    return true;
  }, [record]);

  /** Approve: run what the proposal says, then keep the result.
   *  `masterOnly` is "Masterizar igual" (Bloque 5B, IA1): a mix-first proposal
   *  mastered straight from the original, skipping the stems and the mix. */
  const approve = useCallback(async (options: { masterOnly?: boolean } = {}) => {
    const rec = record?.recommendation;
    if (!rec) return;
    setError(null);
    try {
      // "Deshacer" needs the version before the plan (5C C2): without the
      // checkpoint nothing runs, so there is always a way back.
      const pid = depsRef.current.projectId;
      if (pid && record) await checkpointBrikRecommendation(pid, record.id);
      await decide({ decision: "approved" });
      const mixed = !options.masterOnly && rec.route === "mix_then_master" && rec.mix !== null;
      setMixSkipped(Boolean(options.masterOnly));
      if (mixed) await runMix();
      setPhase("mastering");
      const source = mixed ? "mix" : "original";
      const session = await depsRef.current.runBrikMaster(
        brikMasterParams(rec),
        rec.master.preset_id,
        source,
      );
      if (!session) throw new Error("master failed");
      await decide({ result: resultFromSession(session, rec.master.preset_id, source) });
      setPhase("done");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setPhase("error");
    }
  }, [record, decide, runMix]);

  /** Adjust: load the proposed values into the controls; nothing runs. */
  const adjust = useCallback(async () => {
    const rec = record?.recommendation;
    if (!rec || !record) return;
    const { projectId: pid } = depsRef.current;
    try {
      // Like approve: the version before the user's renders is kept first,
      // so "Deshacer" also works after an adjusted proposal (5C C2).
      if (pid) await checkpointBrikRecommendation(pid, record.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return;
    }
    depsRef.current.onAdjust(brikMasterParams(rec), rec.master.preset_id);
    try {
      await decide({ decision: "adjusted" });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [record, decide]);

  /** Discard: keep the decision; nothing runs. */
  const discard = useCallback(async () => {
    try {
      await decide({ decision: "discarded" });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [decide]);

  /** Ask for a fresh proposal (after a discard or a new mix), or one from
   *  what the user corrected in "Lo que escuché" (5C C1: genre and mix
   *  state; the project keeps both). */
  const refresh = useCallback(async (body?: BrikCreateBody) => {
    const { projectId: pid } = depsRef.current;
    if (!pid) return;
    setPhase("loading");
    setError(null);
    setMixSkipped(false);
    try {
      const created = body
        ? await createBrikRecommendation(pid, undefined, body)
        : await createBrikRecommendation(pid);
      setRecord(created);
      setPhase("ready");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setPhase("error");
    }
  }, []);

  // Adjusted proposal: keep the first master the user renders afterwards
  // (the one on screen when the proposal became "adjusted" does not count).
  const adjustedBaseline = useRef<{ id: string; key: string | null } | null>(null);
  const current = deps.currentMaster;
  const currentKey = current ? masterKey(current.session, current.presetId) : null;
  useEffect(() => {
    if (!record || record.decision !== "adjusted" || record.result || !current) {
      adjustedBaseline.current = null;
      return;
    }
    if (adjustedBaseline.current?.id !== record.id) {
      adjustedBaseline.current = { id: record.id, key: currentKey };
      return;
    }
    if (current.processing || !currentKey || currentKey === adjustedBaseline.current.key) return;
    const { session, presetId, source } = current;
    if (!session || !presetId || !BRIK_PRESETS.includes(presetId)) return;
    adjustedBaseline.current = { id: record.id, key: currentKey };
    decide({
      result: resultFromSession(session, presetId as BrikRecommendationResult["preset_id"], source),
    }).catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)));
  }, [record, current, currentKey, decide]);

  /** "Deshacer" (5C C2): back to the project's version before the plan. */
  const undo = useCallback(async () => {
    const { projectId: pid, onRestored } = depsRef.current;
    if (!pid || !record) return;
    setError(null);
    try {
      const { record: saved, state } = await undoBrikRecommendation(pid, record.id);
      setRecord(saved);
      onRestored?.(projectStateToSession(state));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [record]);

  /** "Es correcto" in "Lo que escuché" (5C C1): kept on the proposal. */
  const confirmHeard = useCallback(async () => {
    try {
      await decide({ confirm_heard: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [decide]);

  return { record, phase, progress, error, mixSkipped, approve, adjust, discard, refresh, confirmHeard, undo };
}
