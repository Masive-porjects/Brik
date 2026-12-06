/**
 * Blind A/B batches (Bloque 5C B). Admin-only on the backend; the links are
 * presigned for 15 minutes, so the page reloads them on demand.
 */
import { apiRequest } from "@/adapters/api/client";
import { API_BASE } from "@/adapters/api/config";

export interface AbPair {
  pair: string;
  title: string;
  lufs: number | null;
  a_url: string;
  b_url: string;
}

export interface AbBatch {
  batch: string;
  expires_in: number;
  pairs: AbPair[];
}

export async function fetchAbBatch(batch: string): Promise<AbBatch> {
  const res = await apiRequest(`${API_BASE}/ab/${encodeURIComponent(batch)}`);
  return (await res.json()) as AbBatch;
}
