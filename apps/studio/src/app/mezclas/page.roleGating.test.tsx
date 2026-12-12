/**
 * Brik IA in the studio is for admins only (role gating S2): a common user sees
 * no proposal card and no "open Brik" button, only a LOCKED agent entry point
 * that explains the restriction, and the studio never asks the backend for a
 * recommendation. An admin keeps all of it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

const access = vi.hoisted(() => ({ full: false }));
const nav = vi.hoisted(() => ({ search: "" }));
const brikDeps = vi.hoisted(() => ({ calls: [] as Array<{ enabled: boolean; autoCreate: boolean }> }));

vi.mock("@/features/auth/hooks/useHasFullAccess", () => ({ useHasFullAccess: () => access.full }));
vi.mock("@/features/auth", () => ({ useAuth: () => ({ user: { id: "u-1" }, isLoading: false }) }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));
vi.mock("next/dynamic", () => ({
  default: () =>
    function BrikCardStub() {
      return <div data-testid="brik-card" />;
    },
}));
vi.mock("@/i18n", () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
vi.mock("@/components/LicenseGuard", () => ({ default: ({ children }: { children: ReactNode }) => <>{children}</> }));
vi.mock("@/components/MobileDrawer", () => ({ default: () => null }));
vi.mock("@/components/dock/ModuleDock", () => ({ default: () => null }));
vi.mock("@/components/dock/DockTelemetryTile", () => ({ lufsReading: () => null }));
vi.mock("@/components/ModuleSheet", () => ({ default: () => null }));
vi.mock("@/components/PaintedModule", () => ({ default: () => null }));
vi.mock("@/components/Player", () => ({ default: () => null }));
vi.mock("@/components/ComingSoonNotice", () => ({ ComingSoonNotice: () => <div data-testid="coming-soon" /> }));
vi.mock("@/shared/useIsMobile", () => ({ useIsMobile: () => false }));
vi.mock("@/features/mastering/studioBackend", () => ({ playerSources: () => null }));
vi.mock("@/features/mastering", () => ({
  useMastering: () => workflow,
  MasteringHeader: () => null,
  MasteringOverlays: () => null,
  MasteringCanvas: () => null,
  AnalysisSidebar: () => null,
  MobileMasteringView: () => null,
  ConsolidateMasterModal: () => null,
  SelectWorkflowModal: () => null,
  AgentSidebar: ({ locked }: { locked?: boolean }) => (
    <div data-testid="agent-sidebar" data-locked={locked ? "true" : "false"} />
  ),
}));
vi.mock("@/features/remastering-history", () => ({ LibraryView: () => null }));
vi.mock("@/features/mastering/components/AgentStemStack", () => ({ default: () => null }));
vi.mock("@/presentation/components/PanelErrorBoundary", () => ({
  default: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock("@/features/mastering/store/agentStudioStore", () => ({
  useAgentStudioStore: (select: (s: object) => unknown) =>
    select({ completedStems: [], activeStemSessionId: null, stemPresence: {} }),
}));
vi.mock("@/features/tracks", () => ({ fetchUserTracks: vi.fn(), renameTrackDraft: vi.fn() }));
vi.mock("@/features/brik-ai/useBrikFeatures", () => ({
  useBrikFeatures: () => ({
    brik_ai_recommend: true,
    brik_ai_llm: true,
    master_genre_targets: true,
    loaded: true,
    failed: false,
  }),
}));
vi.mock("@/features/brik-ai/useBrikRecommendation", () => ({
  useBrikRecommendation: (deps: { enabled: boolean; autoCreate: boolean }) => {
    brikDeps.calls.push({ enabled: deps.enabled, autoCreate: deps.autoCreate });
    return { record: null, phase: "idle", progress: null, error: null, mixSkipped: false };
  },
}));
vi.mock("@/features/mastering/components/LoudnessShortfallNote", () => ({ LoudnessShortfallNote: () => null }));
vi.mock("@/presentation/components/FloatingReportCard", () => ({ default: () => null }));

const workflow = {
  session: { session_id: "s-1", project_id: "p-1", analysis: {} },
  studio: null,
  loading: false,
  processing: false,
  isLoadingTrackProject: false,
  currentTrack: null,
  handleOpenProject: vi.fn(),
};

import MezclasPage from "./page";

beforeEach(() => {
  brikDeps.calls = [];
  nav.search = "project=p-1";
});
afterEach(cleanup);

describe("/mezclas Brik IA by role", () => {
  it("a common user sees no Brik IA proposal but a locked chat entry point, and the studio never asks for a recommendation", () => {
    access.full = false;
    render(<MezclasPage />);

    expect(screen.queryByTestId("brik-open")).toBeNull();
    expect(screen.queryByTestId("brik-card")).toBeNull();
    // The AI entry point stays visible (discoverable) but locked.
    expect(screen.getByTestId("agent-sidebar").getAttribute("data-locked")).toBe("true");
    expect(brikDeps.calls.every((c) => !c.enabled && !c.autoCreate)).toBe(true);
  });

  it("a common user asking for ?mode=ai lands in the manual studio, not Brik IA", () => {
    access.full = false;
    nav.search = "project=p-1&mode=ai";
    render(<MezclasPage />);

    expect(screen.queryByTestId("brik-card")).toBeNull();
    expect(screen.getByTestId("coming-soon").closest("[aria-hidden]")?.getAttribute("aria-hidden")).toBe("true");
    expect(brikDeps.calls.every((c) => !c.enabled && !c.autoCreate)).toBe(true);
  });

  it("an admin keeps the Brik IA button and the agent chat", () => {
    access.full = true;
    render(<MezclasPage />);

    expect(screen.getByTestId("brik-open")).toBeTruthy();
    expect(screen.getByTestId("agent-sidebar").getAttribute("data-locked")).toBe("false");
    expect(brikDeps.calls.some((c) => c.enabled)).toBe(true);
  });

  it("an admin arriving with ?mode=ai gets the proposal card", () => {
    access.full = true;
    nav.search = "project=p-1&mode=ai";
    render(<MezclasPage />);

    expect(screen.getByTestId("brik-card")).toBeTruthy();
  });
});
