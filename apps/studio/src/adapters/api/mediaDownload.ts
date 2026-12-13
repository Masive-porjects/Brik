import { getMediaUrl } from "./projects";
import type { MediaLocator } from "./useMediaSrc";

/**
 * Saving a media file. A project's media plays from a signed storage URL,
 * which is cross-origin: the browser ignores a link's `download` attribute
 * there and plays the file. So a project's download is signed again as an
 * attachment (`/media/download`, admins only), whose storage answer says
 * `Content-Disposition: attachment`. A guest's media is already a
 * same-origin `blob:` URL, where `download` works.
 */

/** The attachment URL of a project's media, or `null` for a guest's media. */
export async function attachmentHref(locator: MediaLocator): Promise<string | null> {
  if (typeof locator === "string") return null;
  const { projectId, ...query } = locator;
  return (await getMediaUrl(projectId, { ...query, download: true })).url;
}

/** Save `href` under `filename` through a temporary link. */
export function saveUrl(href: string, filename: string): void {
  const a = document.createElement("a");
  a.href = href;
  a.download = filename;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

/**
 * Save a media file: a project's from its attachment URL, a guest's from the
 * same-origin URL its player already resolved (`playableHref`).
 */
export async function saveMedia(
  locator: MediaLocator,
  playableHref: string | null,
  filename: string,
): Promise<void> {
  const href = (await attachmentHref(locator)) ?? playableHref;
  if (href) saveUrl(href, filename);
}
