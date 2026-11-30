import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

if (typeof Element !== "undefined" && !Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => undefined;
}

if (typeof window !== "undefined" && !window.matchMedia) {
  window.matchMedia = (() => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  })) as typeof window.matchMedia;
}

const A_DIAGNOSIS = "User A diagnosis";
const B_DIAGNOSIS = "User B diagnosis";
const A_MIX_URL =
  "https://r2.example.test/synthetic/user-a/session-a/mix.wav?X-Amz-Signature=fake-a-mix-sig";
const A_MASTER_URL =
  "https://r2.example.test/synthetic/user-a/session-a/master.wav?X-Amz-Signature=fake-a-master-sig";
const B_MIX_URL =
  "https://r2.example.test/synthetic/user-b/session-b/mix.wav?X-Amz-Signature=fake-b-mix-sig";
const B_MASTER_URL =
  "https://r2.example.test/synthetic/user-b/session-b/master.wav?X-Amz-Signature=fake-b-master-sig";

type Deferred<T> = { promise: Promise<T>; resolve: (value: T) => void };

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

async function flushMicrotasks() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

const mocks = vi.hoisted(() => {
  const store = {
    messagesBySession: {} as Record<string, unknown[]>,
    activeStemSessionId: null as string | null,
    completedStems: [] as string[],
    stemPresence: {} as Record<string, boolean>,
    appendMessage: vi.fn(),
    clearStems: vi.fn(),
    beginStemJob: vi.fn(),
    setCompletedStems: vi.fn(),
  };

  return {
    currentUser: "user-a",
    streamGate: Promise.resolve(undefined) as Promise<unknown>,
    streamGateDeferred: null as Deferred<unknown> | null,
    statusGate: Promise.resolve(undefined) as Promise<unknown>,
    chatSignal: null as AbortSignal | null,
    onPhaseChange: vi.fn(),
    store,
    chatWithBrik: vi.fn(),
    submitAgentJob: vi.fn(),
    streamAgentJobEvents: vi.fn(),
    getAgentJobStatus: vi.fn(),
  };
});

vi.mock("@/i18n", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ t: (key: string, fallback?: string) => fallback ?? key }),
}));

vi.mock("framer-motion", () => {
  const motion = new Proxy({}, { get: (_target, key) => String(key) });
  return { motion, AnimatePresence: ({ children }: { children: React.ReactNode }) => children };
});

vi.mock("gsap", () => ({
  default: {
    to: () => ({ kill: () => undefined }),
    set: () => undefined,
  },
}));

vi.mock("@/presentation/components/MixWaveformAB", () => ({
  default: ({
    originalUrl,
    mixedUrl,
  }: {
    originalUrl: string;
    mixedUrl: string;
  }) => (
    <>
      <audio data-testid="ab-before" src={originalUrl} />
      <audio data-testid="ab-master" src={mixedUrl} />
    </>
  ),
}));

vi.mock("@/features/mastering/components/AgentStemStack", () => ({
  default: () => null,
}));

vi.mock("@/features/mastering/store/agentStudioStore", () => ({
  hydrateAgentStudioStore: vi.fn(async () => undefined),
  resetAgentStudioStore: vi.fn(),
  useAgentStudioStore: (selector: (state: typeof mocks.store) => unknown) =>
    selector(mocks.store),
}));

vi.mock("@/features/audio/store/audioPlayerStore", () => ({
  resetAudioPlayer: vi.fn(),
}));

vi.mock("@/adapters/api/blobCache", () => ({
  revokeAllBlobCaches: vi.fn(),
}));

vi.mock("@/lib/idbStore", () => ({
  idbClearSessionKeys: vi.fn(async () => undefined),
  SESSION_KEY_PREFIXES: ["waveai-", "waveia_"],
}));

vi.mock("@/adapters/api/useAuthorizedMediaUrl", () => ({
  needsAuthorizedFetch: () => false,
  useAuthorizedMediaUrl: (url: string | null) => ({
    src: url,
    loading: false,
    error: null,
  }),
}));

vi.mock("@/lib/api", () => ({
  chatWithBrik: mocks.chatWithBrik,
  submitAgentJob: mocks.submitAgentJob,
  streamAgentJobEvents: mocks.streamAgentJobEvents,
  getAgentJobStatus: mocks.getAgentJobStatus,
  getAudioUrl: (sessionId: string) => `/api/audio/${sessionId}/original`,
  getMixAudioUrl: (sessionId: string) => `/api/audio/${sessionId}/mix`,
}));

vi.mock("@/lib/audioUtils", () => ({
  genreDisplayLabel: (value: string) => value,
  hasCompletedMix: () => false,
  isPresetCompleted: () => false,
}));

vi.mock("@/presentation/components/ModulePanel", () => ({ default: () => null }));
vi.mock("@/presentation/components/StemSplitter", () => ({ default: () => null }));
vi.mock("@/presentation/components/MixPanel", () => ({ default: () => null }));
vi.mock("@/presentation/components/MixGateNotice", () => ({ default: () => null }));
vi.mock("@/presentation/components/SongStarter", () => ({ default: () => null }));
vi.mock("@/presentation/components/AlbumMastering", () => ({ default: () => null }));
vi.mock("@/presentation/components/AnalysisPanel", () => ({ default: () => null }));
vi.mock("@/presentation/components/StereoField", () => ({ default: () => null }));

import { currentMediaIdentityEpoch } from "@/adapters/api/mediaSession";
import { purgeUserScopedState } from "@/lib/purgeUserState";
import AgentPanel, { clearAgentIdentityDrafts } from "./AgentPanel";
import AgentSidebar from "./AgentSidebar";
import MasteringCanvas from "./MasteringCanvas";

function snapshot(diagnosis: string, mixUrl: string, masterUrl: string) {
  return {
    job_id: "job-synthetic",
    kind: "agent",
    status: "completed",
    progress: 100,
    stage: null,
    session_id: "session-synthetic",
    result: {
      session_id: "session-synthetic",
      diagnosis,
      narrative: [],
      iterations: 1,
      intent: {},
      analysis: null,
      verdict: null,
      decision: null,
      mix_metrics: null,
      master_metrics: { source: "mix" },
      tools_executed: [],
      audio: {
        mix: {
          r2_key: "synthetic/mix.wav",
          url: mixUrl,
          local_path: null,
          durable: true,
          note: null,
        },
        master: {
          r2_key: "synthetic/master.wav",
          url: masterUrl,
          local_path: null,
          durable: true,
          note: null,
        },
      },
      change_report: null,
    },
  };
}

const snapshotA = () => snapshot(A_DIAGNOSIS, A_MIX_URL, A_MASTER_URL);
const snapshotB = () => snapshot(B_DIAGNOSIS, B_MIX_URL, B_MASTER_URL);

async function startJob() {
  const textarea = screen.getByPlaceholderText(
    "productor.chat.placeholder",
  ) as HTMLTextAreaElement;
  await act(async () => {
    fireEvent.change(textarea, { target: { value: "synthetic prompt" } });
  });
  const send = screen.getByText("productor.chat.send").closest("button");
  expect(send).not.toBeNull();
  await act(async () => {
    fireEvent.click(send!);
  });
  await waitFor(() => {
    expect(mocks.streamAgentJobEvents).toHaveBeenCalled();
  });
  return textarea;
}

async function typePrompt(value: string) {
  const textarea = screen.getByPlaceholderText(
    "productor.chat.placeholder",
  ) as HTMLTextAreaElement;
  await act(async () => {
    fireEvent.change(textarea, { target: { value } });
  });
  return textarea;
}

async function sendPrompt() {
  const send = screen.getByText("productor.chat.send").closest("button");
  expect(send).not.toBeNull();
  await act(async () => {
    fireEvent.click(send!);
  });
}

async function waitForComposerEnabled() {
  await waitFor(() => {
    const textarea = screen.getByPlaceholderText(
      "productor.chat.placeholder",
    ) as HTMLTextAreaElement;
    expect(textarea.disabled).toBe(false);
  });
}

function terminalThenFailStream(
  terminalSnapshot: unknown,
  release: Deferred<void>,
  failure: unknown,
) {
  return async function* () {
    try {
      yield terminalSnapshot;
    } finally {
      await release.promise;
      throw failure;
    }
  };
}

async function startJobWithPendingFinalization(
  terminalSnapshot: unknown,
  release: Deferred<void>,
  failure: unknown,
  prompt: string,
) {
  mocks.streamAgentJobEvents.mockImplementationOnce(
    terminalThenFailStream(terminalSnapshot, release, failure),
  );
  await typePrompt(prompt);
  await sendPrompt();
  await waitFor(() => {
    expect(mocks.submitAgentJob).toHaveBeenCalledTimes(1);
  });
  await waitFor(() => {
    expect(screen.getByText(A_DIAGNOSIS)).toBeTruthy();
  });
  await waitForComposerEnabled();
}

async function purgeTo(user: "user-a" | "user-b") {
  mocks.currentUser = user;
  await act(async () => {
    await purgeUserScopedState();
  });
}

function expectNoUserAResult() {
  expect(screen.queryByText(A_DIAGNOSIS)).toBeNull();
  expect(document.body.innerHTML).not.toContain(A_MIX_URL);
  expect(document.body.innerHTML).not.toContain(A_MASTER_URL);
}

describe("AgentPanel identity isolation", () => {
  beforeEach(() => {
    cleanup();
    mocks.currentUser = "user-a";
    mocks.onPhaseChange.mockReset();
    mocks.chatSignal = null;
    mocks.store.messagesBySession = {};
    mocks.store.activeStemSessionId = null;
    mocks.store.completedStems = [];
    mocks.store.stemPresence = {};
    mocks.store.appendMessage.mockClear();
    mocks.store.clearStems.mockClear();
    mocks.store.beginStemJob.mockClear();
    mocks.store.setCompletedStems.mockClear();

    mocks.chatWithBrik.mockReset().mockResolvedValue({
      reply: "synthetic reply",
      escalation: {
        action: "escalate_to_job",
        job_kind: "agent",
        job_payload: { decision: "auto" },
      },
    });
    mocks.submitAgentJob.mockReset().mockResolvedValue({
      job_id: "job-synthetic",
      session_id: "session-synthetic",
      status: "processing",
      poll_url: "/api/jobs/agent/job-synthetic",
    });
    mocks.getAgentJobStatus.mockReset().mockResolvedValue({ status: "processing" });

    const streamGate = deferred<unknown>();
    mocks.streamGate = streamGate.promise;
    mocks.streamGateDeferred = streamGate;
    mocks.streamAgentJobEvents.mockReset().mockImplementation(async function* () {
      yield await mocks.streamGate;
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllTimers();
    vi.useRealTimers();
  });

  it("TEST 1: clears a completed User A result and both R2 URLs after the identity purge", async () => {
    const generationA = currentMediaIdentityEpoch();
    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    const textarea = await startJob();

    await act(async () => {
      deferredForCurrentStream().resolve(snapshotA());
    });
    await waitFor(() => {
      expect(screen.getByText(A_DIAGNOSIS)).toBeTruthy();
    });
    expect(document.body.innerHTML).toContain(A_MIX_URL);
    expect(document.body.innerHTML).toContain(A_MASTER_URL);
    mocks.onPhaseChange.mockClear();

    await purgeTo("user-b");
    expect(currentMediaIdentityEpoch()).toBeGreaterThan(generationA);

    expect(screen.queryByText(A_DIAGNOSIS)).toBeNull();
    expect(document.body.innerHTML).not.toContain(A_MIX_URL);
    expect(document.body.innerHTML).not.toContain(A_MASTER_URL);
    expect(screen.getByPlaceholderText("productor.chat.placeholder")).toBe(textarea);
    expect(mocks.onPhaseChange).not.toHaveBeenCalledWith("completed");
  });

  it("TEST 2: rejects an in-flight User A response that resolves after the purge", async () => {
    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    const textarea = await startJob();
    const gate = deferredForCurrentStream();
    mocks.onPhaseChange.mockClear();

    await purgeTo("user-b");
    expectNoUserAResult();

    await act(async () => {
      gate.resolve(snapshotA());
    });
    await waitFor(() => {
      expect(mocks.getAgentJobStatus).not.toHaveBeenCalled();
    });

    expectNoUserAResult();
    expect(mocks.onPhaseChange).not.toHaveBeenCalledWith("completed");
    expect(screen.getByPlaceholderText("productor.chat.placeholder")).toBe(textarea);
  });

  it("TEST 3: rejects generation 1 after A -> B -> A even when the user id matches again", async () => {
    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    await startJob();
    const generationOne = deferredForCurrentStream();
    const generationA = currentMediaIdentityEpoch();

    await purgeTo("user-b");
    await purgeTo("user-a");
    expect(currentMediaIdentityEpoch()).toBeGreaterThan(generationA + 1);
    expect(mocks.currentUser).toBe("user-a");

    await act(async () => {
      generationOne.resolve(snapshotA());
    });
    await waitFor(() => {
      expect(mocks.getAgentJobStatus).not.toHaveBeenCalled();
    });

    expectNoUserAResult();
    expect(mocks.onPhaseChange).not.toHaveBeenCalledWith("completed");
  });

  it("TEST 4: rejects a delayed polling result started under User A", async () => {
    const statusGate = deferred<unknown>();
    mocks.statusGate = statusGate.promise;
    mocks.streamAgentJobEvents.mockReset().mockImplementation(async function* () {
      yield { status: "processing", progress: 10 };
    });
    mocks.getAgentJobStatus.mockReset().mockImplementation(() => mocks.statusGate);

    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    await startJob();
    await waitFor(() => {
      expect(mocks.getAgentJobStatus).toHaveBeenCalledTimes(1);
    }, { timeout: 5000 });
    mocks.onPhaseChange.mockClear();

    await purgeTo("user-b");
    await act(async () => {
      statusGate.resolve(snapshotA());
    });
    await waitFor(() => {
      expect(mocks.getAgentJobStatus).toHaveBeenCalledTimes(1);
    });

    expectNoUserAResult();
    expect(mocks.onPhaseChange).not.toHaveBeenCalledWith("completed");
  });

  const mountCases = [
    {
      name: "MasteringCanvas",
      mount: () =>
        render(
          <MasteringCanvas
            tab="productor"
            session={{ session_id: "session-a" } as never}
            params={{} as never}
            setParams={() => undefined}
            processing={false}
            activePresetId={null}
            onPresetSelect={async () => undefined}
            onProcess={async () => undefined}
            onReset={async () => undefined}
            stemState={{} as never}
            setStemState={() => undefined}
            onStemSplit={async () => undefined as never}
            masteringMode="ai"
            onNavigateTab={() => undefined}
          />,
        ),
    },
    {
      name: "AgentSidebar",
      mount: () => {
        render(<AgentSidebar sessionId="session-a" />);
        fireEvent.click(screen.getByTestId("brik-ghost"));
      },
    },
  ];

  it.each(mountCases)(
    "TEST 5: clears stale User A media at the $name mount without a parent remount",
    async ({ mount }) => {
      mount();
      const textarea = await startJob();
      const gate = deferredForCurrentStream();
      await act(async () => {
        gate.resolve(snapshotA());
      });
      await waitFor(() => {
        expect(screen.getByText(A_DIAGNOSIS)).toBeTruthy();
      });
      expect(document.body.innerHTML).toContain(A_MIX_URL);

      await purgeTo("user-b");
      expectNoUserAResult();
      expect(screen.getByPlaceholderText("productor.chat.placeholder")).toBe(textarea);
    },
  );

  it("TEST 6: renders a fresh User B result after the switch", async () => {
    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    await startJob();
    const staleGate = deferredForCurrentStream();
    await purgeTo("user-b");
    await act(async () => {
      staleGate.resolve(snapshotA());
    });

    const bStreamGate = deferred<unknown>();
    mocks.streamGate = bStreamGate.promise;
    mocks.streamGateDeferred = bStreamGate;
    await startJob();
    await act(async () => {
      bStreamGate.resolve(snapshotB());
    });

    await waitFor(() => {
      expect(screen.getByText(B_DIAGNOSIS)).toBeTruthy();
    });
    expect(document.body.innerHTML).toContain(B_MIX_URL);
    expect(document.body.innerHTML).toContain(B_MASTER_URL);
    expectNoUserAResult();
  });

  it("TEST 7: passes an AbortSignal to chatWithBrik", async () => {
    mocks.chatWithBrik.mockImplementation(
      async (
        _sessionId: string,
        _message: string,
        _history: unknown,
        signal?: AbortSignal,
      ) => {
        mocks.chatSignal = signal ?? null;
        return { reply: "synthetic chat reply" };
      },
    );

    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    await typePrompt("synthetic chat prompt");
    await sendPrompt();
    await waitFor(() => {
      expect(mocks.chatWithBrik).toHaveBeenCalledTimes(1);
    });

    expect(mocks.chatSignal).toBeInstanceOf(AbortSignal);
    expect(mocks.chatSignal!.aborted).toBe(false);
  });

  it("TEST 8: identity purge aborts an in-flight chat request and rejects its response", async () => {
    const chatGate = deferred<{ reply: string }>();
    mocks.chatWithBrik.mockImplementation(
      async (
        _sessionId: string,
        _message: string,
        _history: unknown,
        signal?: AbortSignal,
      ) => {
        mocks.chatSignal = signal ?? null;
        return chatGate.promise;
      },
    );

    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    await typePrompt("user a chat draft");
    await sendPrompt();
    await waitFor(() => {
      expect(mocks.chatWithBrik).toHaveBeenCalledTimes(1);
    });

    await purgeTo("user-b");
    expect(mocks.chatSignal!.aborted).toBe(true);

    await act(async () => {
      chatGate.resolve({ reply: "STALE_CHAT_REPLY" });
    });
    await waitFor(() => {
      expect(mocks.store.appendMessage).not.toHaveBeenCalledWith(
        "session-a",
        expect.objectContaining({ content: "STALE_CHAT_REPLY" }),
      );
    });
    expect(screen.queryByText("STALE_CHAT_REPLY")).toBeNull();
  });

  it("TEST 9: an ignored chat abort cannot write stale state after purge", async () => {
    const chatGate = deferred<{
      reply: string;
      escalation: {
        action: string;
        job_kind: string;
        job_payload: { decision: string };
      };
    }>();
    mocks.chatWithBrik.mockImplementation(
      async (
        _sessionId: string,
        _message: string,
        _history: unknown,
        signal?: AbortSignal,
      ) => {
        mocks.chatSignal = signal ?? null;
        return chatGate.promise;
      },
    );

    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    await typePrompt("user a escalated chat draft");
    await sendPrompt();
    await waitFor(() => {
      expect(mocks.chatWithBrik).toHaveBeenCalledTimes(1);
    });

    await purgeTo("user-b");
    expect(mocks.chatSignal!.aborted).toBe(true);
    mocks.submitAgentJob.mockClear();

    await act(async () => {
      chatGate.resolve({
        reply: "STALE_IGNORED_REPLY",
        escalation: {
          action: "escalate_to_job",
          job_kind: "agent",
          job_payload: { decision: "auto" },
        },
      });
    });
    await waitFor(() => {
      expect(mocks.submitAgentJob).not.toHaveBeenCalled();
    });
    expect(screen.queryByText("STALE_IGNORED_REPLY")).toBeNull();
    expect(mocks.store.appendMessage).not.toHaveBeenCalledWith(
      "session-a",
      expect.objectContaining({ content: "STALE_IGNORED_REPLY" }),
    );
  });

  it("TEST 10: clears the composer draft and resets the route draft on identity change", async () => {
    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    const textarea = await typePrompt("user a retained draft");
    expect(textarea.value).toBe("user a retained draft");

    await purgeTo("user-b");
    expect(textarea.value).toBe("");

    const setComposerInput = vi.fn();
    const setSelectedRoute = vi.fn();
    clearAgentIdentityDrafts(setComposerInput, setSelectedRoute);
    expect(setComposerInput).toHaveBeenCalledWith("");
    expect(setSelectedRoute).toHaveBeenCalledWith("auto");
  });

  it("TEST 11: keeps composer and route drafts intact without an identity change", async () => {
    const view = render(
      <AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />,
    );
    const textarea = await typePrompt("user a retained draft");

    await act(async () => {
      view.rerender(
        <AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />,
      );
    });

    expect(textarea.value).toBe("user a retained draft");
  });

  it("TEST 12: a superseded same-epoch job cannot complete over a newer job", async () => {
    const releaseA = deferred<void>();
    const pendingB = deferred<unknown>();

    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    await startJobWithPendingFinalization(
      snapshotA(),
      releaseA,
      new DOMException("Aborted", "AbortError"),
      "operation a prompt",
    );
    mocks.streamAgentJobEvents.mockImplementationOnce(async function* () {
      await pendingB.promise;
    });

    await typePrompt("operation b prompt");
    await sendPrompt();
    await waitFor(() => {
      expect(mocks.submitAgentJob).toHaveBeenCalledTimes(2);
    });
    await waitFor(() => {
      expect(mocks.streamAgentJobEvents).toHaveBeenCalledTimes(2);
    });
    mocks.onPhaseChange.mockClear();

    expect(screen.getByText("productor.runningSeparating")).toBeTruthy();

    await act(async () => {
      releaseA.resolve();
    });
    await flushMicrotasks();

    expect(screen.queryByText(A_DIAGNOSIS)).toBeNull();
    expect(document.body.innerHTML).not.toContain(A_MIX_URL);
    expect(document.body.innerHTML).not.toContain(A_MASTER_URL);
    expect(mocks.onPhaseChange).not.toHaveBeenCalledWith("error");
    expect(screen.getByText("productor.runningSeparating")).toBeTruthy();
  });

  it("TEST 13: a superseded same-epoch outer-catch rejection cannot overwrite the newer job", async () => {
    const releaseA = deferred<void>();
    const pendingB = deferred<unknown>();

    // The stream loop rethrows only AbortError; a plain Error is swallowed by
    // the inner catch and never reaches the outer ownership guard.
    const staleOuterCatchRejection = new DOMException(
      "STALE_A_ERROR",
      "AbortError",
    );

    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    await startJobWithPendingFinalization(
      snapshotA(),
      releaseA,
      staleOuterCatchRejection,
      "operation a prompt",
    );
    mocks.streamAgentJobEvents.mockImplementationOnce(async function* () {
      await pendingB.promise;
    });

    await typePrompt("operation b prompt");
    await sendPrompt();
    await waitFor(() => {
      expect(mocks.submitAgentJob).toHaveBeenCalledTimes(2);
    });
    await waitFor(() => {
      expect(mocks.streamAgentJobEvents).toHaveBeenCalledTimes(2);
    });
    mocks.onPhaseChange.mockClear();

    await act(async () => {
      releaseA.resolve();
    });
    await flushMicrotasks();

    expect(screen.queryByRole("alert")?.textContent ?? "").not.toContain(
      "STALE_A_ERROR",
    );
    expect(screen.queryByRole("status")?.textContent ?? "").not.toContain(
      "productor.cancelled",
    );
    expect(mocks.onPhaseChange).not.toHaveBeenCalledWith("error");
    expect(screen.getByText("productor.runningSeparating")).toBeTruthy();
  });

  it("TEST 14: an older job cleanup cannot clear a newer job watchdog", async () => {
    const releaseA = deferred<void>();

    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    await startJobWithPendingFinalization(
      snapshotA(),
      releaseA,
      new DOMException("Aborted", "AbortError"),
      "watchdog a prompt",
    );
    mocks.streamAgentJobEvents.mockImplementationOnce(
      async function* (_jobId: string, signal?: AbortSignal) {
        await new Promise<void>((_resolve, reject) => {
          if (signal?.aborted) {
            reject(new DOMException("Aborted", "AbortError"));
            return;
          }
          signal?.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true },
          );
        });
      },
    );

    vi.useFakeTimers();
    await typePrompt("watchdog b prompt");
    await sendPrompt();
    await flushMicrotasks();
    await flushMicrotasks();
    expect(mocks.submitAgentJob).toHaveBeenCalledTimes(2);
    expect(mocks.streamAgentJobEvents).toHaveBeenCalledTimes(2);
    mocks.onPhaseChange.mockClear();

    await act(async () => {
      releaseA.resolve();
    });
    await flushMicrotasks();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_800_000);
    });
    await flushMicrotasks();

    const alertText = screen.queryByRole("alert")?.textContent ?? "";
    expect(alertText).toContain("productor.timeout");
    expect(alertText).not.toContain("productor.cancelled");
  });

  it("TEST 15: a normal single job still completes without being treated as stale", async () => {
    render(<AgentPanel sessionId="session-a" onPhaseChange={mocks.onPhaseChange} />);
    await startJob();

    await act(async () => {
      deferredForCurrentStream().resolve(snapshotA());
    });

    await waitFor(() => {
      expect(screen.getByText(A_DIAGNOSIS)).toBeTruthy();
    });
    expect(document.body.innerHTML).toContain(A_MIX_URL);
    expect(document.body.innerHTML).toContain(A_MASTER_URL);
    expect(mocks.onPhaseChange).toHaveBeenCalledWith("completed");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });
});

function deferredForCurrentStream(): Deferred<unknown> {
  if (!mocks.streamGateDeferred) {
    throw new Error("No deferred stream gate is registered for this test.");
  }
  return mocks.streamGateDeferred;
}
