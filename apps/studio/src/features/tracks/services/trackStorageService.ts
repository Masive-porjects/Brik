import { createClient } from "@/lib/supabase/client";
import {
  createProject,
  presignAsset,
  completeAsset,
  getAssetDownloadUrl,
} from "@/adapters/api/client";
import type { PaginationParams, PaginatedResult } from "@/shared/types/pagination";
import type {
  Track,
  CreateTrackInput,
  AudioMetadata,
  MasterRecord,
  CreateMasterInput,
  StoredMasteringParams,
  TrackFilterStatus,
  TrackEventType,
  TrackEvent,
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

/** Envuelve un `r2_key` en el `storage_path` que espera `public.tracks`. */
export function toR2StoragePath(r2Key: string): string {
  return `${R2_PATH_PREFIX}${r2Key}`;
}

/**
 * Extrae `project_id` y `asset_id` de un `r2_key` determinista.
 *
 * Formato: `projects/{project_id}/{kind}/{asset_id}.{ext}`. Devuelve `null` en
 * vez de lanzar porque un `storage_path` corrupto en la base no debe tumbar la
 * lista de la librería; el llamador decide qué hacer con el nulo.
 */
export function parseR2Key(
  r2Key: string
): { projectId: string; assetId: string } | null {
  const parts = r2Key.split("/");
  if (parts.length < 4 || parts[0] !== "projects") return null;
  const projectId = parts[1];
  const file = parts[3];
  const assetId = file.includes(".")
    ? file.slice(0, file.lastIndexOf("."))
    : file;
  if (!projectId || !assetId) return null;
  return { projectId, assetId };
}

/** SHA-256 en hex del archivo, para `audio_assets.media_hash`. */
async function sha256Hex(file: File): Promise<string> {
  const buffer = await file.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}

/** Resultado de subir un original al flujo nuevo de R2. */
export interface UploadOriginalResult {
  /** Valor para `public.tracks.storage_path`, con prefijo `r2:`. */
  storagePath: string;
  /** Proyecto creado como contenedor del asset. */
  projectId: string;
  /** Fila de `audio_assets` que representa el original. */
  assetId: string;
  /** Nombre original tal cual quedó guardado en la base. */
  originalFilename: string;
}

/**
 * Guarda el original directo en R2: presign → PUT → PATCH.
 *
 * Reemplaza la copia en Supabase Storage del flujo de tracks. La clave de R2 es
 * determinista (`projects/{project_id}/{kind}/{asset_id}.{ext}`), así que el
 * nombre legible vive únicamente en `audio_assets.original_filename` y la UI lo
 * lee de ahí: la base es la fuente de verdad del nombre.
 *
 * El PUT reusa el `Content-Type` exacto con el que se firmó el presign; si
 * difiere, R2 rechaza la firma.
 */
export async function uploadOriginalToR2(
  file: File,
  meta?: AudioMetadata,
  opts?: { projectName?: string; signal?: AbortSignal }
): Promise<UploadOriginalResult> {
  const contentType = file.type || "audio/wav";
  const projectName =
    opts?.projectName || file.name.replace(/\.[^/.]+$/, "") || "Proyecto";

  const project = await createProject(projectName);

  const presigned = await presignAsset(project.id, {
    kind: "original",
    originalFilename: file.name,
    contentType,
  });

  const put = await fetch(presigned.putUrl, {
    method: "PUT",
    headers: { "Content-Type": contentType },
    body: file,
    signal: opts?.signal,
  });
  if (!put.ok) {
    throw new Error(`Error subiendo el audio a R2 (HTTP ${put.status})`);
  }

  const mediaHash = await sha256Hex(file);
  await completeAsset(project.id, presigned.assetId, {
    durationSeconds: meta?.duration,
    sampleRate: meta?.sampleRate,
    channels: meta?.channels,
    format: meta?.format,
    sizeBytes: file.size,
    mediaHash,
  });

  return {
    storagePath: toR2StoragePath(presigned.r2Key),
    projectId: project.id,
    assetId: presigned.assetId,
    originalFilename: file.name,
  };
}

/**
 * Creates a track record in the public.tracks table with complete audio metadata.
 */
export async function createTrackRecord(
  userId: string,
  input: CreateTrackInput
): Promise<Track> {
  const supabase = createClient();
  const row = {
    id: input.id,
    user_id: userId,
    title: input.title,
    original_filename: input.original_filename,
    storage_path: input.storage_path,
    file_size_bytes: input.file_size_bytes,
    duration_seconds: input.duration_seconds ?? null,
    sample_rate: input.sample_rate ?? null,
    channels: input.channels ?? null,
    format: input.format ?? null,
    status: input.status ?? "uploaded",
    draft_parameters: input.draft_parameters ?? null,
    active_preset: input.active_preset ?? null,
  };

  // Idempotent upsert on the client-generated id: a retried upload (network
  // hiccup, refresh mid-upload) must not fail on the unique constraint.
  const upsert = () =>
    supabase
      .from("tracks")
      .upsert(row, { onConflict: "id" })
      .select()
      .single();

  let { data, error } = await upsert();

  if (error) {
    // One retry absorbs transient network/PostgREST failures.
    await new Promise((r) => setTimeout(r, 600));
    ({ data, error } = await upsert());
  }

  if (error) {
    throw new Error(`Error saving track record: ${error.message}`);
  }

  return data as Track;
}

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
    .eq("masters.status", "completed")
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
  // Los originales nuevos viven en R2: el backend firma la descarga y aplica su
  // propia expiración, así que `expiresInSeconds` no viaja en esta rama.
  if (storagePath.startsWith(R2_PATH_PREFIX)) {
    const parsed = parseR2Key(storagePath.slice(R2_PATH_PREFIX.length));
    if (!parsed) {
      throw new Error(`Ruta de R2 inválida en storage_path: ${storagePath}`);
    }
    const download = await getAssetDownloadUrl(parsed.projectId, parsed.assetId);
    return download.downloadUrl;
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
 * Deletes a track record, its original audio, and all associated master files.
 */
export async function deleteTrack(
  trackId: string,
  storagePath: string
): Promise<void> {
  const supabase = createClient();

  // 1. Fetch any master files to remove from storage
  const { data: masters } = await supabase
    .from("masters")
    .select("storage_path")
    .eq("track_id", trackId);

  if (masters && masters.length > 0) {
    const masterPaths = masters.map((m: { storage_path: string }) => m.storage_path).filter(Boolean);
    const originalsPaths = masterPaths
      .filter((p: string) => p.startsWith("audio-originals:"))
      .map((p: string) => p.replace("audio-originals:", ""));
    const directPaths = masterPaths.filter((p: string) => !p.startsWith("audio-originals:"));

    if (originalsPaths.length > 0) {
      await supabase.storage.from("audio-originals").remove(originalsPaths);
    }
    if (directPaths.length > 0) {
      await supabase.storage.from("audio-masters").remove(directPaths);
    }
  }

  // 2. Delete original audio file. Los originales en R2 no se borran desde acá
  //    (todavía no hay endpoint de borrado): se omite la llamada a Supabase en
  //    vez de intentar remover una clave que no existe en ese bucket.
  if (storagePath && !storagePath.startsWith(R2_PATH_PREFIX)) {
    const cleanOrig = storagePath.replace(/^audio-originals:/, "");
    await supabase.storage.from("audio-originals").remove([cleanOrig]);
  }

  // 3. Delete track record (cascades to public.masters)
  const { error } = await supabase.from("tracks").delete().eq("id", trackId);
  if (error) {
    throw new Error(`Error deleting track record: ${error.message}`);
  }
}

/**
 * Updates a track's processing status.
 */
export async function updateTrackStatus(
  trackId: string,
  status: Track["status"]
): Promise<void> {
  const supabase = createClient();
  const { error } = await supabase
    .from("tracks")
    .update({ status, updated_at: new Date().toISOString() })
    .eq("id", trackId);

  if (error) {
    console.error("Error updating track status:", error);
  }
}

/**
 * Saves non-destructive draft parameters and active preset in real time.
 */
export async function saveTrackDraft(
  trackId: string,
  draftParameters: StoredMasteringParams,
  activePreset: string | null = null,
  draftName?: string | null
): Promise<void> {
  const supabase = createClient();
  const updatePayload: Record<string, unknown> = {
    draft_parameters: draftParameters,
    active_preset: activePreset,
    updated_at: new Date().toISOString(),
  };
  if (draftName !== undefined) {
    updatePayload.draft_name = draftName;
  }
  const { error } = await supabase
    .from("tracks")
    .update(updatePayload)
    .eq("id", trackId);

  if (error) {
    console.error("Error saving draft parameters:", error);
    throw new Error(`Error saving draft: ${error.message}`);
  }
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
 * Clears draft parameters when a master is finalized or reset.
 */
export async function clearTrackDraft(
  trackId: string,
  markCompleted = true
): Promise<void> {
  const supabase = createClient();
  const updateData: Record<string, unknown> = {
    draft_parameters: null,
    active_preset: null,
    updated_at: new Date().toISOString(),
  };
  if (markCompleted) {
    updateData.status = "completed";
  }
  const { error } = await supabase
    .from("tracks")
    .update(updateData)
    .eq("id", trackId);

  if (error) {
    console.error("Error clearing track draft:", error);
    throw new Error(`Error clearing draft: ${error.message}`);
  }
}

/**
 * Uploads a consolidated master render to Supabase Storage.
 * Attempts upload to the audio-masters bucket first.
 * If that fails (e.g. missing RLS policy or unconfigured bucket), seamlessly
 * falls back to audio-originals under the user's isolated folder where RLS is already verified.
 */
export async function uploadMasterAudio(
  userId: string,
  trackId: string,
  fileOrBlob: Blob | File,
  format = "wav"
): Promise<{ storagePath: string }> {
  const supabase = createClient();
  const now = new Date();
  const currentYear = now.getFullYear().toString();
  const currentMonth = (now.getMonth() + 1).toString().padStart(2, "0"); // 1-12 -> 01-12
  // Ruta estructurada: ${userId}/${currentYear}/${currentMonth}/${trackId}/${fileName}
  const storagePath = `${userId}/${currentYear}/${currentMonth}/${trackId}/master_${Date.now()}.${format}`;

  // 1. Primary: Try dedicated audio-masters bucket
  try {
    const { data, error } = await supabase.storage
      .from("audio-masters")
      .upload(storagePath, fileOrBlob, {
        cacheControl: "3600",
        upsert: true,
        contentType: format === "mp3" ? "audio/mpeg" : `audio/${format}`,
      });

    if (!error && data?.path) {
      return { storagePath: data.path };
    }

    console.warn(
      "[Storage Notice] audio-masters upload failed, attempting fallback to audio-originals:",
      error?.message
    );
  } catch (err) {
    console.warn("[Storage Notice] audio-masters bucket unavailable, fallback to audio-originals:", err);
  }

  // 2. Resilient Fallback: audio-originals under user folder to bypass missing audio-masters RLS
  // Usamos la misma estructura de ruta coherente
  const fallbackPath = `${userId}/masters/${trackId}_master_${Date.now()}.${format}`;
  const { data: fallbackData, error: fallbackError } = await supabase.storage
    .from("audio-originals")
    .upload(fallbackPath, fileOrBlob, {
      cacheControl: "3600",
      upsert: true,
      contentType: format === "mp3" ? "audio/mpeg" : `audio/${format}`,
    });

  if (fallbackError) {
    throw new Error(`Error uploading master to Supabase Storage: ${fallbackError.message}`);
  }

  // Store with prefix so getMasterSignedUrl knows which bucket to read
  return { storagePath: `audio-originals:${fallbackData.path}` };
}

/**
 * Creates an auditable master record in public.masters.
 */
export async function createMasterRecord(
  userId: string,
  input: CreateMasterInput
): Promise<MasterRecord> {
  const supabase = createClient();
  const insertPayload: Record<string, unknown> = {
    id: input.id,
    track_id: input.track_id,
    user_id: userId,
    storage_path: input.storage_path,
    format: input.format,
    file_size_bytes: input.file_size_bytes,
    integrated_lufs: input.integrated_lufs ?? null,
    true_peak_db: input.true_peak_db ?? null,
    parameters_applied: input.parameters_applied ?? {},
    preset_name: input.preset_name ?? null,
    status: input.status ?? "completed",
  };
  if (input.name) {
    insertPayload.name = input.name;
  }

  const { data, error } = await supabase
    .from("masters")
    .insert(insertPayload)
    .select()
    .single();

  if (error) {
    throw new Error(`Error creating master record: ${error.message}`);
  }

  return data as MasterRecord;
}

/**
 * Generates a signed URL to stream or download a consolidated master.
 * Handles paths residing in either audio-masters or fallback audio-originals.
 */
export async function getMasterSignedUrl(
  storagePath: string,
  expiresInSeconds = 3600
): Promise<string> {
  const supabase = createClient();

  // If path was saved in fallback audio-originals
  if (storagePath.startsWith("audio-originals:")) {
    const cleanPath = storagePath.replace(/^audio-originals:/, "");
    const { data, error } = await supabase.storage
      .from("audio-originals")
      .createSignedUrl(cleanPath, expiresInSeconds);

    if (error || !data?.signedUrl) {
      throw new Error(`Error generating signed master URL: ${error?.message || "Unknown"}`);
    }
    return data.signedUrl;
  }

  // Primary: audio-masters
  const { data, error } = await supabase.storage
    .from("audio-masters")
    .createSignedUrl(storagePath, expiresInSeconds);

  if (error || !data?.signedUrl) {
    // Also try audio-originals as a safety fallback
    const fallback = await supabase.storage
      .from("audio-originals")
      .createSignedUrl(storagePath, expiresInSeconds);

    if (fallback.data?.signedUrl) {
      return fallback.data.signedUrl;
    }
    throw new Error(`Error generating signed master URL: ${error?.message || "Unknown"}`);
  }

  return data.signedUrl;
}

/**
 * Signs a master only when its row is published.
 *
 * ``getMasterSignedUrl`` operates on a raw storage path and cannot know the row
 * lifecycle. Every consumer that offers a master row for download must go
 * through this gate instead.
 */
export async function getPublishedMasterSignedUrl(
  master: MasterRecord,
  expiresInSeconds = 3600
): Promise<string> {
  if (master.status !== "completed") {
    throw new Error("Master is not published");
  }
  return getMasterSignedUrl(master.storage_path, expiresInSeconds);
}

/**
 * Fetches all consolidated masters for a given track.
 */
export async function fetchTrackMasters(trackId: string): Promise<MasterRecord[]> {
  const supabase = createClient();
  const { data, error } = await supabase
    .from("masters")
    .select("*")
    .eq("track_id", trackId)
    .eq("status", "completed")
    .order("created_at", { ascending: false });

  if (error) {
    throw new Error(`Error fetching track masters: ${error.message}`);
  }

  return (data || []) as MasterRecord[];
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
    .eq("masters.status", "completed")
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

/**
 * Records an auditable event in the track lifecycle (uploaded, analyzed, draft_saved, etc.)
 * Runs asynchronously and best-effort without blocking the user interface.
 */
export async function logTrackEvent(
  userId: string,
  trackId: string,
  eventType: TrackEventType,
  details: unknown = {}
): Promise<void> {
  try {
    const supabase = createClient();
    // Usamos upsert con onConflict para evitar errores 409 Conflict por inserciones
    // concurrentesduplicate de eventos no críticos (analytics/logs). Si el evento ya
    // existe, la upsert simplemente no lo vuelve a inserting, manteniendo la continuidad
    // del flujo sin bloquear la UI.
    const { error } = await supabase
      .from("track_events")
      .upsert({
        track_id: trackId,
        user_id: userId,
        event_type: eventType,
        details,
      })
      .onConflict("track_id,event_type,user_id");

    // Errores de upsert que no sean conflictos de clave única se propagan para
    // ser manejados por el caller; los conflictos de clave única se silencian puesto
    // que son eventos analytics y no afectan la lógica de negocio.
    if (error && error.code !== "23505") {
      console.warn(
        `[Audit Notice] Could not log event '${eventType}' for track ${trackId}: ${error.code ?? "unknown"} ${error.message}`,
      );
    }
  } catch (err) {
    console.warn(`[Audit Notice] Could not log event '${eventType}':`, err);
  }
}

/**
 * Fetches all audit events for a track in reverse chronological order.
 */
export async function fetchTrackEvents(trackId: string): Promise<TrackEvent[]> {
  const supabase = createClient();
  const { data, error } = await supabase
    .from("track_events")
    .select("*")
    .eq("track_id", trackId)
    .order("created_at", { ascending: false });

  if (error) {
    console.error("Error fetching track events:", error);
    return [];
  }

  return (data || []) as TrackEvent[];
}


