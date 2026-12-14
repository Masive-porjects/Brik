"use client";

import { useMemo } from "react";
import { useFeatures } from "@/shared/hooks/useFeatures";
import { DOCK_MODULES, type DockModuleDef } from "./types";

/**
 * The studio modules the navigator shows, in dock order, after feature flags.
 * Shared by the desktop ModuleDock and the mobile bottom bar so both list the
 * same modules.
 */
export function useDockModules(): DockModuleDef[] {
  const { filterDockModules } = useFeatures();
  return useMemo(() => filterDockModules(DOCK_MODULES), [filterDockModules]);
}
