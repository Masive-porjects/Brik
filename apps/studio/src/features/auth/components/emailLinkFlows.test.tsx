/**
 * Email link flows (P0): signup confirmation and password recovery send the
 * user to /auth/confirm on the SAME origin, and a dead link shows a friendly
 * message instead of Supabase's technical text.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import es from "@/i18n/locales/es.json";

const push = vi.fn();
const refresh = vi.fn();
let search = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, refresh, replace: vi.fn() }),
  useSearchParams: () => search,
  usePathname: () => "/login",
}));

const auth = {
  signUp: vi.fn(),
  signInWithPassword: vi.fn(),
  signInWithOAuth: vi.fn(),
  resetPasswordForEmail: vi.fn(),
  updateUser: vi.fn(),
  getSession: vi.fn().mockResolvedValue({ data: { session: null } }),
};
vi.mock("@/lib/supabase/client", () => ({ createClient: () => ({ auth }) }));

function translate(key: string, fallback?: string): string {
  const value = key.split(".").reduce<unknown>(
    (node, part) => (node as Record<string, unknown> | undefined)?.[part],
    es,
  );
  return typeof value === "string" ? value : (fallback ?? key);
}
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ t: translate, locale: "es", setLocale: vi.fn(), isEs: true, isEn: false }),
}));

import LoginForm from "./LoginForm";
import RegisterForm from "./RegisterForm";
import ForgotPasswordForm from "./ForgotPasswordForm";
import ResetPasswordForm from "./ResetPasswordForm";

const LINK_INVALID_ES =
  "El enlace expiró o se abrió en otro navegador. Inicia sesión con tu correo y contraseña";

afterEach(cleanup);

beforeEach(() => {
  search = new URLSearchParams();
  push.mockReset();
  refresh.mockReset();
  Object.values(auth).forEach((fn) => fn.mockReset());
  auth.getSession.mockResolvedValue({ data: { session: null } });
});

describe("LoginForm with a dead email link", () => {
  it.each([
    "link_invalid",
    "PKCE code verifier not found in storage. This can happen if the auth flow was initiated in a different browser or device, or if the storage was cleared.",
  ])("shows the friendly Spanish message for ?error=%s", async (error) => {
    search = new URLSearchParams({ error });

    render(<LoginForm />);

    expect((await screen.findAllByText(LINK_INVALID_ES)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/PKCE|code verifier/)).toBeNull();
  });

  it("offers the password recovery link in the email form", async () => {
    render(<LoginForm />);

    fireEvent.click(await screen.findByText(es.auth.continueWithEmail));

    expect((await screen.findByText(es.auth.forgotPasswordLink)).closest("a")?.getAttribute("href")).toBe(
      "/forgot-password",
    );
  });
});

describe("RegisterForm", () => {
  it("asks Supabase to send the confirmation link to /auth/confirm on this origin", async () => {
    auth.signUp.mockResolvedValue({ data: { user: { identities: [{}] }, session: null }, error: null });
    render(<RegisterForm />);
    fireEvent.click(await screen.findByText(es.auth.registerWithEmail));

    fireEvent.change(await screen.findByPlaceholderText("Sound Producer"), { target: { value: "Nueva Persona" } });
    const email = screen.getByPlaceholderText("producer@brik.audio");
    fireEvent.change(email, { target: { value: "nueva@waveia.test" } });
    fireEvent.change(screen.getByPlaceholderText("••••••••"), { target: { value: "Segura#2026" } });
    fireEvent.submit(email.closest("form")!);

    await waitFor(() => expect(auth.signUp).toHaveBeenCalledTimes(1));
    expect(auth.signUp.mock.calls[0][0].options.emailRedirectTo).toBe(
      `${window.location.origin}/auth/confirm?next=%2F`,
    );
  });
});

describe("ForgotPasswordForm", () => {
  it("sends the reset email to /auth/confirm on this origin and does not reveal if the account exists", async () => {
    auth.resetPasswordForEmail.mockResolvedValue({ data: {}, error: null });
    render(<ForgotPasswordForm />);

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "nueva@waveia.test" } });
    fireEvent.click(screen.getByRole("button", { name: es.auth.forgotPasswordButton }));

    await screen.findByText(es.auth.forgotPasswordSent);
    expect(auth.resetPasswordForEmail).toHaveBeenCalledWith("nueva@waveia.test", {
      redirectTo: `${window.location.origin}/auth/confirm?next=%2Freset-password`,
    });
  });

  it("shows the same confirmation when Supabase reports an error", async () => {
    auth.resetPasswordForEmail.mockResolvedValue({ data: {}, error: { message: "User not found" } });
    render(<ForgotPasswordForm />);

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "nadie@waveia.test" } });
    fireEvent.click(screen.getByRole("button", { name: es.auth.forgotPasswordButton }));

    await screen.findByText(es.auth.forgotPasswordSent);
    expect(screen.queryByText("User not found")).toBeNull();
  });
});

describe("ResetPasswordForm", () => {
  function fill(password: string, confirm: string) {
    fireEvent.change(screen.getByLabelText(es.auth.newPasswordLabel), { target: { value: password } });
    fireEvent.change(screen.getByLabelText(es.auth.confirmPasswordLabel), { target: { value: confirm } });
    fireEvent.click(screen.getByRole("button", { name: es.auth.resetPasswordButton }));
  }

  it("updates the password and goes home", async () => {
    auth.updateUser.mockResolvedValue({ data: { user: {} }, error: null });
    render(<ResetPasswordForm />);

    fill("Nueva#Clave1", "Nueva#Clave1");

    await waitFor(() => expect(auth.updateUser).toHaveBeenCalledWith({ password: "Nueva#Clave1" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/"));
  });

  it("refuses two different passwords", async () => {
    render(<ResetPasswordForm />);

    fill("Nueva#Clave1", "Otra#Clave22");

    await screen.findByText(es.auth.passwordsDontMatch);
    expect(auth.updateUser).not.toHaveBeenCalled();
  });

  it("refuses a weak password with the register rules", async () => {
    render(<ResetPasswordForm />);

    fill("corta", "corta");

    await screen.findByText(es.auth.valPasswordMin8);
    expect(auth.updateUser).not.toHaveBeenCalled();
  });

  it("explains a reused password", async () => {
    auth.updateUser.mockResolvedValue({
      data: { user: null },
      error: { code: "same_password", message: "New password should be different from the old password." },
    });
    render(<ResetPasswordForm />);

    fill("Nueva#Clave1", "Nueva#Clave1");

    await screen.findByText(es.auth.resetPasswordSame);
    expect(push).not.toHaveBeenCalled();
  });

  it("sends the user to request a new link when the recovery session is gone", async () => {
    auth.updateUser.mockResolvedValue({
      data: { user: null },
      error: { code: "session_not_found", message: "Auth session missing!" },
    });
    render(<ResetPasswordForm />);

    fill("Nueva#Clave1", "Nueva#Clave1");

    expect(await screen.findByText(LINK_INVALID_ES)).toBeTruthy();
    expect(screen.getByText(es.auth.requestNewLink).closest("a")?.getAttribute("href")).toBe(
      "/forgot-password",
    );
  });
});
