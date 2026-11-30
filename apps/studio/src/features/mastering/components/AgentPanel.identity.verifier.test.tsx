import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
if (typeof Element !== "undefined" && !Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => undefined;
if (typeof window !== "undefined" && !window.matchMedia) window.matchMedia = (() => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined })) as typeof window.matchMedia;
const v = vi.hoisted(() => ({
  revokeAllBlobCaches: vi.fn(), resetAgentStudioStore: vi.fn(), resetAudioPlayer: vi.fn(), idbClearSessionKeys: vi.fn(async () => undefined),
  store: { messagesBySession: {} as Record<string, unknown[]>, activeStemSessionId: null as string | null, completedStems: [] as string[], stemPresence: {} as Record<string, boolean>, appendMessage: vi.fn(), clearStems: vi.fn(), beginStemJob: vi.fn(), setCompletedStems: vi.fn() },
  chatWithBrik: vi.fn(), submitAgentJob: vi.fn(), streamAgentJobEvents: vi.fn(), getAgentJobStatus: vi.fn(),
  streamGate: Promise.resolve(undefined) as Promise<unknown>, streamSignal: null as AbortSignal | null, chatSignal: null as AbortSignal | null, onPhaseChange: vi.fn(), revokeCallsAtNotify: -1, unsubscribeCalls: 0,
}));
vi.mock("@/adapters/api/blobCache", () => ({ revokeAllBlobCaches: v.revokeAllBlobCaches }));
vi.mock("@/features/audio/store/audioPlayerStore", () => ({ resetAudioPlayer: v.resetAudioPlayer }));
vi.mock("@/features/mastering/store/agentStudioStore", () => ({ hydrateAgentStudioStore: vi.fn(async () => undefined), resetAgentStudioStore: v.resetAgentStudioStore, useAgentStudioStore: (s: (x: typeof v.store) => unknown) => s(v.store) }));
vi.mock("@/lib/idbStore", () => ({ idbClearSessionKeys: v.idbClearSessionKeys, SESSION_KEY_PREFIXES: ["waveai-", "waveia_"] }));
vi.mock("@/i18n", () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
vi.mock("@/i18n/useTranslation", () => ({ useTranslation: () => ({ t: (k: string, f?: string) => f ?? k }) }));
vi.mock("framer-motion", () => { const m = new Proxy({}, { get: (_t, k) => String(k) }); return { motion: m, AnimatePresence: ({ children }: { children: React.ReactNode }) => children }; });
vi.mock("gsap", () => ({ default: { to: () => ({ kill: () => undefined }), set: () => undefined } }));
vi.mock("@/presentation/components/MixWaveformAB", () => ({ default: ({ originalUrl, mixedUrl }: { originalUrl: string; mixedUrl: string }) => (<><audio data-testid="before" src={originalUrl} /><audio data-testid="master" src={mixedUrl} /></>) }));
vi.mock("@/features/mastering/components/AgentStemStack", () => ({ default: () => null }));
vi.mock("@/adapters/api/useAuthorizedMediaUrl", () => ({ needsAuthorizedFetch: () => false, useAuthorizedMediaUrl: (u: string | null) => ({ src: u, loading: false, error: null }) }));
vi.mock("@/lib/api", () => ({ chatWithBrik: v.chatWithBrik, submitAgentJob: v.submitAgentJob, streamAgentJobEvents: v.streamAgentJobEvents, getAgentJobStatus: v.getAgentJobStatus, getAudioUrl: (id: string) => `/api/audio/${id}/original`, getMixAudioUrl: (id: string) => `/api/audio/${id}/mix` }));
vi.mock("@/lib/audioUtils", () => ({ genreDisplayLabel: (x: string) => x, hasCompletedMix: () => false, isPresetCompleted: () => false }));
vi.mock("@/presentation/components/ModulePanel", () => ({ default: () => null }));
vi.mock("@/presentation/components/StemSplitter", () => ({ default: () => null }));
vi.mock("@/presentation/components/MixPanel", () => ({ default: () => null }));
vi.mock("@/presentation/components/MixGateNotice", () => ({ default: () => null }));
vi.mock("@/presentation/components/SongStarter", () => ({ default: () => null }));
vi.mock("@/presentation/components/AlbumMastering", () => ({ default: () => null }));
vi.mock("@/presentation/components/AnalysisPanel", () => ({ default: () => null }));
vi.mock("@/presentation/components/StereoField", () => ({ default: () => null }));
vi.mock("@/adapters/api/mediaSession", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/adapters/api/mediaSession")>();
  return {
    ...actual,
    subscribeMediaIdentityEpoch: (listener: () => void) => {
      const off = actual.subscribeMediaIdentityEpoch(listener);
      return () => {
        v.unsubscribeCalls += 1;
        off();
      };
    },
  };
});
import { bumpMediaIdentityEpoch, currentMediaIdentityEpoch, subscribeMediaIdentityEpoch } from "@/adapters/api/mediaSession";
import { purgeUserScopedState } from "@/lib/purgeUserState";
import AgentPanel from "./AgentPanel";
const STALE = "VERIFIER_STALE_DIAGNOSIS", MIX = "https://r2.example.test/v/stale-mix.wav?X-Amz-Signature=x", MASTER = "https://r2.example.test/v/stale-master.wav?X-Amz-Signature=x";
function deferred<T>() { let r!: (x: T) => void; const promise = new Promise<T>((res) => { r = res; }); return { promise, resolve: r }; }
function stale() { return { job_id: "vjob", kind: "agent", status: "completed", progress: 100, stage: null, session_id: "vs", result: { session_id: "vs", diagnosis: STALE, narrative: [], iterations: 1, intent: {}, analysis: null, verdict: null, decision: null, mix_metrics: null, master_metrics: { source: "mix" }, tools_executed: [], audio: { mix: { r2_key: "v/mix", url: MIX, local_path: null, durable: true, note: null }, master: { r2_key: "v/master", url: MASTER, local_path: null, durable: true, note: null } }, change_report: null } }; }
async function startJob() { const ta = screen.getByPlaceholderText("productor.chat.placeholder") as HTMLTextAreaElement; await act(async () => { fireEvent.change(ta, { target: { value: "v prompt" } }); }); const btn = screen.getByText("productor.chat.send").closest("button"); await act(async () => { fireEvent.click(btn!); }); await waitFor(() => expect(v.streamAgentJobEvents).toHaveBeenCalled()); }
beforeEach(() => { cleanup(); v.revokeAllBlobCaches.mockClear(); v.onPhaseChange.mockClear(); v.streamSignal = null; v.chatSignal = null; v.unsubscribeCalls = 0; v.revokeCallsAtNotify = -1; v.chatWithBrik.mockReset().mockResolvedValue({ reply: "v reply", escalation: { action: "escalate_to_job", job_kind: "agent", job_payload: { decision: "auto" } } }); v.submitAgentJob.mockReset().mockResolvedValue({ job_id: "vjob", session_id: "vs", status: "processing", poll_url: "/api/jobs/agent/vjob" }); v.getAgentJobStatus.mockReset().mockResolvedValue({ status: "processing" }); });
afterEach(cleanup);
describe("C7.2 verifier regression probes", () => {
  it("V1: purge bumps the epoch, notifies before revocation, unsubscribe stops notifications", async () => {
    const listener = vi.fn(() => { v.revokeCallsAtNotify = v.revokeAllBlobCaches.mock.calls.length; });
    const off = subscribeMediaIdentityEpoch(listener);
    const before = currentMediaIdentityEpoch();
    await purgeUserScopedState();
    expect(currentMediaIdentityEpoch()).toBe(before + 1);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(v.revokeCallsAtNotify).toBe(0);
    off(); bumpMediaIdentityEpoch();
    expect(listener).toHaveBeenCalledTimes(1);
  });
  it("V2: stale stream result is rejected after purge even when AbortSignal cancellation is ignored", async () => {
    const gate = deferred<unknown>(); v.streamGate = gate.promise;
    v.streamAgentJobEvents.mockReset().mockImplementation(async function* (_id: string, signal: AbortSignal) { v.streamSignal = signal; yield await v.streamGate; });
    render(<AgentPanel sessionId="vs" onPhaseChange={v.onPhaseChange} />);
    await startJob();
    expect(v.streamSignal!.aborted).toBe(false);
    await act(async () => { await purgeUserScopedState(); });
    expect(v.streamSignal!.aborted).toBe(true);
    v.onPhaseChange.mockClear();
    await act(async () => { gate.resolve(stale()); });
    await waitFor(() => expect(v.getAgentJobStatus).not.toHaveBeenCalled());
    expect(document.body.innerHTML).not.toContain(STALE);
    expect(document.body.innerHTML).not.toContain(MIX);
    expect(document.body.innerHTML).not.toContain(MASTER);
    expect(v.onPhaseChange).not.toHaveBeenCalledWith("completed");
  });
  it("V3: unmount aborts an active chat request and unsubscribes from epoch", async () => {
    const chatGate = deferred<{ reply: string }>();
    v.chatWithBrik.mockReset().mockImplementation(async (_sid: string, _message: string, _history: unknown, signal?: AbortSignal) => {
      v.chatSignal = signal ?? null;
      return chatGate.promise;
    });
    const view = render(<AgentPanel sessionId="vs" onPhaseChange={v.onPhaseChange} />);
    const ta = screen.getByPlaceholderText("productor.chat.placeholder") as HTMLTextAreaElement;
    await act(async () => { fireEvent.change(ta, { target: { value: "v chat draft" } }); });
    const send = screen.getByText("productor.chat.send").closest("button");
    await act(async () => { fireEvent.click(send!); });
    await waitFor(() => expect(v.chatWithBrik).toHaveBeenCalledTimes(1));
    expect(v.chatSignal!.aborted).toBe(false);
    view.unmount();
    expect(v.chatSignal!.aborted).toBe(true);
    expect(v.unsubscribeCalls).toBe(1);
    await act(async () => { chatGate.resolve({ reply: "V3_STALE_CHAT_REPLY" }); });
    expect(document.body.innerHTML).not.toContain("V3_STALE_CHAT_REPLY");
  });
});
