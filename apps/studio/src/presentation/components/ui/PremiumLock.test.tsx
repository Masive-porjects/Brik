/**
 * A download control stays visible for a common user but locked: a click
 * downloads nothing and shows a short "premium users only" notice
 * (album-mix-master-steps S5). Unlocked, the control is untouched.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string) => key }),
}));

import { PremiumLock } from "./PremiumLock";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("PremiumLock", () => {
  it("unlocked, the control works as before and no notice is shown", () => {
    const onClick = vi.fn();
    render(
      <PremiumLock locked={false}>
        <button type="button" onClick={onClick}>WAV</button>
      </PremiumLock>,
    );
    const button = screen.getByRole("button", { name: "WAV" });
    expect(button.getAttribute("aria-disabled")).toBeNull();
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("access.premiumOnly")).toBeNull();
  });

  it("locked, the button is shown disabled and a click shows the notice instead", () => {
    const onClick = vi.fn();
    render(
      <PremiumLock locked>
        <button type="button" onClick={onClick} disabled>WAV</button>
      </PremiumLock>,
    );
    const button = screen.getByRole("button", { name: "WAV" });
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(screen.queryByText("access.premiumOnly")).toBeNull();
    fireEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
    expect(screen.getByRole("status").textContent).toContain("access.premiumOnly");
  });

  it("locked, a download link loses its URL and still answers the keyboard", () => {
    const onClick = vi.fn();
    render(
      <PremiumLock locked>
        <a href="/mix.wav" download="mix.wav" onClick={onClick} title="Descargar WAV">
          WAV
        </a>
      </PremiumLock>,
    );
    const control = screen.getByRole("button", { name: "WAV" });
    expect(control.getAttribute("href")).toBeNull();
    expect(control.getAttribute("download")).toBeNull();
    fireEvent.keyDown(control, { key: "Enter" });
    expect(onClick).not.toHaveBeenCalled();
    expect(screen.getByRole("status").textContent).toContain("access.premiumOnly");
  });

  it("the notice goes away by itself", async () => {
    vi.useFakeTimers();
    render(
      <PremiumLock locked>
        <button type="button">WAV</button>
      </PremiumLock>,
    );
    fireEvent.click(screen.getByRole("button", { name: "WAV" }));
    expect(screen.getByRole("status").textContent).toContain("access.premiumOnly");
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    // The exit animation runs on real frames.
    vi.useRealTimers();
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).not.toContain("access.premiumOnly"),
    );
  });
});
