/**
 * S8 (mobile shell): the landing shows a QR to /instalar on desktop and the
 * install action on a phone (nobody scans their own screen).
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const device = vi.hoisted(() => ({ isMobile: false as boolean | null }));
const install = vi.hoisted(() => ({
  status: "unsupported" as string,
  promptInstall: vi.fn(),
}));
const qr = vi.hoisted(() => ({
  toString: vi.fn().mockResolvedValue('<svg xmlns="http://www.w3.org/2000/svg"></svg>'),
}));

vi.mock("@/shared/useIsMobile", () => ({ useIsMobile: () => device.isMobile }));
vi.mock("@/shared/hooks/useInstallPrompt", () => ({
  useInstallPrompt: () => ({ status: install.status, promptInstall: install.promptInstall }),
}));
vi.mock("qrcode", () => ({ default: qr, ...qr }));
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string) => key }),
}));
vi.mock("@/presentation/components/BigGhostWithNotes", () => ({
  default: () => <div data-testid="ghost" />,
}));

// framer-motion's whileInView needs it; jsdom has none.
vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });

import LandingInstallApp from "./LandingInstallApp";

const INSTALL_URL = `${window.location.origin}/instalar`;

describe("LandingInstallApp", () => {
  afterEach(cleanup);
  beforeEach(() => {
    device.isMobile = false;
    install.status = "unsupported";
    install.promptInstall.mockReset();
    qr.toString.mockClear();
  });

  it("shows a QR that points to /instalar on the current origin (desktop)", async () => {
    render(<LandingInstallApp />);
    const img = await screen.findByRole("img", { name: "landing.install.qrAlt" });
    expect(qr.toString).toHaveBeenCalledWith(INSTALL_URL, expect.objectContaining({ type: "svg" }));
    expect(img.getAttribute("src")).toMatch(/^data:image\/svg\+xml/);
    expect(screen.getByText(INSTALL_URL.replace(/^https?:\/\//, ""))).toBeTruthy();
  });

  it("offers the desktop PWA install next to the QR when the browser allows it", async () => {
    install.status = "prompt";
    render(<LandingInstallApp />);
    await screen.findByRole("img", { name: "landing.install.qrAlt" });
    fireEvent.click(screen.getByRole("button", { name: "landing.install.installButton" }));
    expect(install.promptInstall).toHaveBeenCalledTimes(1);
  });

  it("shows no install button on desktop without a prompt", async () => {
    render(<LandingInstallApp />);
    await screen.findByRole("img", { name: "landing.install.qrAlt" });
    expect(screen.queryByRole("button", { name: "landing.install.installButton" })).toBeNull();
  });

  it("shows the install action instead of a QR on a phone", async () => {
    device.isMobile = true;
    install.status = "prompt";
    render(<LandingInstallApp />);
    fireEvent.click(screen.getByRole("button", { name: "landing.install.installButton" }));
    expect(install.promptInstall).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByRole("img", { name: "landing.install.qrAlt" })).toBeNull());
    expect(qr.toString).not.toHaveBeenCalled();
  });

  it("links a phone without the prompt API (iPhone) to the install steps", () => {
    device.isMobile = true;
    install.status = "ios";
    render(<LandingInstallApp />);
    const link = screen.getByRole("link", { name: "landing.install.howToInstall" });
    expect(link.getAttribute("href")).toBe("/instalar");
  });

  it("says the app is already installed instead of offering it again", () => {
    device.isMobile = true;
    install.status = "installed";
    render(<LandingInstallApp />);
    expect(screen.getByText("landing.install.installed")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "landing.install.installButton" })).toBeNull();
  });
});
