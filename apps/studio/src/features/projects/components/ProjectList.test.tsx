/**
 * ProjectList — the library by projects (Bloque 3B S4).
 *
 * A signed-in user's work lives in projects: the list opens one, and
 * deleting asks first (soft delete, 30-day grace) and then drops it.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

const api = vi.hoisted(() => ({ listProjects: vi.fn(), deleteProject: vi.fn() }));
vi.mock("@/lib/api", () => ({ listProjects: api.listProjects }));
vi.mock("@/adapters/api/projects", () => ({ deleteProject: api.deleteProject }));
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: string | Record<string, unknown>) =>
      typeof fallback === "string" ? `${key}|${fallback}` : key,
  }),
}));

import ProjectList from "./ProjectList";

const project = (id: string, name: string) => ({
  id,
  userId: "u-1",
  name,
  bpm: null,
  musicalKey: null,
  createdAt: "2026-12-01T10:00:00Z",
  updatedAt: "2026-12-02T10:00:00Z",
});

describe("ProjectList", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.listProjects.mockResolvedValue([project("p-1", "Toma uno"), project("p-2", "Toma dos")]);
  });
  afterEach(() => cleanup());

  it("lists the projects and opens one", async () => {
    const onOpen = vi.fn();
    render(<ProjectList onOpen={onOpen} />);

    fireEvent.click(await screen.findByRole("button", { name: /Toma dos/ }));

    expect(onOpen).toHaveBeenCalledWith("p-2");
  });

  it("deletes a project only after confirming, then drops it from the list", async () => {
    api.deleteProject.mockResolvedValue(undefined);
    render(<ProjectList onOpen={vi.fn()} />);
    await screen.findByText("Toma uno");

    fireEvent.click(screen.getAllByRole("button", { name: /library\.deleteProject\|/ })[0]);
    expect(api.deleteProject).not.toHaveBeenCalled();
    expect(screen.getByText(/library\.deleteProjectBody\|/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /library\.deleteProjectConfirm\|/ }));

    await waitFor(() => expect(api.deleteProject).toHaveBeenCalledWith("p-1"));
    await waitFor(() => expect(screen.queryByText("Toma uno")).toBeNull());
    expect(screen.getByText("Toma dos")).toBeTruthy();
  });

  it("says so when there is no project yet", async () => {
    api.listProjects.mockResolvedValue([]);
    render(<ProjectList onOpen={vi.fn()} />);

    expect(await screen.findByText(/library\.noProjects\|/)).toBeTruthy();
  });
});
