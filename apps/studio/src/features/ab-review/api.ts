/**
 * Blind A/B batches (Bloque 5C B). Admin-only on the backend; the links are
 * presigned for 15 minutes, so the page reloads them on demand.
 */
import { apiRequest } from "@/adapters/api/client";
import { API_BASE } from "@/adapters/api/config";

export interface AbSide {
  side: string;
  url: string;
}

export interface AbPair {
  pair: string;
  title: string;
  lufs: number | null;
  /** Every version of the song, A, B, C… (Bloque 6 bench: original, Brik, Moi). */
  sides?: AbSide[];
  /** The 5C shape, kept by the backend for older clients. */
  a_url?: string | null;
  b_url?: string | null;
}

/** The pair's players, from `sides` or, for a 5C answer, from A and B. */
export function sidesOf(pair: AbPair): AbSide[] {
  if (pair.sides && pair.sides.length > 0) return pair.sides;
  return [
    { side: "A", url: pair.a_url ?? "" },
    { side: "B", url: pair.b_url ?? "" },
  ].filter((s) => s.url);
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
