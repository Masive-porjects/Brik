/**
 * Mobile shell T3 (S3, gated by S1): on mobile the floating "Entrega" button
 * gives way to the bottom bar's "Entrega" item. With the shell off, the
 * floating button and its sheet behave exactly as before.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const shell = vi.hoisted(() => ({ on: false }));

vi.mock("@/shared/hooks/useMobileShell", () => ({ useMobileShell: () => shell.on }));
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ locale: "es", t: (_k: string, fallback?: string) => fallback ?? _k }),
}));
vi.mock("@/components/DeliveryPanel", () => ({
  default: () => <div data-testid="delivery-panel" />,
}));

import FloatingDeliveryPanel from "./FloatingDeliveryPanel";

beforeEach(() => {
  shell.on = false;
});
afterEach(cleanup);

const panel = () => render(<FloatingDeliveryPanel params={{} as never} onChange={vi.fn()} />);

describe("FloatingDeliveryPanel with the mobile shell off", () => {
  it("renders the floating Entrega button above the dock, as before", () => {
    panel();
    const fab = screen.getByRole("button", { name: "Entrega" }).closest("div.fixed");
    expect(fab?.className).toContain("bottom-48");
    expect(fab?.className).toContain("md:bottom-28");
  });

  it("opens the same DeliveryPanel in its floating sheet", () => {
    panel();
    fireEvent.click(screen.getByRole("button", { name: "Entrega" }));
    expect(screen.getByRole("dialog", { name: "Configuración de entrega" })).toBeTruthy();
    expect(screen.getByTestId("delivery-panel")).toBeTruthy();
  });
});

describe("FloatingDeliveryPanel with the mobile shell on", () => {
  it("hides the floating Entrega button and its sheet", () => {
    shell.on = true;
    const { container } = panel();
    expect(screen.queryByRole("button", { name: "Entrega" })).toBeNull();
    expect(screen.queryByTestId("delivery-panel")).toBeNull();
    expect(container.innerHTML).toBe("");
  });
});
