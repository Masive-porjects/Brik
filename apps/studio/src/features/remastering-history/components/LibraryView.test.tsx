/**
 * LibraryView — signed-in library by projects (Bloque 3B S4).
 *
 * With projects, the older tracks stay listed but read-only: no delete.
 * Without (the previous library), a track can still be deleted.
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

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

vi.mock("../hooks/useTrackHistory", () => ({
  useTrackHistory: () => ({
    tracks: [TRACK],
    totalCount: 1,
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
    handleDownloadMaster: vi.fn(),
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
});
