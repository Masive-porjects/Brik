import { createClient } from "@/lib/supabase/client";
import type { PaginationParams, PaginatedResult } from "@/shared/types/pagination";
import type {
  Track,
  AudioMetadata,
  TrackFilterStatus,
} from "../types";

/**
 * Extracts basic technical metadata from an audio file in the browser
 * using the Web Audio API.
 */
export async function extractAudioMetadata(file: File): Promise<AudioMetadata> {
  const format = file.name.split(".").pop()?.toLowerCase() || "wav";
  const fileSizeBytes = file.size;

  if (typeof window === "undefined") {
    return {
      duration: 0,
      sampleRate: 44100,
      channels: 2,
      format,
      fileSizeBytes,
    };
  }

  // Method 1: Decode via Web Audio API for exact sample rate and channels
  try {
    // Safari only exposes the vendor-prefixed AudioContext constructor.
    const AudioCtx =
      window.AudioContext ||
      (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (AudioCtx) {
      const ctx = new AudioCtx();
      const arrayBuffer = await file.arrayBuffer();
      const audioBuffer = await ctx.decodeAudioData(arrayBuffer);
      const duration = Number(audioBuffer.duration.toFixed(2));
      const sampleRate = audioBuffer.sampleRate;
      const channels = audioBuffer.numberOfChannels;
      await ctx.close();

      return {
        duration,
        sampleRate,
        channels,
        format,
        fileSizeBytes,
      };
    }
  } catch {
    // If decodeAudioData fails (e.g. browser codec restriction), fallback to HTMLAudioElement
  }

  // Method 2: HTMLAudioElement fallback for duration
  try {
    const objectUrl = URL.createObjectURL(file);
    const audio = new Audio();
    const duration = await new Promise<number>((resolve) => {
      audio.onloadedmetadata = () => {
        resolve(Number(audio.duration.toFixed(2)) || 0);
      };
      audio.onerror = () => resolve(0);
      audio.src = objectUrl;
    });
    URL.revokeObjectURL(objectUrl);

    return {
      duration,
      sampleRate: 44100,
      channels: 2,
      format,
      fileSizeBytes,
    };
  } catch {
    return {
      duration: 0,
      sampleRate: 44100,
      channels: 2,
      format,
      fileSizeBytes,
    };
  }
}

/** Prefijo con el que `tracks.storage_path` marca un original guardado en R2. */
export const R2_PATH_PREFIX = "r2:";

/**
 * Fetches user tracks with standardized server-side pagination, search and status filtering.
 */
export async function fetchUserTracks(
  userId: string,
  params?: PaginationParams & { filter?: TrackFilterStatus }
): Promise<PaginatedResult<Track>> {
  const supabase = createClient();
  const page = Math.max(1, params?.page ?? 1);
  const pageSize = Math.max(1, params?.pageSize ?? 10);
  const from = (page - 1) * pageSize;
  const to = from + pageSize - 1;

  let query = supabase
    .from("tracks")
    .select("*, masters(*)", { count: "exact" })
    .eq("user_id", userId)
    .order("created_at", { ascending: false });

  if (params?.search && params.search.trim()) {
    const s = params.search.trim();
    query = query.or(`title.ilike.%${s}%,original_filename.ilike.%${s}%`);
  }

  if (params?.filter === "draft") {
    query = query.neq("status", "completed");
  } else if (params?.filter === "completed") {
    query = query.eq("status", "completed");
  }

  const { data, count, error } = await query.range(from, to);

  if (error) {
    throw new Error(`Error fetching tracks: ${error.message}`);
  }

  const totalCount = count ?? 0;
  const totalPages = Math.max(1, Math.ceil(totalCount / pageSize));

  return {
    items: (data || []) as Track[],
    totalCount,
    page,
    pageSize,
    totalPages,
  };
}

/**
 * Creates a signed URL to stream or download an original audio file securely.
 */
export async function getOriginalSignedUrl(
  storagePath: string,
  expiresInSeconds = 3600
): Promise<string> {
  // An R2 original belongs to a project: the client names it by the project,
  // never by its storage key (Bloque 3B S7). Open it from the projects list.
  if (storagePath.startsWith(R2_PATH_PREFIX)) {
    throw new Error("This song is in your projects: open it from the projects list.");
  }

  // Filas legacy: siguen resolviéndose por Supabase Storage.
  const supabase = createClient();
  const { data, error } = await supabase.storage
    .from("audio-originals")
    .createSignedUrl(storagePath, expiresInSeconds);

  if (error || !data?.signedUrl) {
    throw new Error(`Error generating signed audio URL: ${error?.message || "Unknown"}`);
  }

  return data.signedUrl;
}

/**
 * Renames an existing track draft.
 */
export async function renameTrackDraft(
  trackId: string,
  draftName: string
): Promise<void> {
  const supabase = createClient();
  const { error } = await supabase
    .from("tracks")
    .update({
      draft_name: draftName,
      updated_at: new Date().toISOString(),
    })
    .eq("id", trackId);

  if (error) {
    console.error("Error renaming draft:", error);
    throw new Error(`Error renaming draft: ${error.message}`);
  }
}
/**
 * Fetches the user's most recent track for resume prompt.
 */
export async function fetchLatestUserTrack(userId: string): Promise<Track | null> {
  const supabase = createClient();
  const { data, error } = await supabase
    .from("tracks")
    .select("*, masters(*)", { count: "exact" })
    .eq("user_id", userId)
    .order("updated_at", { ascending: false })
    .limit(1)
    .maybeSingle();

  if (error) {
    console.error("Error fetching latest user track:", error);
    return null;
  }

  // Handle empty data: return null instead of causing render issues
  if (!data) {
    return null;
  }

  // Safe parsing: ensure masters is always an array using optional chaining
  // to avoid deserialization errors when the relation returns null/undefined
  const safeTrack: Track = {
    ...data,
    masters: data.masters ? (Array.isArray(data.masters) ? data.masters : [data.masters]) : undefined,
  };

  return safeTrack;
}

/**
 * Returns the total count of tracks owned by a user.
 */
export async function getUserTracksCount(userId: string): Promise<number> {
  try {
    const supabase = createClient();
    const { count, error } = await supabase
      .from("tracks")
      .select("id", { count: "exact", head: true })
      .eq("user_id", userId);

    if (error || count === null) return 0;
    return count;
  } catch {
    return 0;
  }
}

