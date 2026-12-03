"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  createProject,
  listProjects,
  type ProjectOut,
} from "@/adapters/api/client";

/**
 * Project list for the authenticated caller only.
 *
 * The backend scopes every row to `auth.uid()`, so no client-side user filter
 * is needed. The route mounts this hook under a keyed workspace (`key={user.id}`),
 * which gives every identity a fresh state tree. A generation id additionally
 * drops responses that resolve after a refresh or a manual clear.
 */
export interface ProjectLibrary {
  projects: ProjectOut[];
  loading: boolean;
  creating: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  create: (
    name: string,
    opts?: { bpm?: number; musicalKey?: string },
  ) => Promise<ProjectOut | null>;
  clear: () => void;
}

export function useProjectLibrary(
  userId: string | null,
  enabled: boolean = true,
): ProjectLibrary {
  const [projects, setProjects] = useState<ProjectOut[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Only touched from callbacks and effects, never during render.
  const generationRef = useRef(0);

  const clear = useCallback(() => {
    generationRef.current++;
    setProjects([]);
    setError(null);
    setLoading(false);
    setCreating(false);
  }, []);

  const refresh = useCallback(async () => {
    if (!enabled || !userId) {
      clear();
      return;
    }
    const generation = ++generationRef.current;
    setLoading(true);
    setError(null);
    try {
      const rows = await listProjects();
      if (generation !== generationRef.current) return;
      setProjects(rows);
    } catch (err) {
      if (generation !== generationRef.current) return;
      setError(err instanceof Error ? err.message : "Could not load projects");
    } finally {
      if (generation === generationRef.current) setLoading(false);
    }
  }, [clear, enabled, userId]);

  useEffect(() => {
    let active = true;
    // Starting the request in a microtask keeps the effect body free of
    // synchronous state updates while still running once per identity.
    queueMicrotask(() => {
      if (active) void refresh();
    });
    return () => {
      active = false;
    };
  }, [refresh]);

  const create = useCallback(
    async (
      name: string,
      opts?: { bpm?: number; musicalKey?: string },
    ): Promise<ProjectOut | null> => {
      if (!enabled || !userId) {
        setError("Sign in before creating a project");
        return null;
      }
      const generation = generationRef.current;
      setCreating(true);
      setError(null);
      try {
        const created = await createProject(name, opts);
        if (generation === generationRef.current) {
          setProjects((prev) => [created, ...prev.filter((p) => p.id !== created.id)]);
        }
        return created;
      } catch (err) {
        if (generation === generationRef.current) {
          setError(err instanceof Error ? err.message : "Could not create project");
        }
        return null;
      } finally {
        if (generation === generationRef.current) setCreating(false);
      }
    },
    [enabled, userId],
  );

  return { projects, loading, creating, error, refresh, create, clear };
}
