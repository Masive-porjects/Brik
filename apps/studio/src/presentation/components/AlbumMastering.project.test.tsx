/**
 * AlbumMastering — an album is one project (Bloque 3B S7, decision 5).
 *
 * Signed in: one project for the album, every file one of its originals, and
 * the album is measured, mastered and downloaded by asset id. A guest has no
 * project and keeps the demo session routes.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { cleanup, render, fireEvent, screen, waitFor } from "@testing-library/react";

import { AuthRoleProvider } from "@/features/auth/testing/AuthRoleProvider";

const api = vi.hoisted(() => ({
  createProject: vi.fn(),
  addOriginalToProject: vi.fn(),
  negotiateProjectAlbum: vi.fn(),
  processProjectAlbum: vi.fn(),
  downloadProjectAlbumTrack: vi.fn(),
  uploadAudio: vi.fn(),
  downloadMastered: vi.fn(),
  negotiateAlbum: vi.fn(),
  processAlbum: vi.fn(),
}));

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    t: (_k: string, fallback?: unknown) => (typeof fallback === "string" ? fallback : _k),
    locale: "es",
  }),
}));
vi.mock("@/lib/api", () => ({ createProject: api.createProject }));
vi.mock("@/adapters/api/projects", () => ({
  addOriginalToProject: api.addOriginalToProject,
  negotiateProjectAlbum: api.negotiateProjectAlbum,
  processProjectAlbum: api.processProjectAlbum,
  downloadProjectAlbumTrack: api.downloadProjectAlbumTrack,
}));
vi.mock("@/adapters/api/client", () => ({
  uploadAudio: api.uploadAudio,
  downloadMastered: api.downloadMastered,
}));
vi.mock("@/adapters/api/album", () => ({
  negotiateAlbum: api.negotiateAlbum,
  processAlbum: api.processAlbum,
}));

import AlbumMastering from "./AlbumMastering";

const files = () => [
  new File([new Uint8Array([1])], "uno.wav", { type: "audio/wav" }),
  new File([new Uint8Array([2])], "dos.wav", { type: "audio/wav" }),
];

const drop = (container: HTMLElement) => {
  const input = container.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: files() } });
};

const measured = (key: string, ids: string[]) => ({
  target_base_lufs_db: -14,
  lra_median_lu: 6,
  tracks: ids.map((id, i) => ({ [key]: id, track_number: i + 1, input_lufs_db: -20 })),
});

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
});
afterEach(cleanup);

describe("AlbumMastering by project", () => {
  it("signed in: one project, each file an original, negotiated by asset id", async () => {
    api.createProject.mockResolvedValue({ id: "p-album" });
    api.addOriginalToProject
      .mockResolvedValueOnce({ projectId: "p-album", assetId: "a-1" })
      .mockResolvedValueOnce({ projectId: "p-album", assetId: "a-2" });
    api.negotiateProjectAlbum.mockResolvedValue(measured("asset_id", ["a-1", "a-2"]));

    const { container } = render(<AlbumMastering signedIn />);
    drop(container);

    await waitFor(() => expect(api.negotiateProjectAlbum).toHaveBeenCalledTimes(1));
    expect(api.createProject).toHaveBeenCalledTimes(1);
    expect(api.addOriginalToProject).toHaveBeenCalledTimes(2);
    expect(api.addOriginalToProject.mock.calls.map((c) => c[0])).toEqual(["p-album", "p-album"]);
    expect(api.negotiateProjectAlbum).toHaveBeenCalledWith("p-album", {
      assetIds: ["a-1", "a-2"],
      targetLufsDb: undefined,
    });
    expect(api.uploadAudio).not.toHaveBeenCalled();
    expect(api.negotiateAlbum).not.toHaveBeenCalled();
  });

  it("guest: no project, the demo session routes", async () => {
    api.uploadAudio
      .mockResolvedValueOnce({ session_id: "s-1" })
      .mockResolvedValueOnce({ session_id: "s-2" });
    api.negotiateAlbum.mockResolvedValue(measured("session_id", ["s-1", "s-2"]));

    const { container } = render(<AlbumMastering />);
    drop(container);

    await waitFor(() => expect(api.negotiateAlbum).toHaveBeenCalledTimes(1));
    expect(api.negotiateAlbum).toHaveBeenCalledWith({ session_ids: ["s-1", "s-2"], target_lufs_db: undefined });
    expect(api.createProject).not.toHaveBeenCalled();
    expect(api.addOriginalToProject).not.toHaveBeenCalled();
  });
});

describe("AlbumMastering ZIP download by role (role gating S3)", () => {
  async function masterAs(role: "user" | "admin") {
    api.uploadAudio
      .mockResolvedValueOnce({ session_id: "s-1" })
      .mockResolvedValueOnce({ session_id: "s-2" });
    api.negotiateAlbum.mockResolvedValue(measured("session_id", ["s-1", "s-2"]));
    api.processAlbum.mockResolvedValue({
      ...measured("session_id", ["s-1", "s-2"]),
      tracks: [],
    });

    const { container } = render(
      <AuthRoleProvider role={role}>
        <AlbumMastering />
      </AuthRoleProvider>
    );
    drop(container);
    await waitFor(() => expect(api.negotiateAlbum).toHaveBeenCalledTimes(1));
    fireEvent.click(await screen.findByText(/Masterizando/));
    await screen.findByText("Álbum masterizado correctamente");
  }

  it("a common user gets the album report but no ZIP download", async () => {
    await masterAs("user");
    expect(screen.queryByText("Descargar ZIP")).toBeNull();
  });

  it("an admin gets the ZIP download", async () => {
    await masterAs("admin");
    expect(screen.getByText("Descargar ZIP")).toBeTruthy();
  });
});
