import { afterEach, describe, it, expect, vi, beforeEach } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

const {
  listMock,
  createMock,
  getMock,
  putMock,
  mixSubmitMock,
  mixStatusMock,
  assetsMock,
} = vi.hoisted(() => ({
  listMock: vi.fn(),
  createMock: vi.fn(),
  getMock: vi.fn(),
  putMock: vi.fn(),
  mixSubmitMock: vi.fn(),
  mixStatusMock: vi.fn(),
  assetsMock: vi.fn(),
}));

vi.mock("@/adapters/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/adapters/api/client")>();
  return {
    ...actual,
    listProjects: listMock,
    createProject: createMock,
    getProjectDocument: getMock,
    putProjectDocument: putMock,
    submitProjectMixJob: mixSubmitMock,
    getMixJobState: mixStatusMock,
    listAssets: assetsMock,
  };
});

import { ApiError } from "@/adapters/api/client";
import { I18nProvider } from "@/i18n/I18nContext";
import { ProjectProvider } from "./ProjectContext";
import { ProjectsWorkspace } from "./ProjectsWorkspace";
import { defaultDocument } from "./store/projectDocumentStore";

const project = {
  id: "p1",
  userId: "user-a",
  name: "Album uno",
  bpm: null,
  musicalKey: null,
  createdAt: null,
  updatedAt: null,
};

function renderWorkspace() {
  return render(
    <I18nProvider>
      <ProjectProvider>
        <ProjectsWorkspace userId="user-a" />
      </ProjectProvider>
    </I18nProvider>,
  );
}

describe("P5 projects flow (create → open → document → OCC → job)", () => {
  afterEach(() => cleanup());

  beforeEach(() => {
    localStorage.setItem("waveai-lang", "es");
    listMock.mockReset().mockResolvedValue([]);
    createMock.mockReset().mockResolvedValue(project);
    getMock.mockReset().mockResolvedValue({
      projectId: "p1", version: 0, document: defaultDocument(), updatedAt: null,
    });
    putMock.mockReset().mockResolvedValue({
      projectId: "p1", version: 1, document: defaultDocument(), updatedAt: null,
    });
    mixSubmitMock.mockReset().mockResolvedValue({
      jobId: "job-1", pollUrl: "/api/jobs/mix/job-1",
    });
    mixStatusMock.mockReset().mockResolvedValue({
      job_id: "job-1", kind: "project_mix", status: "processing",
      progress: 40, stage: "render", session_id: null,
    });
    assetsMock.mockReset().mockResolvedValue([]);
  });

  it("handles the authenticated empty state", async () => {
    renderWorkspace();
    expect(await screen.findByText("Todavía no tienes proyectos.")).toBeTruthy();
    expect(listMock).toHaveBeenCalledTimes(1);
  });

  it("creates and opens a project, then loads its document", async () => {
    renderWorkspace();
    fireEvent.change(screen.getByLabelText("Nombre del proyecto"), {
      target: { value: "Album uno" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Crear proyecto" }));

    await waitFor(() => expect(createMock.mock.calls[0]?.[0]).toBe("Album uno"));
    await waitFor(() => expect(getMock).toHaveBeenCalledWith("p1"));
    expect(await screen.findByText("Documento V1")).toBeTruthy();
    expect(screen.getByText(/Versión 0/)).toBeTruthy();
  });

  it("saves the document with the expected version", async () => {
    renderWorkspace();
    fireEvent.change(screen.getByLabelText("Nombre del proyecto"), {
      target: { value: "Album uno" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Crear proyecto" }));
    await screen.findByText("Documento V1");

    fireEvent.change(screen.getByLabelText("Nombre del master"), {
      target: { value: "Master A" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Guardar documento" }));

    await waitFor(() => expect(putMock).toHaveBeenCalledTimes(1));
    const [id, payload] = putMock.mock.calls[0] as [string, { expected_version: number; document: { master_intent: { master_name: string | null } } }];
    expect(id).toBe("p1");
    expect(payload.expected_version).toBe(0);
    expect(payload.document.master_intent.master_name).toBe("Master A");
  });

  it("shows an OCC conflict and retries without losing the local draft", async () => {
    const remote = defaultDocument();
    remote.master_intent = { ...remote.master_intent, master_name: "remote" };
    getMock
      .mockResolvedValueOnce({
        projectId: "p1", version: 0, document: defaultDocument(), updatedAt: null,
      })
      .mockResolvedValue({
        projectId: "p1", version: 5, document: remote, updatedAt: null,
      });
    putMock
      .mockRejectedValueOnce(new ApiError("conflict", 409))
      .mockResolvedValueOnce({
        projectId: "p1", version: 6, document: remote, updatedAt: null,
      });

    renderWorkspace();
    fireEvent.change(screen.getByLabelText("Nombre del proyecto"), {
      target: { value: "Album uno" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Crear proyecto" }));
    await screen.findByText("Documento V1");

    fireEvent.change(screen.getByLabelText("Nombre del master"), {
      target: { value: "local-name" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Guardar documento" }));
    await waitFor(() => expect(putMock).toHaveBeenCalledTimes(1));

    expect(await screen.findByText("El documento cambió en otro lugar")).toBeTruthy();
    expect(screen.getByText(/versión remota 5/)).toBeTruthy();
    expect(screen.queryByText("Documento guardado")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Reintentar con la versión remota" }));
    await waitFor(() => expect(putMock).toHaveBeenCalledTimes(2));
    const [, retryPayload] = putMock.mock.calls[1] as [string, { expected_version: number; document: { master_intent: { master_name: string | null } } }];
    expect(retryPayload.expected_version).toBe(5);
    expect(retryPayload.document.master_intent.master_name).toBe("local-name");
  });

  it("submits a project job and reflects its polled state", async () => {
    renderWorkspace();
    fireEvent.change(screen.getByLabelText("Nombre del proyecto"), {
      target: { value: "Album uno" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Crear proyecto" }));
    await screen.findByText("Documento V1");

    fireEvent.click(screen.getByRole("button", { name: "Ejecutar mezcla" }));
    await waitFor(() => expect(mixSubmitMock).toHaveBeenCalledWith("p1", undefined));
    expect(screen.getByText(/Estado del job/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Actualizar estado" }));
    await waitFor(() => expect(mixStatusMock).toHaveBeenCalledWith("job-1"));
    expect(await screen.findByText("40%")).toBeTruthy();

    // A second click must not create another job while one is active.
    fireEvent.click(screen.getByRole("button", { name: "Ejecutar mezcla" }));
    expect(mixSubmitMock).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Limpiar" }));
  });
});
