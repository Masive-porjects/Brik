/**
 * useMasteringWorkflow — identidad explícita en lecturas de sesión (D2).
 *
 *  W1. waitForAnalysis: un 401 se propaga de inmediato, no se convierte en timeout.
 *  W2. waitForAnalysis: un 404 conserva su tratamiento (null sin reintentos).
 *  W3. waitForAnalysis: la identidad explícita llega a getSession.
 *  W4. Restauración guest: mientras Auth carga, no lee la sesión guest.
 *  W5. Restauración guest: tras cargar sin usuario, usa anonymous-demo explícito.
 *  W6. Restauración guest: un 401 no borra el puntero de sesión guest.
 *  W7. Restauración guest: un 404 sí borra el puntero (comportamiento actual).
 */
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => {
  class ApiError extends Error {
    status: number;
    hasDetail: boolean;

    constructor(message: string, status: number, hasDetail = true) {
      super(message);
      this.name = "ApiError";
      this.status = status;
      this.hasDetail = hasDetail;
    }
  }

  return {
    ApiError,
    DEFAULT_PARAMS: {},
    getSession: vi.fn(),
    getProcessingProgress: vi.fn(),
    uploadAudio: vi.fn(),
    processAudio: vi.fn(),
    downloadMastered: vi.fn(),
    splitStems: vi.fn(),
    resetSession: vi.fn(),
  };
});

vi.mock("@/components/DeliveryPanel", () => ({ PLATFORM_DEFAULTS: {} }));
vi.mock("@/components/StemSplitter", () => ({
  createDefaultStemState: () => ({}),
}));
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    t: (_key: string, fallback?: string) => fallback ?? _key,
    locale: "es",
  }),
}));
vi.mock("@/features/auth/hooks/useAuth", () => ({
  useAuth: () => mockUseAuth(),
}));
vi.mock("@/features/tracks", () => ({
  extractAudioMetadata: vi.fn(),
  uploadOriginalToR2: vi.fn(),
  R2_PATH_PREFIX: "r2:",
  createTrackRecord: vi.fn(),
  updateTrackStatus: vi.fn(async () => undefined),
  uploadMasterAudio: vi.fn(),
  createMasterRecord: vi.fn(),
  clearTrackDraft: vi.fn(),
  getOriginalSignedUrl: vi.fn(),
  logTrackEvent: vi.fn(),
}));
vi.mock("./useAutosaveDraft", () => ({
  useAutosaveDraft: () => ({ autosaveStatus: "idle", forceSave: vi.fn() }),
}));
vi.mock("@/lib/idbStore", () => ({
  idbGetSession: vi.fn(async () => undefined),
  idbSetSession: vi.fn(async () => undefined),
  idbDelSession: vi.fn(async () => undefined),
  idbMigrateFromLocalStorage: vi.fn(async () => undefined),
}));

const { mockUseAuth } = vi.hoisted(() => ({ mockUseAuth: vi.fn() }));

import { ApiError, getSession } from "@/lib/api";
import { idbDelSession } from "@/lib/idbStore";
import { useMasteringWorkflow, waitForAnalysis } from "./useMasteringWorkflow";

const mockGetSession = vi.mocked(getSession);
const mockIdbDelSession = vi.mocked(idbDelSession);
const GUEST_SESSION_KEY = "waveai-active-session";
const GUEST_SESSION_ID = "sid-guest";

/** Lets the restore effect's pending promises settle without fake timers. */
async function flushPending() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

describe("waitForAnalysis — errores de autenticación", () => {
  beforeEach(() => {
    mockGetSession.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("W1: un 401 se propaga de inmediato y no se convierte en timeout", async () => {
    vi.useFakeTimers();
    mockGetSession.mockRejectedValue(new ApiError("Unauthorized", 401));

    const outcome = waitForAnalysis("s1", 10_000).then(
      (value) => ({ ok: true as const, value }),
      (error: unknown) => ({ ok: false as const, error }),
    );
    await vi.advanceTimersByTimeAsync(20_000);
    const result = await outcome;

    if (result.ok) throw new Error("waitForAnalysis resolved; expected a 401 rejection");
    expect(result.error).toMatchObject({ status: 401 });
    expect(mockGetSession).toHaveBeenCalledTimes(1);
  });

  it("W2: un 404 conserva el resultado null sin reintentar", async () => {
    mockGetSession.mockRejectedValue(new ApiError("Session not found", 404));

    await expect(waitForAnalysis("s1", 5_000)).resolves.toBeNull();
    expect(mockGetSession).toHaveBeenCalledTimes(1);
  });

  it("W3: pasa la identidad explícita a getSession", async () => {
    mockGetSession.mockResolvedValue({
      session_id: "s1",
      analysis: { detected_genre: "other" },
    } as never);

    await expect(waitForAnalysis("s1", 5_000, "anonymous-demo")).resolves.toMatchObject({
      session_id: "s1",
    });
    expect(mockGetSession).toHaveBeenCalledWith("s1", "anonymous-demo");
  });
});

describe("restauración guest — identidad explícita", () => {
  beforeEach(() => {
    mockGetSession.mockReset();
    mockIdbDelSession.mockClear();
    mockUseAuth.mockReturnValue({ user: null, isLoading: true });
    sessionStorage.clear();
    sessionStorage.setItem(GUEST_SESSION_KEY, GUEST_SESSION_ID);
  });

  afterEach(() => {
    cleanup();
    sessionStorage.clear();
  });

  it("W4: no lee la sesión guest mientras Auth está cargando", async () => {
    renderHook(() => useMasteringWorkflow());

    await flushPending();

    expect(mockGetSession).not.toHaveBeenCalled();
  });

  it("W5: tras cargar sin usuario lee la sesión con anonymous-demo explícito", async () => {
    mockGetSession.mockResolvedValue({
      session_id: GUEST_SESSION_ID,
      status: "completed",
      analysis: null,
    } as never);
    const { rerender } = renderHook(() => useMasteringWorkflow());
    mockUseAuth.mockReturnValue({ user: null, isLoading: false });
    rerender();

    await waitFor(() =>
      expect(mockGetSession).toHaveBeenCalledWith(GUEST_SESSION_ID, "anonymous-demo"),
    );
  });

  it("W6: un 401 no borra el puntero de sesión guest", async () => {
    mockUseAuth.mockReturnValue({ user: null, isLoading: false });
    mockGetSession.mockRejectedValue(new ApiError("Unauthorized", 401));

    renderHook(() => useMasteringWorkflow());

    await waitFor(() => expect(mockGetSession).toHaveBeenCalled());
    await flushPending();

    expect(mockIdbDelSession).not.toHaveBeenCalledWith(GUEST_SESSION_KEY);
    expect(sessionStorage.getItem(GUEST_SESSION_KEY)).toBe(GUEST_SESSION_ID);
  });

  it("W7: un 404 sí borra el puntero de sesión guest", async () => {
    mockUseAuth.mockReturnValue({ user: null, isLoading: false });
    mockGetSession.mockRejectedValue(new ApiError("Session not found", 404));

    renderHook(() => useMasteringWorkflow());

    await waitFor(() => expect(mockIdbDelSession).toHaveBeenCalledWith(GUEST_SESSION_KEY));
    expect(sessionStorage.getItem(GUEST_SESSION_KEY)).toBeNull();
  });
});
