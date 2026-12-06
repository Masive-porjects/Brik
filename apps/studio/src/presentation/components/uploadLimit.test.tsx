/**
 * Upload limit (Bloque 4B, owner decision 1): 100 MB, the same as the backend
 * (AUDIOMIND_MAX_FILE_SIZE_MB in apps/orchestrator/wrangler.jsonc). The drop
 * zone, the album uploader and every visible text use one constant.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import es from "@/i18n/locales/es.json";
import en from "@/i18n/locales/en.json";
import { MAX_UPLOAD_BYTES, MAX_UPLOAD_MB } from "@/shared/config/upload";

const api = vi.hoisted(() => ({ uploadAudio: vi.fn(), negotiateAlbum: vi.fn() }));

function lookup(dict: unknown, path: string): string | undefined {
  const value = path.split(".").reduce<unknown>(
    (node, key) => (node && typeof node === "object" ? (node as Record<string, unknown>)[key] : undefined),
    dict,
  );
  return typeof value === "string" ? value : undefined;
}

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, params?: Record<string, string | number> | string, fallback?: string) => {
      const base = lookup(es, key) ?? (typeof params === "string" ? params : fallback) ?? key;
      if (!params || typeof params === "string") return base;
      return Object.entries(params).reduce((acc, [k, v]) => acc.replaceAll(`{${k}}`, String(v)), base);
    },
  }),
}));
vi.mock("@/lib/api", () => ({ createProject: vi.fn() }));
vi.mock("@/adapters/api/projects", () => ({
  addOriginalToProject: vi.fn(),
  negotiateProjectAlbum: vi.fn(),
  processProjectAlbum: vi.fn(),
  downloadProjectAlbumTrack: vi.fn(),
}));
vi.mock("@/adapters/api/client", () => ({ uploadAudio: api.uploadAudio, downloadMastered: vi.fn() }));
vi.mock("@/adapters/api/album", () => ({ negotiateAlbum: api.negotiateAlbum, processAlbum: vi.fn() }));

import DropZone from "./DropZone";
import AlbumMastering from "./AlbumMastering";

function wavOfSize(name: string, bytes: number): File {
  const file = new File([new Uint8Array([1])], name, { type: "audio/wav" });
  Object.defineProperty(file, "size", { value: bytes });
  return file;
}

beforeEach(() => {
  // framer-motion's whileInView needs it; jsdom has none.
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  api.uploadAudio.mockReset();
  api.negotiateAlbum.mockReset();
});
afterEach(cleanup);

describe("upload limit", () => {
  it("is 100 MB", () => {
    expect(MAX_UPLOAD_MB).toBe(100);
    expect(MAX_UPLOAD_BYTES).toBe(100 * 1024 * 1024);
  });

  it("the drop zone accepts a file of exactly 100 MB and rejects one byte more with a 100 MB message", async () => {
    const onFileSelected = vi.fn();
    const onError = vi.fn();
    const { container } = render(<DropZone onFileSelected={onFileSelected} onError={onError} />);
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;

    fireEvent.change(input, { target: { files: [wavOfSize("ok.wav", MAX_UPLOAD_BYTES)] } });
    await waitFor(() => expect(onFileSelected).toHaveBeenCalledTimes(1));
    expect(onError).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { files: [wavOfSize("big.wav", MAX_UPLOAD_BYTES + 1)] } });
    expect(onError).toHaveBeenCalledWith(expect.any(String), "El archivo es demasiado grande (máximo 100 MB).");
    expect(onFileSelected).toHaveBeenCalledTimes(1);
  });

  it("the drop zone says the limit is 100 MB", () => {
    render(<DropZone onFileSelected={vi.fn()} />);
    expect(screen.getByText("Soporta WAV, MP3 y FLAC — máximo 100 MB")).toBeTruthy();
  });

  it("the album uploader rejects a track over 100 MB without uploading it and says so", async () => {
    render(<AlbumMastering />);
    expect(screen.getByText(/máx 100 MB c\/u/)).toBeTruthy();
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [wavOfSize("big.wav", MAX_UPLOAD_BYTES + 1)] } });

    expect(await screen.findByText(/El archivo es demasiado grande \(máximo 100 MB\)\./)).toBeTruthy();
    expect(api.uploadAudio).not.toHaveBeenCalled();
  });

  it("no locale text still says 50 MB", () => {
    for (const dict of [es, en]) {
      expect(JSON.stringify(dict)).not.toMatch(/\b50 ?MB/);
    }
  });
});
