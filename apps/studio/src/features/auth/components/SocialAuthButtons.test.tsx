/**
 * Beta feedback 2026-12-08: "El registro con Google no sirve". Supabase
 * develop has Google (and Discord, GitHub, Spotify) turned off, yet the
 * buttons showed and failed. A provider Supabase reports as disabled is not
 * offered; while that is unknown (loading, or the settings call failed) the
 * buttons stay, as before.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/supabase/client", () => ({
  createClient: () => ({ auth: { signInWithOAuth: vi.fn() } }),
}));
vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: string) => fallback ?? key,
  }),
}));

import SocialAuthButtons from "./SocialAuthButtons";

const SETTINGS = "https://example.supabase.co/auth/v1/settings";

function renderButtons() {
  render(<SocialAuthButtons mode="register" onContinueWithEmail={vi.fn()} />);
}

function settings(external: Record<string, boolean>) {
  return vi.fn().mockResolvedValue(
    new Response(JSON.stringify({ external }), { status: 200 }),
  );
}

describe("SocialAuthButtons", () => {
  beforeEach(() => {
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_URL", "https://example.supabase.co");
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_ANON_KEY", "anon");
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("hides the providers Supabase reports as disabled", async () => {
    const fetchMock = settings({ email: true, google: false, discord: false, github: true });
    vi.stubGlobal("fetch", fetchMock);

    renderButtons();

    await waitFor(() => expect(screen.queryByText("Continuar con Google")).toBeNull());
    expect(screen.queryByText("Discord")).toBeNull();
    expect(screen.getByText("GitHub")).toBeTruthy();
    expect(screen.getByText("Registrarse con Correo Electrónico")).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith(SETTINGS, expect.objectContaining({
      headers: { apikey: "anon" },
    }));
  });

  it("with every social provider off, offers only email", async () => {
    vi.stubGlobal("fetch", settings({ email: true, google: false, discord: false, github: false }));

    renderButtons();

    await waitFor(() => expect(screen.queryByText("Continuar con Google")).toBeNull());
    expect(screen.queryByText("GitHub")).toBeNull();
    expect(screen.queryByText("o continúa con")).toBeNull();
    expect(screen.getByText("Registrarse con Correo Electrónico")).toBeTruthy();
  });

  it("keeps every button when the settings cannot be read", async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error("offline"));
    vi.stubGlobal("fetch", fetchMock);

    renderButtons();

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.getByText("Continuar con Google")).toBeTruthy();
    expect(screen.getByText("Discord")).toBeTruthy();
    expect(screen.getByText("GitHub")).toBeTruthy();
  });
});
