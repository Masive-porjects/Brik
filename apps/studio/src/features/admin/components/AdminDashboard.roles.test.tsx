/**
 * Role management in the admin panel (two roles: admin and user). An admin
 * sees the role-change controls and can change other users' roles, but cannot
 * change their own role.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { AdminUser } from "../types";

const svc = vi.hoisted(() => ({
  checkIsAdmin: vi.fn(),
  fetchAdminUsers: vi.fn(),
  fetchAdminStats: vi.fn(),
  updateUserRole: vi.fn(),
  fetchRoleAuditLogs: vi.fn(),
}));

vi.mock("../services/adminService", () => svc);
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    t: (key: string, a?: unknown, b?: string) => (typeof a === "string" ? a : (b ?? key)),
    locale: "es",
  }),
}));
vi.mock("@/features/auth", () => ({
  useAuth: () => ({ user: { id: "me" }, isLoading: false, isSigningOut: false }),
  UserMenu: () => null,
}));
vi.mock("@/presentation/components/LanguageSwitcher", () => ({ default: () => null }));
vi.mock("@/presentation/components/ThemeToggle", () => ({ default: () => null }));
vi.mock("@/presentation/components/FloatingGhosts", () => ({ default: () => null }));
vi.mock("@/presentation/components/FloatingNotes", () => ({ default: () => null }));

import AdminDashboard from "./AdminDashboard";

const users: AdminUser[] = [
  { id: "me", email: "me@x.test", display_name: "Me", avatar_url: null, role: "admin", created_at: "2026-01-01" },
  { id: "ana", email: "ana@x.test", display_name: "Ana", avatar_url: null, role: "admin", created_at: "2026-01-01" },
  { id: "leo", email: "leo@x.test", display_name: "Leo", avatar_url: null, role: "user", created_at: "2026-01-01" },
];

function rowOf(name: string): HTMLElement {
  return screen.getByText(name).closest("tr") as HTMLElement;
}

beforeEach(() => {
  svc.checkIsAdmin.mockResolvedValue(true);
  svc.fetchAdminUsers.mockResolvedValue({ users, totalCount: users.length });
  svc.fetchAdminStats.mockResolvedValue({ total: 3, admins: 2, users: 1 });
  svc.fetchRoleAuditLogs.mockResolvedValue({ logs: [], totalCount: 0 });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("AdminDashboard role controls", () => {
  it("an admin can change other users' roles, only to user or admin", async () => {
    render(<AdminDashboard />);
    await screen.findByText("Leo");

    const trigger = within(rowOf("Leo")).getByRole("button", { name: /Usuario/ });
    fireEvent.click(trigger);
    const menu = within(rowOf("Leo"));
    expect(menu.getByText("Asignar Rol")).toBeTruthy();
    const options = menu.getAllByRole("button").map((b) => b.textContent?.trim());
    expect(options).toEqual(expect.arrayContaining(["Usuario", "Admin"]));
    expect(options.some((o) => /super/i.test(o ?? ""))).toBe(false);

    expect(within(rowOf("Ana")).getByRole("button", { name: /Admin/ })).toBeTruthy();
  });

  it("an admin cannot edit their own row", async () => {
    render(<AdminDashboard />);
    await screen.findByText("Ana");

    expect(within(rowOf("Me")).queryByRole("button")).toBeNull();
    expect(within(rowOf("Ana")).getByRole("button", { name: /Admin/ })).toBeTruthy();
  });

  it("shows the database error when the role change fails", async () => {
    svc.updateUserRole.mockRejectedValue(
      new Error("Acceso denegado: No puedes cambiar tu propio rol.")
    );
    render(<AdminDashboard />);
    await screen.findByText("Leo");

    fireEvent.click(within(rowOf("Leo")).getByRole("button", { name: /Usuario/ }));
    fireEvent.click(within(rowOf("Leo")).getByRole("button", { name: "Admin" }));
    fireEvent.click(await screen.findByText("Confirmar y Registrar"));

    await waitFor(() =>
      expect(
        screen.getByText("Acceso denegado: No puedes cambiar tu propio rol.")
      ).toBeTruthy()
    );
    expect(svc.updateUserRole).toHaveBeenCalledWith("leo", "admin");
  });
});
