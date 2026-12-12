/**
 * The "¿Cómo deseas trabajar esta pista?" window (Bloque 5, R3): its second
 * option is "Brik IA te recomienda" wherever BRIK_AI_RECOMMEND is on, for every
 * user, and the locked "Próximamente" card everywhere else. Manual stays the
 * same.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const flags = vi.hoisted(() => ({ brik_ai_recommend: false, brik_ai_llm: false, loaded: true, failed: false }));
vi.mock("@/features/brik-ai/useBrikFeatures", () => ({ useBrikFeatures: () => flags }));
const auth = vi.hoisted(() => ({ user: { id: "u-1" } as { id: string } | null }));
vi.mock("@/features/auth", () => ({ useAuth: () => auth }));
// Brik IA is for admins (role gating S2); every case below is an admin unless it says otherwise.
const access = vi.hoisted(() => ({ full: true }));
vi.mock("@/features/auth/hooks/useHasFullAccess", () => ({ useHasFullAccess: () => access.full }));
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

import SelectWorkflowModal from "./SelectWorkflowModal";

describe("SelectWorkflowModal", () => {
  beforeEach(() => {
    flags.brik_ai_recommend = false;
    flags.loaded = true;
    flags.failed = false;
    auth.user = { id: "u-1" };
    access.full = true;
  });
  afterEach(() => cleanup());

  it("offers Brik IA te recomienda and confirms it as the ai mode when the flag is on", () => {
    flags.brik_ai_recommend = true;
    const onConfirm = vi.fn();
    render(<SelectWorkflowModal isOpen onConfirm={onConfirm} />);

    expect(screen.getByText("workflow.brikTitle")).toBeTruthy();
    expect(screen.getByText("workflow.brikBadge")).toBeTruthy();
    expect(screen.queryByText("workflow.lockedBadge")).toBeNull();

    fireEvent.click(screen.getByText("workflow.brikTitle"));
    fireEvent.click(screen.getByText("workflow.continueBrik"));

    expect(onConfirm).toHaveBeenCalledWith("ai");
  });

  it("keeps the locked card and confirms manual when the flag is off", () => {
    const onConfirm = vi.fn();
    render(<SelectWorkflowModal isOpen onConfirm={onConfirm} />);

    expect(screen.getByText("workflow.lockedBadge")).toBeTruthy();
    expect(screen.queryByText("workflow.brikTitle")).toBeNull();

    fireEvent.click(screen.getByText("workflow.continueManual"));

    expect(onConfirm).toHaveBeenCalledWith("manual");
  });

  it("keeps Manual as the default choice", () => {
    flags.brik_ai_recommend = true;
    const onConfirm = vi.fn();
    render(<SelectWorkflowModal isOpen onConfirm={onConfirm} />);

    fireEvent.click(screen.getByText("workflow.continueManual"));

    expect(onConfirm).toHaveBeenCalledWith("manual");
  });

  it("asks a guest to sign in instead of offering a proposal it cannot keep", () => {
    flags.brik_ai_recommend = true;
    auth.user = null;
    const onConfirm = vi.fn();
    render(<SelectWorkflowModal isOpen onConfirm={onConfirm} />);

    expect(screen.getByText("workflow.brikAccountBadge")).toBeTruthy();
    expect(screen.getByText("workflow.brikAccountMessage")).toBeTruthy();
    expect(screen.queryByText("workflow.continueBrik")).toBeNull();

    fireEvent.click(screen.getByText("workflow.continueManual"));
    expect(onConfirm).toHaveBeenCalledWith("manual");
  });

  it("keeps Brik IA visible but locked for a signed-in common user (role gating S2)", () => {
    flags.brik_ai_recommend = true;
    access.full = false;
    const onConfirm = vi.fn();
    render(<SelectWorkflowModal isOpen onConfirm={onConfirm} />);

    // The entry point stays discoverable…
    expect(screen.getByText("workflow.brikTitle")).toBeTruthy();
    expect(screen.getByText("workflow.brikAdminBadge")).toBeTruthy();
    expect(screen.getByText("workflow.statusAdminOnly")).toBeTruthy();
    expect(screen.getByText("access.aiAdminOnly")).toBeTruthy();
    // …but it can never be selected.
    expect(screen.queryByText("workflow.continueBrik")).toBeNull();
    expect(screen.queryByText("workflow.brikBadge")).toBeNull();

    // Tapping the locked card surfaces the reason as an announced notice.
    fireEvent.click(screen.getByText("workflow.brikTitle"));
    expect(screen.getByRole("alert").textContent).toContain("access.aiAdminOnly");

    fireEvent.click(screen.getByText("workflow.continueManual"));
    expect(onConfirm).toHaveBeenCalledWith("manual");
  });

  it.each([
    ["while the flags load", { loaded: false, failed: false }, "workflow.brikLoadingBadge"],
    ["when the flags cannot be read", { loaded: true, failed: true }, "workflow.brikUnavailableBadge"],
  ])("shows Brik IA, not Próximamente, %s", (_label, state, badge) => {
    Object.assign(flags, state);
    render(<SelectWorkflowModal isOpen onConfirm={vi.fn()} />);

    expect(screen.getByText(badge)).toBeTruthy();
    expect(screen.getByText("workflow.brikTitle")).toBeTruthy();
    expect(screen.queryByText("workflow.lockedBadge")).toBeNull();
    expect(screen.queryByText("workflow.continueBrik")).toBeNull();
  });
});
