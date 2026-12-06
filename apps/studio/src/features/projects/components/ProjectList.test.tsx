/**
 * ProjectList — the library by projects (Bloque 3B S4, Bloque 4B U1).
 *
 * A signed-in user's work lives in projects: each row shows its date, its
 * status (original / mix / chosen master), its versions and its draft; the
 * list opens one, and deleting asks first (soft delete, 30-day grace).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

const api = vi.hoisted(() => ({ listLibrary: vi.fn(), deleteProject: vi.fn() }));
vi.mock("@/lib/api", () => ({ listLibrary: api.listLibrary }));
vi.mock("@/adapters/api/projects", () => ({ deleteProject: api.deleteProject }));
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    t: (key: string, a?: string | Record<string, unknown>, b?: string) => {
      const fallback = typeof a === "string" ? a : b;
      const params = typeof a === "object" ? ` ${Object.values(a).join(" ")}` : "";
      return fallback ? `${key}|${fallback}${params}` : `${key}${params}`;
    },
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

type Version = { id: string; role: "original" | "mix" | "master"; presetId: string | null; source: "original" | "mix" | null; originalFilename: string | null; createdAt: string | null };
const version = (id: string, role: Version["role"], presetId: string | null = null, source: Version["source"] = null): Version => ({
  id,
  role,
  presetId,
  source,
  originalFilename: role === "original" ? "toma.wav" : null,
  createdAt: "2026-12-02T11:00:00Z",
});
const entry = (id: string, name: string, versions: Version[] = [], draft: { updatedAt: string; presetId: string | null } | null = null) => ({
  project: project(id, name),
  versions,
  draft,
});

describe("ProjectList", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.listLibrary.mockResolvedValue([entry("p-1", "Toma uno"), entry("p-2", "Toma dos")]);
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
    api.listLibrary.mockResolvedValue([]);
    render(<ProjectList onOpen={vi.fn()} />);

    expect(await screen.findByText(/library\.noProjects\|/)).toBeTruthy();
  });

  it("shows each project's status: original, mix or chosen master", async () => {
    api.listLibrary.mockResolvedValue([
      entry("p-1", "Solo original", [version("a1", "original")]),
      entry("p-2", "Con mezcla", [version("a2", "original"), version("a3", "mix")]),
      entry("p-3", "Con master", [version("a4", "original"), version("a5", "mix"), version("a6", "master", "cinta", "mix")]),
    ]);
    render(<ProjectList onOpen={vi.fn()} />);

    const row = async (name: string) => (await screen.findByText(name)).closest("li") as HTMLElement;
    expect((await row("Solo original")).textContent).toMatch(/library.statusOriginal|/);
    expect((await row("Con mezcla")).textContent).toMatch(/library.statusMix|/);
    expect((await row("Con master")).textContent).toMatch(/library.statusMaster|/);
  });

  it("lists the chosen masters by preset name and source, and the autosaved draft", async () => {
    api.listLibrary.mockResolvedValue([
      entry(
        "p-1",
        "Con master",
        [version("a1", "original"), version("a2", "master", "cinta", "mix"), version("a3", "master", "fuego", "original")],
        { updatedAt: "2026-12-03T09:00:00Z", presetId: "claridad" },
      ),
    ]);
    render(<ProjectList onOpen={vi.fn()} />);

    const li = (await screen.findByText("Con master")).closest("li") as HTMLElement;
    expect(li.textContent).toMatch(/library.versionMasterFromMix|.* Vintage/);
    expect(li.textContent).toMatch(/library.versionMasterFromOriginal|.* Brutal/);
    expect(li.textContent).toMatch(/library.draftSaved|.* Cristalino/);
  });

  it("shows the latest Brik IA proposal and its decision (Bloque 5)", async () => {
    api.listLibrary.mockResolvedValue([
      {
        ...entry("p-1", "Con Brik"),
        brik: {
          decision: "approved",
          presetId: "cinematico",
          presetName: "Épico",
          targetLufs: -12,
          createdAt: "2026-12-06T10:00:00Z",
          resultLufs: -12.1,
        },
      },
      entry("p-2", "Sin Brik"),
    ]);
    render(<ProjectList onOpen={vi.fn()} />);

    const tag = await screen.findByTestId("library-brik");
    expect(tag.textContent).toBe("library.brikProposal Épico library.brikDecisionApproved");
    expect((screen.getByText("Sin Brik").closest("li") as HTMLElement).querySelector("[data-testid=library-brik]")).toBeNull();
  });
});
