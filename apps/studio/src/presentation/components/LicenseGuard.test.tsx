import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => ({
  checkLicense: vi.fn(async () => ({ licensed: false, message: "" })),
  activateLicense: vi.fn(),
}));
vi.mock("@gsap/react", () => ({ useGSAP: () => {} }));
vi.mock("@/components/FloatingNotes", () => ({ default: () => null }));
vi.mock("@/components/FloatingGhosts", () => ({ default: () => null }));
vi.mock("@/components/BigGhostWithNotes", () => ({ default: () => null }));

import LicenseGuard from "./LicenseGuard";

afterEach(cleanup);

describe("LicenseGuard lock screen copy", () => {
  it("asks for the key in neutral Spanish, without voseo", async () => {
    render(
      <LicenseGuard>
        <p>contenido</p>
      </LicenseGuard>,
    );
    expect(await screen.findByText(/Ingresa tu clave de licencia para continuar/)).toBeTruthy();
    expect(screen.getByPlaceholderText("Ingresa tu clave de licencia")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Activar" })).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/Ingresá/);
  });
});
