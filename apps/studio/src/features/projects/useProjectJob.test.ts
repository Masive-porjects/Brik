import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

const {
  mixSubmitMock,
  masterSubmitMock,
  mixStatusMock,
  masterStatusMock,
} = vi.hoisted(() => ({
  mixSubmitMock: vi.fn(),
  masterSubmitMock: vi.fn(),
  mixStatusMock: vi.fn(),
  masterStatusMock: vi.fn(),
}));

vi.mock("@/adapters/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/adapters/api/client")>();
  return {
    ...actual,
    submitProjectMixJob: mixSubmitMock,
    submitProjectMasterJob: masterSubmitMock,
    getMixJobState: mixStatusMock,
    getMasterJobStatus: masterStatusMock,
  };
});

import { useProjectJob } from "./useProjectJob";

const accepted = { jobId: "job-1", pollUrl: "/api/jobs/mix/job-1" };

describe("useProjectJob", () => {
  beforeEach(() => {
    vi.useRealTimers();
    mixSubmitMock.mockReset();
    masterSubmitMock.mockReset();
    mixStatusMock.mockReset();
    masterStatusMock.mockReset();
    mixSubmitMock.mockResolvedValue(accepted);
    masterSubmitMock.mockResolvedValue({ jobId: "job-2", pollUrl: "/api/jobs/master/job-2" });
    mixStatusMock.mockResolvedValue({
      job_id: "job-1",
      kind: "project_mix",
      status: "processing",
      progress: 40,
      stage: "render",
      session_id: null,
    });
    masterStatusMock.mockResolvedValue({
      job_id: "job-2",
      track_id: "project-1",
      status: "completed",
      progress: 100,
    });
  });

  it("does not submit without a loaded project", async () => {
    const { result } = renderHook(() => useProjectJob(null, true));
    await act(async () => { await result.current.submit("mix"); });
    expect(mixSubmitMock).not.toHaveBeenCalled();
    expect(result.current.error).toBeTruthy();
  });

  it("submits a mix job and reflects its real status", async () => {
    const { result } = renderHook(() => useProjectJob("project-1", true));
    await act(async () => { await result.current.submit("mix"); });
    expect(mixSubmitMock).toHaveBeenCalledWith("project-1", undefined);
    expect(result.current.jobId).toBe("job-1");
    expect(result.current.status).toBe("processing");

    await act(async () => { await result.current.pollOnce(); });
    expect(result.current.status).toBe("processing");
    expect(result.current.progress).toBe(40);
    expect(result.current.stage).toBe("render");
  });

  it("routes master submissions and polls to the master endpoint", async () => {
    const { result } = renderHook(() => useProjectJob("project-1", true));
    await act(async () => { await result.current.submit("master"); });
    expect(masterSubmitMock).toHaveBeenCalledWith("project-1", undefined);
    await act(async () => { await result.current.pollOnce(); });
    expect(masterStatusMock).toHaveBeenCalledWith("job-2");
    expect(result.current.status).toBe("completed");
    expect(result.current.progress).toBe(100);
  });

  it("prevents a second submission while one is in flight", async () => {
    let resolveSubmit: ((value: unknown) => void) | null = null;
    mixSubmitMock.mockImplementationOnce(
      () => new Promise((resolve) => { resolveSubmit = resolve; }),
    );
    const { result } = renderHook(() => useProjectJob("project-1", true));

    let first: Promise<void>;
    let second: Promise<void>;
    act(() => {
      first = result.current.submit("mix");
      second = result.current.submit("mix");
    });
    await act(async () => { resolveSubmit?.(accepted); await Promise.all([first!, second!]); });
    expect(mixSubmitMock).toHaveBeenCalledTimes(1);
    expect(masterSubmitMock).not.toHaveBeenCalled();
  });

  it("reports a job error without retrying automatically", async () => {
    mixSubmitMock.mockRejectedValue(new Error("job rejected"));
    const { result } = renderHook(() => useProjectJob("project-1", true));
    await act(async () => { await result.current.submit("mix"); });
    expect(result.current.status).toBe("error");
    expect(result.current.error).toBe("job rejected");
    expect(result.current.jobId).toBeNull();
  });

  it("surfaces a terminal polling error", async () => {
    mixStatusMock.mockRejectedValue(new Error("job failed"));
    const { result } = renderHook(() => useProjectJob("project-1", true));
    await act(async () => { await result.current.submit("mix"); });
    await act(async () => { await result.current.pollOnce(); });
    expect(result.current.status).toBe("error");
    expect(result.current.error).toBe("job failed");
  });

  it("resets state when the project changes", async () => {
    const { result, rerender } = renderHook(
      ({ projectId }: { projectId: string | null }) => useProjectJob(projectId, true),
      { initialProps: { projectId: "project-1" as string | null } },
    );
    await act(async () => { await result.current.submit("mix"); });
    expect(result.current.jobId).toBe("job-1");

    rerender({ projectId: "project-2" });
    await waitFor(() => expect(result.current.jobId).toBeNull());
    expect(result.current.status).toBe("idle");
    expect(mixSubmitMock).toHaveBeenCalledTimes(1);
  });
});
