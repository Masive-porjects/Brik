/**
 * Largest audio file the Studio accepts. Matches the backend limit,
 * AUDIOMIND_MAX_FILE_SIZE_MB in apps/orchestrator/wrangler.jsonc (develop and
 * production); change both together.
 */
export const MAX_UPLOAD_MB = 100;
export const MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024;

export function isUploadTooLarge(file: Pick<File, "size">): boolean {
  return file.size > MAX_UPLOAD_BYTES;
}
