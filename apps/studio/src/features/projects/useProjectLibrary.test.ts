import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

const { listMock, createMock } = vi.hoisted(() => ({
  listMock: vi.fn(),
  createMock: vi.fn(),
}));

vi.mock("@/adapters/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/adapters/api/client")>();
  return { ...actual, listProjects: listMock, createProject: createMock };
});

import { useProjectLibrary } from "./useProjectLibrary";

const project = (id: string, name: string) => ({
  id,
  userId: "user-a",
  name,
  bpm: null,
  musicalKey: null,
  createdAt: null,
  updatedAt: null,
});

describe("useProjectLibrary", () => {
  beforeEach(() => {
    listMock.mockReset();
    createMock.mockReset();
    listMock.mockResolvedValue([]);
    createMock.mockResolvedValue(project("new-1", "Nuevo"));
  });

  it("does not request anything before the session exists", async () => {
    const { result } = renderHook(() => useProjectLibrary(null, true));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(listMock).not.toHaveBeenCalled();
    expect(result.current.projects).toEqual([]);
  });

  it("lists the authenticated user's projects", async () => {
    listMock.mockResolvedValue([project("p1", "Track A"), project("p2", "Track B")]);
    const { result } = renderHook(() => useProjectLibrary("user-a", true));
    await waitFor(() => expect(result.current.projects).toHaveLength(2));
    expect(listMock).toHaveBeenCalledTimes(1);
    expect(result.current.projects[0].name).toBe("Track A");
  });

  it("exposes an empty list and a refresh error state", async () => {
    listMock.mockRejectedValue(new Error("boom"));
    const { result } = renderHook(() => useProjectLibrary("user-a", true));
    await waitFor(() => expect(result.current.error).toBe("boom"));
    expect(result.current.projects).toEqual([]);
  });

  it("creates a project and adds it to the list", async () => {
    listMock.mockResolvedValue([project("p1", "Old")]);
    const { result } = renderHook(() => useProjectLibrary("user-a", true));
    await waitFor(() => expect(result.current.projects).toHaveLength(1));

    let created: { id: string } | null = null;
    await act(async () => {
      created = await result.current.create("Nuevo", { bpm: 120 });
    });
    expect(createMock).toHaveBeenCalledWith("Nuevo", { bpm: 120 });
    expect(created?.id).toBe("new-1");
    expect(result.current.projects.map((p) => p.id)).toEqual(["new-1", "p1"]);
  });

  it("keeps the list intact and reports a creation error", async () => {
    listMock.mockResolvedValue([project("p1", "Old")]);
    createMock.mockRejectedValue(new Error("create failed"));
    const { result } = renderHook(() => useProjectLibrary("user-a", true));
    await waitFor(() => expect(result.current.projects).toHaveLength(1));

    let created: { id: string } | null = { id: "sentinel" };
    await act(async () => {
      created = await result.current.create("Nuevo");
    });
    expect(created).toBeNull();
    expect(result.current.error).toBe("create failed");
    expect(result.current.projects.map((p) => p.id)).toEqual(["p1"]);
  });

  it("starts with an empty list when the workspace is keyed to another identity", async () => {
    let resolveB: ((value: unknown) => void) | null = null;
    listMock.mockResolvedValueOnce([project("p1", "From A")]);
    listMock.mockImplementationOnce(
      () => new Promise((resolve) => { resolveB = resolve; }),
    );

    const first = renderHook(() => useProjectLibrary("user-a", true));
    await waitFor(() => expect(listMock).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(first.result.current.projects).toHaveLength(1));
    first.unmount();

    // The route remounts with key={user.id}; a new hook must not inherit rows.
    const second = renderHook(() => useProjectLibrary("user-b", true));
    expect(second.result.current.projects).toEqual([]);
    await waitFor(() => expect(listMock).toHaveBeenCalledTimes(2));

    await act(async () => {
      resolveB?.([project("from-b", "B only")]);
    });
    await waitFor(() => expect(second.result.current.projects[0]?.id).toBe("from-b"));
  });

  it("keeps a late response from a previous identity out of the new list", async () => {
    let resolveA: ((value: unknown) => void) | null = null;
    listMock.mockImplementationOnce(
      () => new Promise((resolve) => { resolveA = resolve; }),
    );
    listMock.mockResolvedValueOnce([project("from-b", "B only")]);

    const previous = renderHook(() => useProjectLibrary("user-a", true));
    await waitFor(() => expect(listMock).toHaveBeenCalledTimes(1));
    previous.unmount();

    const current = renderHook(() => useProjectLibrary("user-b", true));
    await waitFor(() => expect(listMock).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(current.result.current.projects[0]?.id).toBe("from-b"));

    await act(async () => {
      resolveA?.([project("from-a", "A stale")]);
    });
    expect(current.result.current.projects.map((p) => p.id)).toEqual(["from-b"]);
  });
});
