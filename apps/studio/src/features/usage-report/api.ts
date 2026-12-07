/**
 * Beta usage report (Bloque 5C E): container seconds per user and job type.
 * Admin-only on the backend; it only measures, nothing is priced or limited.
 */
import { apiRequest } from "@/adapters/api/client";
import { API_BASE } from "@/adapters/api/config";

export type UsageKind = "master" | "stems" | "mix" | "album";

export interface UsageRow {
  user_id: string | null;
  kind: UsageKind;
  jobs: number;
  seconds: number;
  /** Of those, the work nobody asked for (presets rendered on upload). */
  auto_jobs: number;
  auto_seconds: number;
}

export interface UsageReportData {
  month: string;
  rows: UsageRow[];
  total_seconds: number;
}

export async function fetchUsage(month: string): Promise<UsageReportData> {
  const res = await apiRequest(`${API_BASE}/admin/usage?month=${encodeURIComponent(month)}`);
  return (await res.json()) as UsageReportData;
}
