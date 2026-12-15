import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ checkLicense: vi.fn(), activateLicense: vi.fn() }));
vi.mock("@/lib/api", () => api);
vi.mock("@gsap/react", () => ({ useGSAP: () => {} }));
vi.mock("@/components/FloatingNotes", () => ({ default: () => null }));
vi.mock("@/components/FloatingGhosts", () => ({ default: () => null }));
vi.mock("@/components/BigGhostWithNotes", () => ({ default: () => null }));

import LicenseGuard from "./LicenseGuard";
import { LICENSE_GRACE_MS, LICENSE_RETRY_BACKOFF_MS } from "@/shared/hooks/useLicenseStatus";

const UNLICENSED = { licensed: false, message: "" };
const LICENSED = { licensed: true, message: "" };
const offline = () => Promise.reject(new TypeError("Failed to fetch"));

function renderGuard() {
  return render(
    <LicenseGuard>
      <p>contenido</p>
    </LicenseGuard>,
  );
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(() => {
  vi.resetAllMocks();
  api.checkLicense.mockResolvedValue(UNLICENSED);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("LicenseGuard lock screen copy", () => {
  it("asks for the key in neutral Spanish, without voseo", async () => {
    renderGuard();
    expect(await screen.findByText(/Ingresa tu clave de licencia para continuar/)).toBeTruthy();
    expect(screen.getByPlaceholderText("Ingresa tu clave de licencia")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Activar" })).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/Ingresá/);
  });
});

describe("LicenseGuard does not block on a slow or failed check (S12)", () => {
  beforeEach(() => vi.useFakeTimers());

  it("a slow check shows checking, then reveals the studio with a notice", async () => {
    api.checkLicense.mockReturnValue(new Promise(() => {}));
    renderGuard();

    expect(screen.getByText("Verificando licencia...")).toBeTruthy();
    expect(screen.queryByText("contenido")).toBeNull();

    await advance(LICENSE_GRACE_MS);

    expect(screen.getByText("contenido")).toBeTruthy();
    expect(screen.getByTestId("license-notice").textContent).toMatch(
      /Verificando licencia\. Puedes seguir trabajando\./,
    );
    expect(screen.queryByPlaceholderText("Ingresa tu clave de licencia")).toBeNull();
  });

  it("a network failure shows the studio with a retry notice, and retry checks again", async () => {
    api.checkLicense.mockImplementation(offline);
    renderGuard();
    await advance(0);

    expect(screen.getByText("contenido")).toBeTruthy();
    expect(screen.getByText(/No pudimos verificar la licencia/)).toBeTruthy();
    expect(api.checkLicense).toHaveBeenCalledTimes(1);

    api.checkLicense.mockResolvedValue(LICENSED);
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(api.checkLicense).toHaveBeenCalledTimes(2);
    // The manual retry never hides the studio behind the checking screen.
    expect(screen.getByText("contenido")).toBeTruthy();
    expect(screen.getByTestId("license-notice").textContent).toMatch(/Puedes seguir trabajando/);
    await advance(0);

    expect(screen.getByText("contenido")).toBeTruthy();
    expect(screen.queryByTestId("license-notice")).toBeNull();
  });

  it("a timeout (ApiError status 0) does not lock either", async () => {
    api.checkLicense.mockRejectedValue(
      Object.assign(new Error("License check timed out"), { name: "ApiError", status: 0 }),
    );
    renderGuard();
    await advance(0);

    expect(screen.getByText("contenido")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeTruthy();
  });

  it("retries in the background with backoff", async () => {
    api.checkLicense.mockImplementation(offline);
    renderGuard();
    await advance(0);
    expect(api.checkLicense).toHaveBeenCalledTimes(1);

    await advance(LICENSE_RETRY_BACKOFF_MS[0]);
    expect(api.checkLicense).toHaveBeenCalledTimes(2);
    await advance(LICENSE_RETRY_BACKOFF_MS[1] - 1);
    expect(api.checkLicense).toHaveBeenCalledTimes(2);

    api.checkLicense.mockResolvedValue(LICENSED);
    await advance(1);
    expect(api.checkLicense).toHaveBeenCalledTimes(3);
    expect(screen.queryByTestId("license-notice")).toBeNull();
    expect(screen.getByText("contenido")).toBeTruthy();
  });
});

describe("LicenseGuard still locks on a confirmed invalid license (regression)", () => {
  beforeEach(() => vi.useFakeTimers());

  it("a fast licensed: false shows the lock screen and hides the studio", async () => {
    renderGuard();
    await advance(0);

    expect(screen.getByPlaceholderText("Ingresa tu clave de licencia")).toBeTruthy();
    expect(screen.queryByText("contenido")).toBeNull();
  });

  it("a late licensed: false still locks the studio it had revealed", async () => {
    let answer: (value: typeof UNLICENSED) => void = () => {};
    api.checkLicense.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    renderGuard();
    await advance(LICENSE_GRACE_MS);
    expect(screen.getByText("contenido")).toBeTruthy();

    await act(async () => answer(UNLICENSED));

    expect(screen.getByPlaceholderText("Ingresa tu clave de licencia")).toBeTruthy();
    expect(screen.queryByText("contenido")).toBeNull();
  });

  it("licensed: true shows the studio without a notice", async () => {
    api.checkLicense.mockResolvedValue(LICENSED);
    renderGuard();
    await advance(0);

    expect(screen.getByText("contenido")).toBeTruthy();
    expect(screen.queryByTestId("license-notice")).toBeNull();
  });

  it("a successful activation unlocks", async () => {
    api.activateLicense.mockResolvedValue({ success: true, message: "" });
    renderGuard();
    await advance(0);

    fireEvent.change(screen.getByPlaceholderText("Ingresa tu clave de licencia"), {
      target: { value: "k-1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Activar" }));
    await advance(0);

    expect(api.activateLicense).toHaveBeenCalledWith("k-1");
    expect(screen.getByText("contenido")).toBeTruthy();
  });

  it("an activation that cannot reach the server shows a clean error and frees the button", async () => {
    api.activateLicense.mockRejectedValue(
      Object.assign(new Error("License activation timed out"), { name: "ApiError", status: 0 }),
    );
    renderGuard();
    await advance(0);

    fireEvent.change(screen.getByPlaceholderText("Ingresa tu clave de licencia"), {
      target: { value: "k-1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Activar" }));
    await advance(0);

    expect(screen.getByText(/No pudimos contactar al servidor/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Activar" })).toHaveProperty("disabled", false);
    expect(screen.queryByText("contenido")).toBeNull();
  });

  it("a rejected key still shows the backend message", async () => {
    api.activateLicense.mockRejectedValue(new Error("Clave inválida"));
    renderGuard();
    await advance(0);

    fireEvent.change(screen.getByPlaceholderText("Ingresa tu clave de licencia"), {
      target: { value: "bad" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Activar" }));
    await advance(0);

    expect(screen.getByText("Clave inválida")).toBeTruthy();
    expect(screen.queryByText("contenido")).toBeNull();
  });
});
