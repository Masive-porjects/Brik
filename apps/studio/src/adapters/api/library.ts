import { apiRequest } from "./client";
import { API_BASE } from "./config";

/** A short-lived URL that downloads one library master. */
export interface LibraryMasterDownload {
  url: string;
  expires_in: number;
}

/**
 * Ask the backend for a library master's download URL
 * (album-flow-and-download-gating S2). The backend signs it only for an
 * admin and only inside the caller's own folder; the browser never signs
 * storage URLs itself.
 */
export async function getLibraryMasterDownloadUrl(
  storagePath: string,
  filename: string,
): Promise<LibraryMasterDownload> {
  const params = new URLSearchParams({ path: storagePath, filename });
  const res = await apiRequest(`${API_BASE}/library/masters/download?${params.toString()}`);
  return res.json();
}
