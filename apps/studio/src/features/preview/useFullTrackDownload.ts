"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { fetchDownloadUrl, startBrowserDownload } from "./deliveryApi";
import type { PreviewTarget } from "./previewApi";
import { classifyPreviewError, type PreviewErrorKind } from "./previewErrors";

/** Where the full-master download is (preview-30s S8): asking for the file,
 *  handed to the browser, or failed with a reason the user can act on. */
export type DeliveryStage = "idle" | "preparing" | "started" | "error";

export interface UseFullTrackDownloadOptions {
  /** Demo session or project whose full master is downloaded. */
  target: PreviewTarget;
  /** The streamed download (`GET /download/wav`), used when the signed URL
   *  is not available (503, 404, timeout). */
  downloadBlob: (presetId: string) => Promise<Blob>;
}

export interface FullTrackDownload {
  stage: DeliveryStage;
  /** Preset the stage belongs to. */
  presetId: string | null;
  errorKind: PreviewErrorKind | null;
  download: (presetId: string) => Promise<void>;
}

/**
 * Downloads the full WAV master of a preset (preview-30s S10). The signed
 * URL lets the browser download straight from storage and show its own
 * progress; when it is not available the studio falls back to the streamed
 * download it always used. A failure of both ends in `error` with its kind,
 * never in a stuck button.
 */
export function useFullTrackDownload({
  target,
  downloadBlob,
}: UseFullTrackDownloadOptions): FullTrackDownload {
  const [stage, setStage] = useState<DeliveryStage>("idle");
  const [presetId, setPresetId] = useState<string | null>(null);
  const [errorKind, setErrorKind] = useState<PreviewErrorKind | null>(null);
  const controllerRef = useRef<AbortController | null>(null);

  useEffect(() => () => controllerRef.current?.abort(), []);

  const download = useCallback(
    async (id: string) => {
      controllerRef.current?.abort();
      const controller = new AbortController();
      controllerRef.current = controller;
      setPresetId(id);
      setErrorKind(null);
      setStage("preparing");
      try {
        const signed = await fetchDownloadUrl(target, id, controller.signal);
        if (controller.signal.aborted) return;
        startBrowserDownload(signed.url, signed.filename);
      } catch {
        if (controller.signal.aborted) return;
        try {
          const blob = await downloadBlob(id);
          if (controller.signal.aborted) return;
          if (blob.size === 0) throw new Error("The downloaded master is empty.");
          const href = URL.createObjectURL(blob);
          startBrowserDownload(href, `${id}_master.wav`);
          URL.revokeObjectURL(href);
        } catch (err) {
          if (controller.signal.aborted) return;
          setErrorKind(classifyPreviewError(err));
          setStage("error");
          return;
        }
      }
      setStage("started");
    },
    [target, downloadBlob],
  );

  return { stage, presetId, errorKind, download };
}
