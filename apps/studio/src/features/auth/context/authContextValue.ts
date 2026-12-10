"use client";

import { createContext } from "react";
import type { AuthContextType } from "../types";

/**
 * The auth context object, kept apart from `AuthProvider` so light consumers
 * (`useHasFullAccess`) do not pull the Supabase client and the audio engine.
 */
export const AuthContext = createContext<AuthContextType | undefined>(undefined);
