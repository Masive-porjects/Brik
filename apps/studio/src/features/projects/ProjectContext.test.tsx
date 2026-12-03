import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, renderHook } from "@testing-library/react";

const { getMock, putMock } = vi.hoisted(() => ({
  getMock: vi.fn(),
  putMock: vi.fn(),
}));

vi.mock("@/adapters/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/adapters/api/client")>();
  return { ...actual, getProjectDocument: getMock, putProjectDocument: putMock };
});

import { ProjectProvider, useProject } from "./ProjectContext";
import { ApiError } from "@/adapters/api/client";
import { defaultDocument } from "./store/projectDocumentStore";

function wrapper({ children }: { children: React.ReactNode }) {
  return <ProjectProvider>{children}</ProjectProvider>;
}

describe("ProjectProvider", () => {
  beforeEach(() => {
    getMock.mockReset();
    putMock.mockReset();
    getMock.mockResolvedValue({
      projectId: "p1",
      version: 3,
      document: defaultDocument(),
      updatedAt: null,
    });
    putMock.mockResolvedValue({
      projectId: "p1",
      version: 4,
      document: defaultDocument(),
      updatedAt: null,
    });
  });

  it("loads a project and exposes its version", async () => {
    const { result } = renderHook(() => useProject(), { wrapper: wrapper });
    await act(async () => { await result.current.loadProject("p1"); });
    expect(result.current.projectId).toBe("p1");
    expect(result.current.version).toBe(3);
    expect(result.current.canSave).toBe(true);
  });

  it("starts empty when the provider is remounted for a new identity", async () => {
    const first = renderHook(() => useProject(), { wrapper });
    await act(async () => { await first.result.current.loadProject("p1"); });
    expect(first.result.current.document).not.toBeNull();

    // The /projects route keys the provider with user.id, so an identity
    // change produces a new provider tree instead of reusing loaded state.
    const second = renderHook(() => useProject(), { wrapper });
    expect(second.result.current.document).toBeNull();
    expect(second.result.current.projectId).toBeNull();
    expect(second.result.current.version).toBe(0);
  });

  it("saves a document with the expected version", async () => {
    const { result } = renderHook(() => useProject(), { wrapper: wrapper });
    await act(async () => { await result.current.loadProject("p1"); });
    const draft = defaultDocument();
    await act(async () => { await result.current.saveDocument(draft); });
    expect(putMock).toHaveBeenCalledWith("p1", {
      document: draft,
      expected_version: 3,
    });
    expect(result.current.version).toBe(4);
  });

  it("makes a 409 conflict visible and keeps the local draft", async () => {
    const remote = defaultDocument();
    remote.master_intent = { ...remote.master_intent, master_name: "remote-name" };
    // First read is the initial load at version 3; the refresh after the
    // rejected write observes the remote row already at version 9.
    getMock
      .mockResolvedValueOnce({
        projectId: "p1", version: 3, document: defaultDocument(), updatedAt: null,
      })
      .mockResolvedValue({
        projectId: "p1", version: 9, document: remote, updatedAt: null,
      });
    putMock.mockRejectedValue(new ApiError("conflict", 409));

    const { result } = renderHook(() => useProject(), { wrapper: wrapper });
    await act(async () => { await result.current.loadProject("p1"); });
    const local = defaultDocument();
    local.master_intent = { ...local.master_intent, master_name: "local-name" };

    await act(async () => {
      try { await result.current.saveDocument(local); } catch { /* surfaced in state */ }
    });
    expect(result.current.occConflict).not.toBeNull();
    expect(result.current.occConflict?.remoteVersion).toBe(9);
    expect(result.current.localDraft?.master_intent.master_name).toBe("local-name");
    expect(result.current.version).toBe(3);
  });

  it("recovers by keeping the remote document", async () => {
    const remote = defaultDocument();
    remote.master_intent = { ...remote.master_intent, master_name: "remote-name" };
    getMock.mockResolvedValue({
      projectId: "p1", version: 9, document: remote, updatedAt: null,
    });
    putMock.mockRejectedValue(new ApiError("conflict", 409));

    const { result } = renderHook(() => useProject(), { wrapper: wrapper });
    await act(async () => { await result.current.loadProject("p1"); });
    await act(async () => { await result.current.saveDocument(defaultDocument()); });

    await act(async () => { await result.current.keepRemote(); });
    expect(result.current.occConflict).toBeNull();
    expect(result.current.localDraft).toBeNull();
    expect(result.current.version).toBe(9);
    expect(result.current.document?.master_intent.master_name).toBe("remote-name");
  });

  it("retries the local draft with the remote version, never last-write-wins", async () => {
    const remote = defaultDocument();
    remote.master_intent = { ...remote.master_intent, master_name: "remote-name" };
    getMock.mockResolvedValue({
      projectId: "p1", version: 9, document: remote, updatedAt: null,
    });
    putMock
      .mockRejectedValueOnce(new ApiError("conflict", 409))
      .mockResolvedValueOnce({
        projectId: "p1", version: 10, document: remote, updatedAt: null,
      });

    const { result } = renderHook(() => useProject(), { wrapper: wrapper });
    await act(async () => { await result.current.loadProject("p1"); });
    const local = defaultDocument();
    local.master_intent = { ...local.master_intent, master_name: "local-name" };
    await act(async () => { await result.current.saveDocument(local); });
    await act(async () => { await result.current.retrySave(); });

    expect(putMock).toHaveBeenLastCalledWith("p1", {
      document: local,
      expected_version: 9,
    });
    expect(result.current.occConflict).toBeNull();
    expect(result.current.version).toBe(10);
  });
});
