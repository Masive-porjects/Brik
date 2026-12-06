import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/i18n", () => ({
  useTranslation: () => ({
    t: (key: string) =>
      ({ "studio.panelError": "Esta sección tuvo un problema", "studio.panelRetry": "Reintentar" })[key] ?? key,
  }),
}));

import PanelErrorBoundary from "./PanelErrorBoundary";

afterEach(cleanup);

let shouldThrow = true;
function Flaky() {
  if (shouldThrow) throw new Error("boom");
  return <p>panel ok</p>;
}

describe("PanelErrorBoundary", () => {
  it("keeps a failing panel from taking down its siblings, and retries it", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    shouldThrow = true;

    render(
      <div>
        <PanelErrorBoundary panel="stems">
          <Flaky />
        </PanelErrorBoundary>
        <p>player still here</p>
      </div>,
    );

    expect(screen.getByRole("alert").textContent).toContain("Esta sección tuvo un problema");
    expect(screen.getByText("player still here")).toBeTruthy();

    shouldThrow = false;
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(screen.getByText("panel ok")).toBeTruthy();
  });
});
