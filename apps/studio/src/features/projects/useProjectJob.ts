"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  getMasterJobStatus,
  getMixJobState,
  submitProjectMasterJob,
  submitProjectMixJob,
} from "@/adapters/api/client";

export type ProjectJobKind = "mix" | "master";
export type ProjectJobStatusValue = "idle" | "processing" | "completed" | "error";

/**
 * Submits and polls one project-native job at a time.
 *
 * Jobs belong to the project, not to the global session store: the id and the
 * poll URL returned by the backend are used verbatim. A synchronous ref guard
 * prevents two rapid clicks from creating two jobs, and a changed project id
 * resets the controller so a status from the previous project is never shown.
 */
export interface ProjectJobController {
  status: ProjectJobStatusValue;
  kind: ProjectJobKind | null;
  jobId: string | null;
  progress: number;
  stage: string | null;
  error: string | null;
  submitting: boolean;
  submit: (kind: ProjectJobKind) => Promise<void>;
  pollOnce: () => Promise<void>;
  reset: () => void;
}

const TERMINAL: ProjectJobStatusValue[] = ["completed", "error"];

function normalizeStatus(raw: string): ProjectJobStatusValue {
  if (raw === "completed" || raw === "succeeded") return "completed";
  if (raw === "error" || raw === "failed") return "error";
  return "processing";
}

export function useProjectJob(
  projectId: string | null,
  enabled: boolean = true,
): ProjectJobController {
  const [status, setStatus] = useState<ProjectJobStatusValue>("idle");
  const [kind, setKind] = useState<ProjectJobKind | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [progress, setProgress] = useState(0);
  const [stage, setStage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Refs are only read or written from callbacks and effects, never in render.
  const submitInFlightRef = useRef(false);
  const pollInFlightRef = useRef(false);
  const mountedRef = useRef(false);

  const reset = useCallback(() => {
    submitInFlightRef.current = false;
    setStatus("idle");
    setKind(null);
    setJobId(null);
    setProgress(0);
    setStage(null);
    setError(null);
    setSubmitting(false);
  }, []);

  useEffect(() => {
    // The initial mount already starts from an empty controller.
    if (!mountedRef.current) {
      mountedRef.current = true;
      return;
    }
    let active = true;
    queueMicrotask(() => {
      if (active) reset();
    });
    return () => {
      active = false;
    };
  }, [projectId, reset]);

  const submit = useCallback(
    async (nextKind: ProjectJobKind) => {
      if (!enabled || !projectId) {
        setError("Load a project before running a job");
        return;
      }
      if (submitInFlightRef.current || jobId) return;
      submitInFlightRef.current = true;
      setSubmitting(true);
      setError(null);
      try {
        const accepted =
          nextKind === "mix"
            ? await submitProjectMixJob(projectId, undefined)
            : await submitProjectMasterJob(projectId, undefined);
        setKind(nextKind);
        setJobId(accepted.jobId);
        setStatus("processing");
        setProgress(0);
        setStage(null);
      } catch (err) {
        setStatus("error");
        setError(err instanceof Error ? err.message : "Job could not be submitted");
      } finally {
        submitInFlightRef.current = false;
        setSubmitting(false);
      }
    },
    [enabled, jobId, projectId],
  );

  const pollOnce = useCallback(async () => {
    if (!jobId || !kind) return;
    if (pollInFlightRef.current) return;
    pollInFlightRef.current = true;
    try {
      if (kind === "mix") {
        const state = await getMixJobState(jobId);
        setStatus(normalizeStatus(String(state.status)));
        setProgress(typeof state.progress === "number" ? state.progress : 0);
        setStage(state.stage ?? null);
        setError(state.error ?? null);
      } else {
        const state = await getMasterJobStatus(jobId);
        setStatus(normalizeStatus(String(state.status)));
        setProgress(typeof state.progress === "number" ? state.progress : 0);
        setStage(null);
        setError(state.error ?? null);
      }
    } catch (err) {
      setStatus("error");
      setError(err instanceof Error ? err.message : "Job status could not be read");
    } finally {
      pollInFlightRef.current = false;
    }
  }, [jobId, kind]);

  useEffect(() => {
    if (!jobId || TERMINAL.includes(status)) return;
    const timer = setInterval(() => void pollOnce(), 1500);
    return () => clearInterval(timer);
  }, [jobId, pollOnce, status]);

  useEffect(() => () => {
    submitInFlightRef.current = false;
    pollInFlightRef.current = false;
  }, []);

  return {
    status,
    kind,
    jobId,
    progress,
    stage,
    error,
    submitting,
    submit,
    pollOnce,
    reset,
  };
}
