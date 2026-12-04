/**
 * AttachBeatToProject — "Mis beats" → a project (Bloque 3B S6).
 *
 * A saved beat is copied into a project as its original (the beat stays in
 * "Mis beats"): into a new project named after the beat, or into one the user
 * picks. Then the project opens in the Studio.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

const api = vi.hoisted(() => ({
  listProjects: vi.fn(),
  createProject: vi.fn(),
  attachBeatToProject: vi.fn(),
}));
vi.mock("@/lib/api", () => ({ listProjects: api.listProjects, createProject: api.createProject }));
vi.mock("@/adapters/api/projects", () => ({ attachBeatToProject: api.attachBeatToProject }));
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: string | Record<string, unknown>) =>
      typeof fallback === "string" ? `${key}|${fallback}` : key,
  }),
}));

import AttachBeatToProject from "./AttachBeatToProject";

const BEAT = { id: "b-1", name: "Groove 90" };

describe("AttachBeatToProject", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.listProjects.mockResolvedValue([{ id: "p-9", name: "Disco" }]);
    api.attachBeatToProject.mockResolvedValue({ id: "a-7" });
    api.createProject.mockResolvedValue({ id: "p-new", name: "Groove 90" });
  });
  afterEach(() => cleanup());

  it("attaches the beat to a new project named after it and opens it", async () => {
    const onAttached = vi.fn();
    render(<AttachBeatToProject beat={BEAT} onAttached={onAttached} />);

    fireEvent.click(screen.getByRole("button", { name: /songstarter\.attachToProject\|/ }));
    fireEvent.click(await screen.findByRole("button", { name: /songstarter\.attachConfirm\|/ }));

    await waitFor(() => expect(onAttached).toHaveBeenCalledWith("p-new", "a-7"));
    expect(api.createProject).toHaveBeenCalledWith("Groove 90");
    expect(api.attachBeatToProject).toHaveBeenCalledWith("p-new", "b-1");
  });

  it("attaches the beat to a project the user picks", async () => {
    const onAttached = vi.fn();
    render(<AttachBeatToProject beat={BEAT} onAttached={onAttached} />);

    fireEvent.click(screen.getByRole("button", { name: /songstarter\.attachToProject\|/ }));
    const select = await screen.findByRole("combobox");
    await screen.findByRole("option", { name: "Disco" });
    fireEvent.change(select, { target: { value: "p-9" } });
    fireEvent.click(screen.getByRole("button", { name: /songstarter\.attachConfirm\|/ }));

    await waitFor(() => expect(onAttached).toHaveBeenCalledWith("p-9", "a-7"));
    expect(api.createProject).not.toHaveBeenCalled();
    expect(api.attachBeatToProject).toHaveBeenCalledWith("p-9", "b-1");
  });

  it("says so when the beat cannot be attached", async () => {
    api.attachBeatToProject.mockRejectedValue(new Error("409"));
    render(<AttachBeatToProject beat={BEAT} onAttached={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: /songstarter\.attachToProject\|/ }));
    fireEvent.click(await screen.findByRole("button", { name: /songstarter\.attachConfirm\|/ }));

    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
