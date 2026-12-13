/**
 * LibraryView — signed-in library by projects (Bloque 3B S4).
 *
 * With projects, the older tracks stay listed but read-only: no delete.
 * Without (the previous library), a track can still be deleted.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { AuthRoleProvider } from "@/features/auth/testing/AuthRoleProvider";

const TRACK = {
  id: "t-1",
  user_id: "u-1",
  title: "Toma vieja",
  original_filename: "vieja.wav",
  storage_path: "u-1/vieja.wav",
  file_size_bytes: 1024,
  duration_seconds: 10,
  sample_rate: 44100,
  channels: 2,
  format: "wav",
  status: "completed",
  active_preset: null,
  draft_parameters: null,
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-11-01T10:00:00Z",
  masters: [],
};

const legacy = vi.hoisted(() => ({ tracks: [] as unknown[], totalCount: 0, download: vi.fn() }));

vi.mock("../hooks/useTrackHistory", () => ({
  useTrackHistory: () => ({
    tracks: legacy.tracks,
    totalCount: legacy.totalCount,
    page: 1,
    pageSize: 8,
    filter: "all",
    search: "",
    isLoading: false,
    error: null,
    handleSearchChange: vi.fn(),
    handleFilterChange: vi.fn(),
    handlePageChange: vi.fn(),
    handlePageSizeChange: vi.fn(),
    handleDeleteTrack: vi.fn(),
    handleDownloadMaster: legacy.download,
    refresh: vi.fn(),
  }),
}));
vi.mock("@/features/projects/components/ProjectList", () => ({
  default: () => <div data-testid="project-list" />,
}));
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: string | Record<string, unknown>) =>
      typeof fallback === "string" ? fallback : key,
  }),
}));

import LibraryView from "./LibraryView";

const base = { isOpen: true, onClose: vi.fn(), onSelectTrack: vi.fn(), onNewUpload: vi.fn() };

describe("LibraryView", () => {
  afterEach(() => cleanup());
  beforeEach(() => {
    legacy.tracks = [TRACK];
    legacy.totalCount = 1;
  });

  it("with projects and no older tracks, shows no empty legacy section", () => {
    // Bloque 4B U4: under the user's projects it said "Tu biblioteca de
    // canciones está vacía" and "Mostrando 0 - 0 de 0".
    legacy.tracks = [];
    legacy.totalCount = 0;
    render(<LibraryView {...base} onOpenProject={vi.fn()} />);

    expect(screen.getByTestId("project-list")).toBeTruthy();
    expect(screen.queryByText("Historial anterior (solo lectura)")).toBeNull();
    expect(screen.queryByText("Tu biblioteca de canciones está vacía")).toBeNull();
    expect(screen.queryByTestId("library-pagination")).toBeNull();
  });

  it("without projects or tracks, still shows the empty library", () => {
    legacy.tracks = [];
    legacy.totalCount = 0;
    render(<LibraryView {...base} />);

    expect(screen.getByText("Tu biblioteca de canciones está vacía")).toBeTruthy();
  });

  it("with projects, lists them and keeps older tracks read-only", () => {
    render(<LibraryView {...base} onOpenProject={vi.fn()} />);

    expect(screen.getByTestId("project-list")).toBeTruthy();
    expect(screen.getByText("Historial anterior (solo lectura)")).toBeTruthy();
    expect(screen.getByText("Toma vieja")).toBeTruthy();
    expect(screen.queryByTitle("Eliminar")).toBeNull();
    // Opening a legacy track in the studio only ends in a read-only error.
    expect(screen.queryByTitle("Continuar masterizando")).toBeNull();
  });

  it("without projects, a track can still be deleted", () => {
    render(<LibraryView {...base} />);

    expect(screen.queryByTestId("project-list")).toBeNull();
    expect(screen.getByTitle("Eliminar")).toBeTruthy();
    expect(screen.getByTitle("Continuar masterizando")).toBeTruthy();
  });

  // Beta feedback 2026-12-08: the Studio header (sticky, z-[100]) covered the
  // top of this dialog, close button included.
  it("opens above the Studio header so its close button can be reached", () => {
    render(<LibraryView {...base} onOpenProject={vi.fn()} />);

    const layer = /\bz-\[(\d+)\]/.exec(screen.getByRole("dialog").className);
    expect(layer).not.toBeNull();
    expect(Number(layer![1])).toBeGreaterThan(100);
  });

  it("closes with Escape", () => {
    const onClose = vi.fn();
    render(<LibraryView {...base} onClose={onClose} onOpenProject={vi.fn()} />);

    fireEvent.keyDown(document, { key: "Escape" });

    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("LibraryView master download by role (role gating S3)", () => {
  afterEach(() => cleanup());
  beforeEach(() => {
    legacy.tracks = [
      { ...TRACK, masters: [{ id: "m-1", storage_path: "u-1/m.wav", preset_name: "pop", created_at: TRACK.created_at }] },
    ];
    legacy.totalCount = 1;
  });

  it("a common user sees the master download locked, a click only shows the premium note", () => {
    legacy.download.mockClear();
    render(
      <AuthRoleProvider role="user">
        <LibraryView {...base} />
      </AuthRoleProvider>
    );
    expect(screen.getByText("Toma vieja")).toBeTruthy();
    const button = screen.getByTitle("Descargar Master");
    expect(button.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(button);
    expect(legacy.download).not.toHaveBeenCalled();
    expect(screen.getByText("access.premiumOnly")).toBeTruthy();
  });

  it("an admin gets the master download button", () => {
    render(
      <AuthRoleProvider role="admin">
        <LibraryView {...base} />
      </AuthRoleProvider>
    );
    expect(screen.getByTitle("Descargar Master").getAttribute("aria-disabled")).toBeNull();
  });
});
