"use client";

import { useContext } from "react";
import { AuthContext } from "../context/authContextValue";

export interface FullAccessState {
  /** Admin: AI features and audio downloads. */
  hasFullAccess: boolean;
  /** The session or profile is still loading: the role is not known yet. */
  loading: boolean;
}

/** Full access plus whether the role is still loading (see `useHasFullAccess`). */
export function useFullAccessState(): FullAccessState {
  const auth = useContext(AuthContext);
  return { hasFullAccess: auth?.isAdmin === true, loading: auth?.isLoading === true };
}

/**
 * Whether the signed-in user has full access: AI features and audio downloads
 * (role gating S2/S3). True for admin; false for a common user,
 * an anonymous visitor, while the role loads, and outside an `AuthProvider`.
 *
 * This only hides UI. The backend and the `/voz/*` route handlers enforce the
 * same rule on their own.
 */
export function useHasFullAccess(): boolean {
  return useFullAccessState().hasFullAccess;
}
